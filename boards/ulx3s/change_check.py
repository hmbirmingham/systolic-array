#!/usr/bin/env python3
"""Sends frames to the board and compares what it chooses to send with the golden model.

    bash boards/ulx3s/change_uart.sh --load
    .venv/bin/python boards/ulx3s/change_check.py [--port PATH]

Made-up frames, so it needs no scan. explore/mesh/lidar_changes_board.py runs the real ones.
Every choice, every depth and all three counts of work must match.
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

from change_protocol import decode_frame, encode_erase, encode_go  # noqa: E402
from change_ref import AXIS, blank, changes, directions  # noqa: E402
from depth_check import BAUD, COLS, FMT, ROWS, write_all  # noqa: E402
from depth_protocol import ACK, REFUSAL, encode_camera, encode_pose, encode_row  # noqa: E402
from depth_ref import MISSING, depth_to_world, quantize_pose, quantize_rays  # noqa: E402
from uart_echo_check import open_port  # noqa: E402

CLK_MHZ = 50            # the same number as in change_uart.sv


def reader(fd: int, quiet: float = 1):
    """A `read(n)` for decode_frame. Raises after `quiet` seconds of silence."""
    got = bytearray()

    def read(n):
        while len(got) < n:
            if not select.select([fd], [], [], quiet)[0]:
                raise ValueError(f"the board stopped after {len(got)} of {n} bytes: {bytes(got[-8:]).hex()}")
            got.extend(os.read(fd, 4096))
        out = bytes(got[:n])
        del got[:n]
        return out

    return read


def ask(fd: int, request: bytes, quiet: float = 1) -> bytes:
    write_all(fd, request)
    return reader(fd, quiet)(1)


def erase(fd: int) -> float:
    """Forgets the room. Returns how long that took."""
    start = time.monotonic()
    if ask(fd, encode_erase(), 10) != bytes([ACK]):
        raise ValueError("the board refused to erase")
    return time.monotonic() - start


def run_frame(fd: int, depth_mm, ray_x, ray_y, matrix, w: int, now: int):
    """One frame. Returns (send, depths, tally)."""
    load = [encode_camera(ray_x, ray_y), encode_pose(matrix, w), *(encode_row(r, d) for r, d in enumerate(depth_mm))]
    write_all(fd, b"".join(load))
    read = reader(fd)
    if read(len(load)) != bytes([ACK]) * len(load):
        raise ValueError("the board refused part of a frame")
    write_all(fd, encode_go(now))
    return decode_frame(read, ROWS * COLS)


def differences(got, want_send, depth_mm, work) -> int:
    """Readings decided differently or sent with another depth, plus counts that differ."""
    send, depth, tally = got
    want = np.where(want_send, np.asarray(depth_mm).reshape(-1), 0)
    return (int(((send != want_send) | (depth != want)).sum())
            + sum(a != b for a, b in zip((tally.steps, tally.reads, tally.writes), work)))


def check_frames(fd: int, frames: int) -> bool:
    """A bumpy wall seen from a hand that shakes, which jumps back halfway."""
    rng, wrong, sent = np.random.default_rng(0), 0, []
    words, near = blank()
    rays = [quantize_rays(np.linspace(-.6, .6, n), FMT) for n in (COLS, ROWS)]
    wall = 900 + (60 * np.sin(np.arange(ROWS)[:, None] / 9) * np.cos(np.arange(COLS) / 11)).astype(int)
    for f in range(frames):
        depth = wall + rng.integers(-4, 5, wall.shape) + 400 * (f >= frames // 2)
        depth[rng.random(depth.shape) < .1] = 0
        depth[rng.random(depth.shape) < .01] = 20_000       # too far to fit
        a, pose = rng.normal(0, .01), np.eye(4)
        pose[:3, :3], pose[:3, 3] = [[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]], rng.normal(0, .003, 3)
        lens, work, now = (*rays, *quantize_pose(pose, FMT)), np.zeros(3, np.int64), 1020 + f
        points = depth_to_world(depth, *lens, FMT)
        want = changes(words, near, points, (points != MISSING).all(0), depth.reshape(-1) * 2,
                       *directions(*lens[2:], *lens[:2]), now, AXIS, work)
        wrong += differences(run_frame(fd, depth, *lens, now), want, depth, work)
        sent.append(int(want.sum()))
    print(f"{'FAIL' if wrong else 'PASS'}  made-up frames: {wrong} differences in {frames * ROWS * COLS} readings, sent {sent}")
    return not wrong


def check_refusals(fd: int) -> bool:
    """A damaged row, then a frame asked for with that row in doubt."""
    row = bytearray(encode_row(5, np.full(COLS, 1000)))
    row[10] ^= 1
    got = ask(fd, bytes(row)) + ask(fd, encode_go(0))
    good = got == bytes([REFUSAL]) * 2
    print(f"{'PASS' if good else 'FAIL'}  damaged row, frame after it: board answered {got.hex()}")
    return good


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port")
    parser.add_argument("--frames", type=int, default=12)
    args = parser.parse_args()
    ports = [args.port] if args.port else glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}; pass --port")
    fd = open_port(ports[0], BAUD)
    try:
        print(f"      erasing {1 << sum(AXIS):,} words took {erase(fd):.2f} s")
        ok = all([check_frames(fd, args.frames), check_refusals(fd)])
    except ValueError as err:
        print(f"FAIL  {err}")
        ok = False
    finally:
        os.close(fd)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
