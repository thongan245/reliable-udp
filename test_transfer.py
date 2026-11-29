import hashlib
from pathlib import Path
import socket
import tempfile
import threading
import unittest

from protocol import Channel, Flag, Packet, PAYLOAD_SIZE
from transfer import TransferError, receive_file, send_file


class ScriptedChannel(Channel):
    def __init__(self, sock, actions=None):
        super().__init__(sock, 0, 0, 0, 0)
        self.actions = dict(actions or {})

    def send(self, packet, peer):
        action = self.actions.pop((packet.flag, packet.seq), None)
        if action == "drop":
            self.attempted += 1
            self.dropped += 1
        elif action == "wire_corrupt":
            raw = packet.encode()
            self.sock.sendto(raw[:-1] + bytes([raw[-1] ^ 1]), peer)
            self.attempted += 1
            self.sent += 1
        elif action == "bad_hash":
            super().send(Packet(Flag.FIN, packet.transfer_id, packet.seq,
                                payload=b"\0" * 32), peer)
        else:
            super().send(packet, peer)


class TransferTests(unittest.TestCase):
    def run_transfer(self, mode, data, send_actions=None, recv_actions=None,
                     retries=5, existing=None):
        with tempfile.TemporaryDirectory() as root, \
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver, \
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            source = Path(root) / "dữ liệu.bin"
            source.write_bytes(data)
            output = Path(root) / "output"
            output.mkdir()
            dest = output / source.name
            if existing is not None:
                dest.write_bytes(existing)
            receiver.bind(("127.0.0.1", 0))
            recv_ch = ScriptedChannel(receiver, recv_actions)
            send_ch = ScriptedChannel(sender, send_actions)
            received = []

            def receive():
                try:
                    received.append(receive_file(recv_ch, output, 2, 0.15))
                except Exception as exc:
                    received.append(exc)

            thread = threading.Thread(target=receive)
            thread.start()
            try:
                sent = send_file(send_ch, receiver.getsockname(), source, mode, 4, 80, retries)
            except TransferError as exc:
                sent = exc
            finally:
                thread.join()
            self.assertEqual(list(output.glob(".udp-*")), [])
            return sent, received[0], dest.read_bytes() if dest.exists() else None

    def test_roundtrip_and_crc(self):
        packet = Packet(Flag.DATA, 19, seq=2, payload=b"abc")
        raw = packet.encode()
        self.assertEqual(Packet.decode(raw), packet)
        for changed in (raw[:-1], raw + b"!", raw[:8] + bytes([raw[8] ^ 1]) + raw[9:]):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                Packet.decode(changed)

    def test_gbn_resends_window_sr_resends_missing_packet(self):
        data = bytes(range(256)) * (4 * PAYLOAD_SIZE // 256 - 1)
        for mode, retries in (("gbn", 3), ("sr", 1)):
            with self.subTest(mode=mode):
                sent, received, output = self.run_transfer(
                    mode, data, {(Flag.DATA, 1): "drop"}
                )
                self.assertEqual(sent["data_retries"], retries)
                self.assertEqual(received["sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual(output, data)

    def test_lost_start_and_finish_ack(self):
        sent, received, output = self.run_transfer(
            "sr", b"example", {(Flag.START, 0): "drop"},
            {(Flag.START_ACK, 0): "drop", (Flag.FIN_ACK, 0): "drop"},
        )
        self.assertEqual(sent["control_retries"], 3)
        self.assertEqual(received["dropped"], 2)
        self.assertEqual(output, b"example")

    def test_empty_file(self):
        sent, received, output = self.run_transfer("gbn", b"")
        self.assertEqual(sent["sha256"], received["sha256"])
        self.assertEqual(output, b"")

    def test_receiver_recovers_corrupted_data(self):
        sent, received, output = self.run_transfer(
            "sr", b"recover", {(Flag.DATA, 0): "wire_corrupt"},
        )
        self.assertEqual(sent["data_retries"], 1)
        self.assertEqual(received["invalid"], 1)
        self.assertEqual(output, b"recover")

    def test_bad_sha256_is_not_published(self):
        sent, received, output = self.run_transfer(
            "sr", b"discard", {(Flag.FIN, 1): "bad_hash"},
        )
        self.assertIsInstance(sent, TransferError)
        self.assertIn("SHA-256", str(received))
        self.assertIsNone(output)

    def test_retry_exhaustion_cleans_partial_file(self):
        sent, received, output = self.run_transfer(
            "gbn", b"partial" * 200, {(Flag.DATA, 1): "drop"}, retries=0,
        )
        self.assertIn("DATA 1", str(sent))
        self.assertIsInstance(received, TransferError)
        self.assertIsNone(output)

    def test_existing_output_is_preserved(self):
        sent, received, output = self.run_transfer("sr", b"new", existing=b"old")
        self.assertIsInstance(sent, TransferError)
        self.assertIsInstance(received, TransferError)
        self.assertEqual(output, b"old")


if __name__ == "__main__":
    unittest.main()
