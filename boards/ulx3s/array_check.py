#!/usr/bin/env python3
"""Runs tiles on the board and compares every result with the golden model.

    .venv/bin/python boards/ulx3s/array_check.py [--tiles N] [--port PATH]

Needs numpy, so use the venv. Results must match bit for bit.
"""

import argparse
import glob
import os
import pathlib
import select
import sys
import time

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "golden")]

from array_model import matmul_reference  # noqa: E402
from tile_protocol import REFUSAL, REPLY_LEN, decode_reply, encode_request  # noqa: E402
from transform_ref import (  # noqa: E402
    Format, dequantize, error_bound_m, quantize_points, quantize_transform, transform_exact,
)
from uart_echo_check import open_port  # noqa: E402

BAUD = 1_000_000    # the same number as in array_uart.sv
WINDOW = 4          # one tile being answered and three queued, 198 of the board's 256 bytes


def exchange(fd: int, request: bytes, expect: int = REPLY_LEN) -> bytes:
    """Send one request and wait for its reply before returning."""
    os.write(fd, request)
    got, deadline = b"", time.monotonic() + 1.0
    while len(got) < expect and time.monotonic() < deadline:
        if select.select([fd], [], [], 0.05)[0]:
            got += os.read(fd, 4096)
    return got


def stream(fd: int, requests: list[bytes], window: int = WINDOW) -> list[bytes]:
    """Send many requests, always keeping `window` unanswered. Replies in order."""
    got, sent, last = bytearray(), 0, time.monotonic()
    while len(got) < len(requests) * REPLY_LEN and time.monotonic() - last < 1.0:
        while sent < len(requests) and sent - len(got) // REPLY_LEN < window:
            os.write(fd, requests[sent])
            sent += 1
        if select.select([fd], [], [], 0.05)[0]:
            got += os.read(fd, 4096)
            last = time.monotonic()
    return [bytes(got[n * REPLY_LEN:(n + 1) * REPLY_LEN]) for n in range(len(requests))]


def run_tile(fd: int, a, b) -> np.ndarray:
    return decode_reply(exchange(fd, encode_request(a, b)))


def check_random(fd: int, tiles: int) -> bool:
    """Operands over the whole int16 range, so some sums wrap 32 bits."""
    rng, wrong = np.random.default_rng(0), 0
    start = time.monotonic()
    for _ in range(tiles):
        a, b = rng.integers(-(2**15), 2**15, size=(2, 4, 4), dtype=np.int64)
        wrong += not np.array_equal(run_tile(fd, a, b), matmul_reference(a, b, 32))
    rate = tiles / (time.monotonic() - start)
    print(f"{'FAIL' if wrong else 'PASS'}  random tiles: {tiles - wrong} of {tiles} "
          f"bit-exact, {rate:.0f} tiles/s over the serial link")
    return not wrong


def check_queued(fd: int, tiles: int = 6000) -> bool:
    """Keep the board's queue busy. It has to hold the tiles apart, not mix them."""
    rng = np.random.default_rng(2)
    jobs = rng.integers(-(2**15), 2**15, size=(tiles, 2, 4, 4), dtype=np.int64)
    requests = [encode_request(a, b) for a, b in jobs]
    start = time.monotonic()
    replies = stream(fd, requests)
    rate = tiles / (time.monotonic() - start)
    wrong = sum(not np.array_equal(decode_reply(r), matmul_reference(a, b, 32))
                for r, (a, b) in zip(replies, jobs))
    print(f"{'FAIL' if wrong else 'PASS'}  queued tiles, {WINDOW} in flight: {tiles - wrong} of "
          f"{tiles} bit-exact, {rate:.0f} tiles/s")
    return not wrong


def check_transform(fd: int, tiles: int = 64) -> bool:
    """Rotate and shift a point cloud, and measure the error in millimetres."""
    fmt, extent = Format(f_matrix=14, f_point=8), 8.0
    c, s = np.cos(0.6), np.sin(0.6)
    pose = np.array([[c, -s, 0, 1.5], [s, c, 0, -3.0], [0, 0, 1, 0.75], [0, 0, 0, 1]])
    points = np.ones((4, 4 * tiles))
    points[:3] = np.random.default_rng(1).uniform(-extent, extent, size=(3, 4 * tiles))
    matrix_i, w = quantize_transform(pose, fmt)
    points_i = quantize_points(points, fmt, w)

    out = np.hstack([run_tile(fd, matrix_i, points_i[:, n:n + 4])
                     for n in range(0, points.shape[1], 4)])
    exact = np.array_equal(out, matmul_reference(matrix_i, points_i, 32))
    error = np.abs(dequantize(out, fmt) - transform_exact(pose, points))[:3].max()
    bound = error_bound_m(pose, extent, fmt)
    ok = exact and error <= bound
    print(f"{'PASS' if ok else 'FAIL'}  point transform: {points.shape[1]} points, "
          f"{'bit-exact' if exact else 'NOT bit-exact'}, worst error {error * 1000:.2f} mm "
          f"(bound {bound * 1000:.2f} mm)")
    return ok


def check_refusal(fd: int) -> bool:
    """A corrupted request must be refused, not answered."""
    bad = bytearray(encode_request(np.eye(4, dtype=int), np.eye(4, dtype=int)))
    bad[10] ^= 0x01
    got = exchange(fd, bytes(bad), expect=1)
    ok = got == bytes([REFUSAL])
    print(f"{'PASS' if ok else 'FAIL'}  corrupted request: board answered {got.hex() or 'nothing'}")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port")
    parser.add_argument("--tiles", type=int, default=1000)
    args = parser.parse_args()
    ports = [args.port] if args.port else glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}; pass --port")
    fd = open_port(ports[0], BAUD)
    try:
        ok = all([check_random(fd, args.tiles), check_queued(fd), check_transform(fd), check_refusal(fd)])
    except ValueError as err:
        print(f"FAIL  {err}")
        ok = False
    finally:
        os.close(fd)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
