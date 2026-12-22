#!/usr/bin/env python3
"""Sends bytes to uart_echo on the board and checks that they all come back.

    python3 boards/ulx3s/uart_echo_check.py [--count N] [--port /dev/cu.usbserial-XXXX]

Standard library only, so it runs without the venv.
"""

import argparse
import fcntl
import glob
import os
import random
import select
import struct
import sys
import termios
import time
import tty


IOSSIOSPEED = 0x80085402  # macOS: set a rate that termios has no constant for


def open_port(path: str, baud: int = 115_200) -> int:
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    tty.setraw(fd)
    attrs = termios.tcgetattr(fd)
    attrs[2] |= termios.CLOCAL | termios.CREAD
    attrs[4] = attrs[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    if baud != 115_200:
        fcntl.ioctl(fd, IOSSIOSPEED, struct.pack("Q", baud))
    time.sleep(0.1)
    termios.tcflush(fd, termios.TCIOFLUSH)
    return fd


def echo(fd: int, data: bytes, quiet_s: float = 0.5) -> tuple[bytes, float]:
    """Send everything while reading, and stop once the line has gone quiet."""
    got, sent = bytearray(), 0
    start = last = time.monotonic()
    while len(got) < len(data) and time.monotonic() - last < quiet_s:
        writers = [fd] if sent < len(data) else []
        readable, writable, _ = select.select([fd], writers, [], 0.05)
        if writable:
            sent += os.write(fd, data[sent : sent + 512])
            last = time.monotonic()
        if readable:
            got += os.read(fd, 4096)
            last = time.monotonic()
    return bytes(got), time.monotonic() - start


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port")
    parser.add_argument("--count", type=int, default=8000, help="random bytes in the burst")
    args = parser.parse_args()
    ports = [args.port] if args.port else glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}; pass --port")

    fd = open_port(ports[0])
    ok = True
    try:
        burst = random.Random(0).randbytes(args.count)
        for name, data in (("all 256 values", bytes(range(256))), ("random burst", burst)):
            got, seconds = echo(fd, data)
            match = got == data
            ok &= match
            first = next((i for i, (a, b) in enumerate(zip(data, got)) if a != b), len(got))
            detail = "" if match else f", first difference at byte {first}"
            print(f"{'PASS' if match else 'FAIL'}  {name}: {len(got)} of {len(data)} back "
                  f"in {seconds:.2f} s{detail}")
    finally:
        os.close(fd)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
