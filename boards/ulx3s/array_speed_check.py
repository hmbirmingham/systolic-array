#!/usr/bin/env python3
"""Measures how fast the array runs on the board, without the serial link in the way.

    bash boards/ulx3s/array_speed.sh 75 --load
    .venv/bin/python boards/ulx3s/array_speed_check.py

The FPGA runs stored tiles in a loop, checks every word it reads out and counts its own
clocks. The clock's frequency comes from a second counter on the board's 25 MHz crystal,
and I time one long run on the Mac as well, so the figure does not rest on one counter.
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

from array_check import BAUD  # noqa: E402
from array_model import matmul_reference  # noqa: E402
from timer_protocol import (  # noqa: E402
    BACK_TO_BACK, EVERY_TILE, REPLY_LEN, decode_run, encode_load, encode_run, expected_clocks,
    expected_words, load_reply,
)
from uart_echo_check import open_port  # noqa: E402

STORED = 64             # the same number as TILES in array_timer.sv
SETS = 5                # different random tiles, 64 at a time
NAMES = {EVERY_TILE: "every tile read out", BACK_TO_BACK: "calculation only"}


def ask(fd: int, request: bytes, count: int, wait_s: float) -> bytes:
    while request:
        select.select([], [fd], [], 1)
        request = request[os.write(fd, request[:512]):]
    got, deadline = b"", time.monotonic() + wait_s
    while len(got) < count and time.monotonic() < deadline:
        if select.select([fd], [], [], 0.05)[0]:
            got += os.read(fd, 4096)
    return got


def load(fd: int, a, b, products=None) -> None:
    request = encode_load(a, b, products)
    if ask(fd, request, 1, 2) != load_reply(request):
        raise ValueError("the board did not confirm the load; is array_speed loaded?")


def run(fd: int, mode: int, tiles: int):
    return decode_run(ask(fd, encode_run(mode, tiles), REPLY_LEN, 20))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port")
    args = parser.parse_args()
    ports = [args.port] if args.port else glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}; pass --port")
    fd, ok = open_port(ports[0], BAUD), True
    try:
        rng, total = np.random.default_rng(0), {}
        for _ in range(SETS):
            a, b = rng.integers(-(2**15), 2**15, size=(2, STORED, 4, 4), dtype=np.int64)
            load(fd, a, b)
            for mode in (EVERY_TILE, BACK_TO_BACK):
                tiles = 1_000_000
                got = run(fd, mode, tiles)
                counted = got.clocks == expected_clocks(mode, tiles) and got.words == expected_words(mode, tiles)
                ok &= counted and got.wrong == 0
                t = total.setdefault(mode, [0, 0, 0, 0, True])
                for n, value in enumerate((got.clocks, got.ref_clocks, got.words, got.wrong)):
                    t[n] += value
                t[4] &= counted
        for mode, (clocks, ref, words, wrong, counted) in total.items():
            mhz, rate = 25 * clocks / ref, SETS * tiles * 25e6 / ref
            print(f"{'PASS' if counted and not wrong else 'FAIL'}  {NAMES[mode]:20s} {mhz:7.2f} MHz  "
                  f"{clocks / (SETS * tiles):5.2f} clocks/tile  {rate / 1e6:6.3f} Mtile/s  {rate * 4 / 1e6:6.2f} Mpoint/s  "
                  f"{wrong} of {words} words wrong{'' if counted else '  COUNTS OFF'}")

        if ok:
            tiles = 12_000_000
            start = time.monotonic()
            got = run(fd, EVERY_TILE, tiles)
            took = time.monotonic() - start
            print(f"      by the Mac's clock: {tiles / took / 1e6:.3f} Mtile/s over {took:.2f} s")
            bad = np.stack([matmul_reference(x, y, 32) for x, y in zip(a, b)])
            bad[37, 2, 1] ^= 1 << 9
            load(fd, a, b, bad)
            got = run(fd, EVERY_TILE, 1000 * STORED)
            ok &= got.wrong == 1000
            print(f"{'PASS' if got.wrong == 1000 else 'FAIL'}  one wrong answer planted, 1,000 passes: "
                  f"reported {got.wrong} times")
    except ValueError as err:
        print(f"FAIL  {err}")
        ok = False
    finally:
        os.close(fd)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
