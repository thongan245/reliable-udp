"""CLI for sending and receiving a single file over reliable UDP."""

import argparse
import json
from pathlib import Path
import socket
import sys

from protocol import Channel
from transfer import TransferError, receive_file, send_file


def bounded(converter, low, high):
    def parse(text):
        value = converter(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"Giá trị phải nằm trong [{low}, {high}]")
        return value
    return parse


def print_result(result):
    print(json.dumps(result, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--port", type=bounded(int, 1, 65535), default=9000)
    shared.add_argument("--loss", type=bounded(float, 0, 100), default=0,
                        help="Xác suất bỏ mỗi datagram gửi đi (%%)")
    shared.add_argument("--min-delay-ms", type=bounded(float, 0, 60_000), default=0)
    shared.add_argument("--max-delay-ms", type=bounded(float, 0, 60_000), default=0)
    shared.add_argument("--seed", type=int)

    commands = parser.add_subparsers(dest="command", required=True)
    send = commands.add_parser("send", parents=[shared], help="Gửi một tệp")
    send.add_argument("host")
    send.add_argument("file", type=Path)
    send.add_argument("--mode", choices=("gbn", "sr"), default="sr")
    send.add_argument("--window", type=bounded(int, 1, 512), default=32)
    send.add_argument("--timeout-ms", type=bounded(int, 1, 60_000), default=200)
    send.add_argument("--retries", type=bounded(int, 0, 200), default=30)
    receive = commands.add_parser("receive", parents=[shared], help="Nhận một tệp")
    receive.add_argument("--bind", default="0.0.0.0")
    receive.add_argument("--output", type=Path, default=Path("received"))
    receive.add_argument("--wait-seconds", type=bounded(float, 0.001, 86_400))
    receive.add_argument("--idle-seconds", type=bounded(float, 0.001, 86_400), default=15)

    args = parser.parse_args()
    if args.min_delay_ms > args.max_delay_ms:
        parser.error("--min-delay-ms phải nhỏ hơn hoặc bằng --max-delay-ms")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            channel = Channel(sock, args.loss, args.min_delay_ms, args.max_delay_ms, args.seed)
            if args.command == "send":
                peer = socket.gethostbyname(args.host), args.port
                print_result(send_file(channel, peer, args.file, args.mode, args.window,
                                       args.timeout_ms, args.retries))
            else:
                args.output.mkdir(parents=True, exist_ok=True)
                sock.bind((args.bind, args.port))
                print(f"Đang lắng nghe UDP {args.bind}:{args.port}", file=sys.stderr, flush=True)
                print_result(receive_file(channel, args.output, args.wait_seconds,
                                          args.idle_seconds))
    except (OSError, ValueError, TransferError) as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
