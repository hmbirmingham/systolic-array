#!/usr/bin/env python3
"""Sends depth images to the board and compares every point with the golden model.

    bash boards/ulx3s/depth_uart.sh --load
    .venv/bin/python boards/ulx3s/depth_check.py [--port PATH]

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

from depth_protocol import (  # noqa: E402
    ACK, REFUSAL, decode_row, encode_camera, encode_pose, encode_row, reply_len,
)
from depth_ref import MISSING, DepthFormat, depth_to_world, quantize_pose, quantize_rays  # noqa: E402
from uart_echo_check import open_port  # noqa: E402

BAUD = 1_000_000        # the same number as in depth_uart.sv
COLS, ROWS = 160, 120
WINDOW = 2              # one row being answered and one queued, all the board has room for
FMT = DepthFormat()


def write_all(fd: int, data: bytes) -> None:
    while data:
        select.select([], [fd], [], 1)
        data = data[os.write(fd, data):]


def read_some(fd: int, got: bytearray, count: int) -> None:
    """Read until there are `count` bytes. Raises after a second of silence."""
    while len(got) < count:
        if not select.select([fd], [], [], 1)[0]:
            raise ValueError(f"the board stopped after {len(got)} of {count} bytes: {bytes(got[-8:]).hex()}")
        got += os.read(fd, 4096)


def ask(fd: int, request: bytes, count: int = 1) -> bytes:
    got = bytearray()
    write_all(fd, request)
    read_some(fd, got, count)
    return bytes(got)


def run_frame(fd: int, depth_mm, ray_x, ray_y, matrix, w: int) -> np.ndarray:
    """One depth image through the board. Returns (3, ROWS*COLS) half millimetres."""
    for setup in (encode_camera(ray_x, ray_y), encode_pose(matrix, w)):
        if ask(fd, setup) != bytes([ACK]):
            raise ValueError("the board refused the camera or the pose")
    size, got, rows = reply_len(COLS), bytearray(), [encode_row(r, d) for r, d in enumerate(depth_mm)]
    for sent, row in enumerate(rows):
        read_some(fd, got, (sent + 1 - WINDOW) * size)
        write_all(fd, row)
    read_some(fd, got, ROWS * size)
    points = np.empty((ROWS, 3, COLS), np.int64)
    for r in range(ROWS):
        number, points[r] = decode_row(bytes(got[r * size:(r + 1) * size]), COLS)
        if number != r:
            raise ValueError(f"asked for row {r}, got row {number}")
    return points.transpose(1, 0, 2).reshape(3, -1)


def random_view(rng):
    q, r = np.linalg.qr(rng.normal(size=(3, 3)))
    pose = np.eye(4)
    pose[:3, :3], pose[:3, 3] = q * np.sign(np.diag(r)), rng.uniform(-5, 5, 3)
    return [quantize_rays(rng.uniform(-.7, .7, n), FMT) for n in (COLS, ROWS)], quantize_pose(pose, FMT)


def check_frames(fd: int, frames: int) -> bool:
    """Random lenses, positions and distances. A tenth of the readings are missing."""
    rng, wrong, missing, took = np.random.default_rng(0), 0, 0, []
    for _ in range(frames):
        rays, pose = random_view(rng)
        depth = rng.integers(150, 6000, (ROWS, COLS))
        depth[rng.random(depth.shape) < .1] = 0
        depth[rng.random(depth.shape) < .01] = 20_000       # too far to fit
        start = time.monotonic()
        got = run_frame(fd, depth, *rays, *pose)
        took.append(time.monotonic() - start)
        wrong += int((got != depth_to_world(depth, *rays, *pose, FMT)).any(0).sum())
        missing += int((got == MISSING).all(0).sum())
    n = frames * ROWS * COLS
    print(f"{'FAIL' if wrong else 'PASS'}  random frames: {n - wrong} of {n} points bit-exact, "
          f"{missing} marked missing, {np.median(took):.2f} s per frame")
    return not wrong


def check_refusals(fd: int) -> bool:
    """A damaged row is refused, and so is every row after a damaged pose."""
    rays, pose = random_view(np.random.default_rng(1))
    row = encode_row(5, np.full(COLS, 1000))
    bad_row, bad_pose = bytearray(row), bytearray(encode_pose(*pose))
    bad_row[10] ^= 1
    bad_pose[5] ^= 1
    want = bytes([ACK, ACK, REFUSAL, REFUSAL, REFUSAL])
    got = b"".join(ask(fd, bytes(m)) for m in
                   (encode_camera(*rays), encode_pose(*pose), bad_row, bad_pose, row))
    print(f"{'PASS' if got == want else 'FAIL'}  damaged row, damaged pose, row after it: board answered {got[2:].hex()}")
    return got == want


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port")
    parser.add_argument("--frames", type=int, default=5)
    args = parser.parse_args()
    ports = [args.port] if args.port else glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}; pass --port")
    fd = open_port(ports[0], BAUD)
    try:
        ok = all([check_frames(fd, args.frames), check_refusals(fd)])
    except ValueError as err:
        print(f"FAIL  {err}")
        ok = False
    finally:
        os.close(fd)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
