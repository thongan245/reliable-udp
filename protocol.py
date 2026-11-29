"""Wire format and nonblocking simulation of an unreliable UDP channel."""

from dataclasses import dataclass
from enum import IntEnum
import heapq
import random
import select
import struct
import time
import zlib


MAGIC = b"RUF1"
PAYLOAD_SIZE = 1200
MAX_SEQUENCE = 2**32 - 1
HEADER = struct.Struct("!4sBQIIHI")


class Flag(IntEnum):
    START = 1
    START_ACK = 2
    DATA = 4
    ACK = 8
    FIN = 16
    FIN_ACK = 32
    ERROR = 64


@dataclass(frozen=True)
class Packet:
    flag: Flag
    transfer_id: int
    seq: int = 0
    ack: int = 0
    payload: bytes = b""

    def encode(self):
        if len(self.payload) > PAYLOAD_SIZE:
            raise ValueError("Payload quá lớn")
        prefix = HEADER.pack(MAGIC, self.flag, self.transfer_id, self.seq,
                             self.ack, len(self.payload), 0)
        checksum = zlib.crc32(prefix + self.payload)
        return prefix[:-4] + struct.pack("!I", checksum) + self.payload

    @classmethod
    def decode(cls, raw):
        if len(raw) < HEADER.size:
            raise ValueError("Header thiếu byte")
        magic, flag, transfer_id, seq, ack, size, checksum = HEADER.unpack_from(raw)
        payload = raw[HEADER.size:]
        if magic != MAGIC or size > PAYLOAD_SIZE or size != len(payload):
            raise ValueError("Sai phiên bản hoặc độ dài")
        crc = zlib.crc32(raw[:HEADER.size - 4] + b"\0" * 4 + payload)
        if crc != checksum:
            raise ValueError("Sai CRC32")
        return cls(Flag(flag), transfer_id, seq, ack, payload)


class Channel:
    def __init__(self, sock, loss, min_delay_ms, max_delay_ms, seed):
        self.sock = sock
        self.loss = loss / 100
        self.delay = min_delay_ms / 1000, max_delay_ms / 1000
        self.random = random.Random(seed)
        self.scheduled = []
        self.attempted = 0
        self.dropped = 0
        self.sent = 0
        self.invalid = 0
        self.data_retries = 0
        self.control_retries = 0

    def send(self, packet, peer):
        self.attempted += 1
        if self.loss and self.random.random() < self.loss:
            self.dropped += 1
            return
        delay = self.random.uniform(*self.delay)
        heapq.heappush(self.scheduled, (time.monotonic() + delay, self.attempted,
                                        packet.encode(), peer))
        if not delay:
            self.flush()

    def flush(self):
        while self.scheduled and self.scheduled[0][0] <= time.monotonic():
            _, _, raw, peer = heapq.heappop(self.scheduled)
            self.sock.sendto(raw, peer)
            self.sent += 1

    def receive(self, deadline=None):
        while True:
            self.flush()
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                return None
            wake = deadline
            if self.scheduled:
                due = self.scheduled[0][0]
                wake = due if wake is None else min(wake, due)
            readable, _, _ = select.select([self.sock], [], [],
                                            None if wake is None else max(0, wake - now))
            if readable:
                raw, peer = self.sock.recvfrom(65535)
                try:
                    return Packet.decode(raw), peer
                except ValueError:
                    self.invalid += 1

    def stats(self):
        return {
            "attempted": self.attempted,
            "sent": self.sent,
            "dropped": self.dropped,
            "pending": len(self.scheduled),
            "invalid": self.invalid,
            "data_retries": self.data_retries,
            "control_retries": self.control_retries,
        }
