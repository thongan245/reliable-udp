"""Measure both algorithms on localhost with loss and jitter in both directions."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import random
import socket
import subprocess
import sys
import tempfile


CLI = Path(__file__).with_name("udpfile.py")
FIELDS = (
    "mode", "loss_percent_each_way", "max_delay_ms_each_way", "seed", "bytes",
    "sha256_match", "seconds", "mib_per_second", "data_retries", "control_retries",
    "sender_attempted", "sender_drops", "receiver_attempted", "receiver_drops",
)


def run_case(source, output, mode, loss, delay, seed):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    channel = ["--port", str(port), "--loss", str(loss), "--max-delay-ms", str(delay)]
    command = [sys.executable, "-X", "utf8", str(CLI)]
    with subprocess.Popen(
        command + ["receive", "--bind", "127.0.0.1", "--output", str(output),
                   "--wait-seconds", "10", "--idle-seconds", "3",
                   "--seed", str(seed + 1000)] + channel,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    ) as receiver:
        try:
            status = receiver.stderr.readline().strip()
            if not status.startswith("Đang lắng nghe"):
                raise RuntimeError(status or "Receiver không khởi động được")
            sender = subprocess.run(
                command + ["send", "127.0.0.1", str(source), "--mode", mode,
                           "--window", "8", "--timeout-ms", "50", "--retries", "30",
                           "--seed", str(seed)] + channel,
                capture_output=True, text=True, encoding="utf-8", timeout=90,
            )
            if sender.returncode:
                raise RuntimeError(sender.stderr.strip())
            stdout, stderr = receiver.communicate(timeout=8)
            if receiver.returncode:
                raise RuntimeError(stderr.strip())
        finally:
            if receiver.poll() is None:
                receiver.kill()

    sent = json.loads(sender.stdout)
    received = json.loads(stdout)
    original = source.read_bytes()
    copied = (output / source.name).read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    match = original == copied and sent["sha256"] == received["sha256"] == digest
    return (
        mode, loss, delay, seed, len(original), match, sent["seconds"],
        sent["mib_per_second"], sent["data_retries"], sent["control_retries"],
        sent["attempted"], sent["dropped"], received["attempted"], received["dropped"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--size-kib", type=int, default=128)
    parser.add_argument("--csv", type=Path, default=Path("ket-qua.csv"))
    args = parser.parse_args()
    if args.runs < 1 or args.size_kib < 1:
        parser.error("--runs và --size-kib phải lớn hơn 0")

    with tempfile.TemporaryDirectory() as temp, args.csv.open(
        "w", encoding="utf-8", newline=""
    ) as stream:
        root = Path(temp)
        source = root / "sample.bin"
        source.write_bytes(random.Random(2026).randbytes(args.size_kib * 1024))
        writer = csv.writer(stream)
        writer.writerow(FIELDS)
        for loss, delay in ((0, 0), (10, 12), (25, 12)):
            for index in range(args.runs):
                for mode in ("gbn", "sr"):
                    output = root / f"{mode}-{loss}-{index}"
                    record = run_case(source, output, mode, loss, delay, 11 + index)
                    writer.writerow(record)
                    stream.flush()
                    print(mode, f"loss={loss}%", f"seed={11 + index}",
                          f"sha256_match={record[5]}", f"{record[6]:.3f}s",
                          f"data_retries={record[8]}", flush=True)
                    if not record[5]:
                        raise RuntimeError("Phát hiện sai khác khi đối chiếu tệp")


if __name__ == "__main__":
    main()
