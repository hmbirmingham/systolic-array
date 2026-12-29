#!/usr/bin/env python3
"""Tests every word of the ULX3S's external memory, from the FPGA, at full speed.

    bash boards/ulx3s/sdram_test.sh 50 --load
    .venv/bin/python boards/ulx3s/sdram_test_check.py

I measure the size instead of trusting the parts list: if writing past the end
changes address 0, that is the end.
"""

import argparse
import glob
import os
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "golden")]

from array_check import BAUD  # noqa: E402
from array_speed_check import ask  # noqa: E402
from sdram_protocol import CHECK, REPLY_LEN, WRITE, decode_run, encode, pattern  # noqa: E402
from uart_echo_check import open_port  # noqa: E402

ADDRESS_BITS = 25           # the most a chip on this board can have
SCATTER = 0x9E3779B1        # odd, so stepping by it reaches every address once
WAIT_S = 10


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port")
    parser.add_argument("--mhz", type=float, default=50, help="the clock it was built for")
    args = parser.parse_args()
    ports = [args.port] if args.port else glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}; pass --port")
    fd, ok, late = open_port(ports[0], BAUD), True, 1

    def run(op, start, step, count, seed, when=None):
        got = decode_run(ask(fd, encode(op, late if when is None else when, start, step, count, seed), REPLY_LEN, 20))
        if got.words != count:
            raise ValueError(f"asked for {count} words, it did {got.words}")
        return got

    def report(good, text):
        nonlocal ok
        ok &= good
        print(f"{'PASS' if good else 'FAIL'}  {text}", flush=True)

    try:
        run(WRITE, 0, SCATTER, 100_000, 1)
        wrong = [run(CHECK, 0, SCATTER, 100_000, 1, when).wrong for when in range(4)]
        print("      wrong of 100,000 by when I sample: "
              + ", ".join(f"{2 + n / 2:g} clocks {w}" for n, w in enumerate(wrong)))
        report(0 in wrong, "some sampling time reads everything back")
        if not ok:
            return 1
        # Any that works will do. The middle one is my first choice.
        late = min((n for n in range(4) if wrong[n] == 0), key=lambda n: abs(n - 1))
        print(f"      using {2 + late / 2:g} clocks")

        wraps = []
        for bit in range(ADDRESS_BITS):
            run(WRITE, 0, 1, 1, 1)
            run(WRITE, 1 << bit, 1, 1, 2)
            if run(CHECK, 0, 1, 1, 1).wrong:
                wraps.append(bit)
        bits = wraps[0] if wraps else ADDRESS_BITS
        size = 1 << bits
        report(bits >= 24 and wraps == list(range(bits, ADDRESS_BITS)),
               f"{size * 2 / 2**20:g} MB: address bits 0 to {bits - 1} each reach a different word")

        # The tester counts in 25 bits and the pattern uses them all, so on a 32 MB chip
        # two addresses share a word but not a pattern. Checking in another order than I
        # wrote only works if both stay below `size`, as these last two do.
        for seed, start, step, name in ((11, 0, SCATTER, "scattered"), (0xF00D_CAFE, 0, SCATTER, "scattered"),
                                        (0x1234_5678, size - 1, -1, "backwards"), (13, 0, 1, "in order")):
            began = time.monotonic()
            wrote = run(WRITE, start, step, size, seed)
            took = time.monotonic() - began
            read = run(CHECK, start, step, size, seed)
            report(read.wrong == 0, f"every word, {name:9s}  {read.wrong} of {read.words} wrong  "
                   f"write {args.mhz * size / wrote.clocks:5.2f} M/s, read {args.mhz * size / read.clocks:5.2f} M/s"
                   + (f"  first {read.first:#x}, lines {read.bits:#06x}" if read.wrong else ""))
        print(f"      last write: {size / took / 1e6:.2f} M/s by the Mac's clock")

        time.sleep(WAIT_S)
        read = run(CHECK, size - 1, -1, size, seed)
        report(read.wrong == 0, f"untouched for {WAIT_S} s, then read backwards: {read.wrong} of {read.words} wrong")

        bad = 0xABCDEF
        run(WRITE, bad, 1, 1, seed + 1)
        read = run(CHECK, size - 1, -1, size, seed)
        report((read.wrong, read.first, read.bits) == (1, bad, pattern(bad, seed) ^ pattern(bad, seed + 1)),
               f"one wrong word planted at {bad:#x}: found {read.wrong}, at {read.first:#x}")
    except ValueError as err:
        report(False, str(err))
    finally:
        os.close(fd)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
