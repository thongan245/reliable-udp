"""Reliable file transfer state machines."""

from dataclasses import asdict, dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import stat
import tempfile
import time

from protocol import Flag, MAX_SEQUENCE, PAYLOAD_SIZE, Packet


class TransferError(Exception):
    pass


@dataclass(frozen=True)
class Metadata:
    name: str
    size: int
    mode: str
    window: int
    timeout_ms: int
    retries: int

    @property
    def count(self):
        return (self.size + PAYLOAD_SIZE - 1) // PAYLOAD_SIZE

    @property
    def timeout(self):
        return self.timeout_ms / 1000

    @property
    def retry_span(self):
        return (self.retries + 1) * self.timeout

    def chunk_size(self, seq):
        return min(PAYLOAD_SIZE, self.size - seq * PAYLOAD_SIZE)

    def encode(self):
        return json.dumps(asdict(self), ensure_ascii=False).encode()

    @classmethod
    def decode(cls, raw):
        try:
            info = cls(**json.loads(raw))
        except (TypeError, ValueError, RecursionError) as exc:
            raise TransferError("Metadata START không hợp lệ") from exc
        if not isinstance(info.name, str) or info.name in ("", ".", ".."):
            raise TransferError("Tên tệp không hợp lệ")
        if any(c in '<>:"/\\|?*' or ord(c) < 32 for c in info.name):
            raise TransferError("Tên tệp chứa ký tự không hỗ trợ")
        if info.mode not in ("gbn", "sr"):
            raise TransferError("Thuật toán không hợp lệ")
        for number, low, high in (
            (info.size, 0, MAX_SEQUENCE * PAYLOAD_SIZE), (info.window, 1, 512),
            (info.timeout_ms, 1, 60_000), (info.retries, 0, 200),
        ):
            if type(number) is not int or not low <= number <= high:
                raise TransferError("Thông số START nằm ngoài giới hạn")
        return info


@dataclass
class Flight:
    packet: Packet
    deadline: float
    retries: int = 0


def receive_session(channel, peer, transfer_id, deadline):
    while (incoming := channel.receive(deadline)) is not None:
        packet, origin = incoming
        if origin == peer and packet.transfer_id == transfer_id:
            return packet
    return None


def check_error(packet):
    if packet.flag == Flag.ERROR:
        raise TransferError(packet.payload.decode("utf-8", errors="replace"))


def exchange(channel, peer, packet, expected, info):
    for attempt in range(info.retries + 1):
        channel.control_retries += int(attempt > 0)
        channel.send(packet, peer)
        deadline = time.monotonic() + info.timeout
        while (response := receive_session(channel, peer, packet.transfer_id, deadline)) is not None:
            check_error(response)
            if response.flag == expected and response.ack == packet.seq and not response.payload:
                return
    raise TransferError(f"Hết lượt gửi lại {packet.flag.name}")


def send_data(channel, peer, transfer_id, info, source):
    digest = hashlib.sha256()
    pending = {}
    base = next_seq = 0
    base_deadline = 0.0
    while base < info.count:
        while next_seq < min(base + info.window, info.count):
            size = info.chunk_size(next_seq)
            payload = source.read(size)
            if len(payload) != size:
                raise TransferError("Tệp nguồn bị rút ngắn trong khi đọc")
            digest.update(payload)
            packet = Packet(Flag.DATA, transfer_id, seq=next_seq, payload=payload)
            channel.send(packet, peer)
            deadline = time.monotonic() + info.timeout
            pending[next_seq] = Flight(packet, deadline)
            if next_seq == base:
                base_deadline = deadline
            next_seq += 1

        deadline = base_deadline if info.mode == "gbn" else min(
            flight.deadline for flight in pending.values()
        )
        response = receive_session(channel, peer, transfer_id, deadline)
        if response is not None:
            check_error(response)
            if response.flag != Flag.ACK or response.payload:
                continue
            if info.mode == "gbn" and base < response.ack <= next_seq:
                for seq in range(base, response.ack):
                    del pending[seq]
                base = response.ack
                base_deadline = time.monotonic() + info.timeout
            elif info.mode == "sr":
                pending.pop(response.ack, None)
                while base < next_seq and base not in pending:
                    base += 1
            continue

        now = time.monotonic()
        for flight in pending.values():
            if info.mode == "sr" and flight.deadline > now:
                continue
            if flight.retries >= info.retries:
                raise TransferError(f"Hết lượt gửi lại DATA {flight.packet.seq}")
            channel.send(flight.packet, peer)
            flight.retries += 1
            channel.data_retries += 1
            flight.deadline = time.monotonic() + info.timeout
        base_deadline = time.monotonic() + info.timeout

    if source.read(1):
        raise TransferError("Tệp nguồn tăng kích thước trong khi đọc")
    return digest.digest()


def send_file(channel, peer, path, mode, window, timeout_ms, retries):
    started = time.monotonic()
    transfer_id = secrets.randbits(64)
    if not path.is_file():
        raise TransferError("Nguồn phải là một tệp thông thường")
    with path.open("rb") as source:
        file_stat = os.fstat(source.fileno())
        if not stat.S_ISREG(file_stat.st_mode):
            raise TransferError("Nguồn phải là một tệp thông thường")
        info = Metadata(path.name, file_stat.st_size, mode, window, timeout_ms, retries)
        metadata = info.encode()
        Metadata.decode(metadata)
        exchange(channel, peer, Packet(Flag.START, transfer_id, payload=metadata),
                 Flag.START_ACK, info)
        digest = send_data(channel, peer, transfer_id, info, source)
        exchange(channel, peer, Packet(Flag.FIN, transfer_id, seq=info.count, payload=digest),
                 Flag.FIN_ACK, info)
    return result(channel, info, digest, time.monotonic() - started)


def await_start(channel, wait_seconds):
    deadline = None if wait_seconds is None else time.monotonic() + wait_seconds
    while (incoming := channel.receive(deadline)) is not None:
        packet, peer = incoming
        if packet.flag == Flag.START and packet.seq == 0:
            return packet, peer
    raise TransferError("Hết thời gian chờ START")


def receive_data(channel, peer, start, info, out, idle_seconds):
    digest = hashlib.sha256()
    base = 0
    buffered = {}
    transfer_id = start.transfer_id
    start_ack = Packet(Flag.START_ACK, transfer_id)
    channel.send(start_ack, peer)
    deadline = time.monotonic() + max(idle_seconds, info.retry_span)
    while (packet := receive_session(channel, peer, transfer_id, deadline)) is not None:
        if packet == start:
            channel.send(start_ack, peer)
        elif packet.flag == Flag.DATA:
            seq = packet.seq
            if seq >= info.count or len(packet.payload) != info.chunk_size(seq):
                continue
            if info.mode == "gbn":
                if seq == base:
                    out.write(packet.payload)
                    digest.update(packet.payload)
                    base += 1
                channel.send(Packet(Flag.ACK, transfer_id, ack=base), peer)
            elif seq < base + info.window:
                if seq >= base:
                    buffered.setdefault(seq, packet.payload)
                    while base in buffered:
                        payload = buffered.pop(base)
                        out.write(payload)
                        digest.update(payload)
                        base += 1
                channel.send(Packet(Flag.ACK, transfer_id, ack=seq), peer)
        elif packet.flag == Flag.FIN and packet.seq == info.count and base == info.count:
            calculated = digest.digest()
            if not hmac.compare_digest(calculated, packet.payload):
                raise TransferError("SHA-256 của nội dung nhận không khớp")
            return packet, calculated
        else:
            continue
        deadline = time.monotonic() + max(idle_seconds, info.retry_span)
    raise TransferError("Phiên nhận quá thời gian chờ")


def result(channel, info, digest, elapsed):
    return {
        "mode": info.mode,
        "name": info.name,
        "bytes": info.size,
        "sha256": digest.hex(),
        "seconds": round(elapsed, 6),
        "mib_per_second": round(info.size / (2**20 * elapsed), 6),
        **channel.stats(),
    }


def receive_file(channel, directory, wait_seconds, idle_seconds):
    start, peer = await_start(channel, wait_seconds)
    started = time.monotonic()
    try:
        info = Metadata.decode(start.payload)
        destination = directory / info.name
        if destination.exists() or destination.is_symlink():
            raise TransferError("Tệp đích đã tồn tại")
        with tempfile.TemporaryDirectory(prefix=".udp-", dir=directory) as staging:
            temporary = Path(staging) / "received.part"
            with temporary.open("wb") as out:
                fin, digest = receive_data(channel, peer, start, info, out, idle_seconds)
                out.flush()
                os.fsync(out.fileno())
            os.link(temporary, destination)
    except (TransferError, OSError, UnicodeError) as exc:
        error = Packet(Flag.ERROR, start.transfer_id, payload=str(exc).encode()[:PAYLOAD_SIZE])
        channel.send(error, peer)
        deadline = time.monotonic() + channel.delay[1]
        while channel.scheduled and channel.receive(deadline) is not None:
            pass
        raise

    reply = Packet(Flag.FIN_ACK, start.transfer_id, ack=fin.seq)
    channel.send(reply, peer)
    elapsed = time.monotonic() - started
    # Retain the committed session long enough to answer retransmitted FINs.
    deadline = time.monotonic() + info.retry_span + channel.delay[1]
    while (packet := receive_session(channel, peer, start.transfer_id, deadline)) is not None:
        if packet == fin:
            channel.send(reply, peer)
    return result(channel, info, digest, elapsed)
