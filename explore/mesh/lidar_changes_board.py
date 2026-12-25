"""The change-only rule on the ULX3S, over a whole real scan.

    python3 explore/mesh/lidar_room.py            # once, for the corrected positions
    bash boards/ulx3s/change_uart.sh --load       # once per power-up
    python3 explore/mesh/lidar_changes_board.py   # about 4 minutes

The scene is "a to b" from lidar_moves.py: the real room, with a drawn box that moves
halfway. The Mac sends depth, slopes and position. The board makes the points, decides, and
answers with the readings worth sending. Every answer must equal golden/change_ref.py.
"""
import glob
import os
import sys
import time

import numba
import numpy as np

from lidar_changes import FMT
from lidar_fpga import BAUD, open_port
from lidar_moves import scenes
from lidar_room_fpga import H, W

from change_check import CLK_MHZ, differences, erase, run_frame
from change_protocol import packed_size
from change_ref import AXIS, blank, changes, directions


def main():
    ports = glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}")
    s, decide = scenes()["a to b"], numba.njit(changes)
    words, near = blank()
    wrong, size, took, tallies = 0, [], [], []
    fd = open_port(ports[0], BAUD)
    try:
        print(f"erased in {erase(fd):.2f} s", flush=True)
        for f, (depth, ray_x, ray_y, matrix, w) in enumerate(s.asked):
            work = np.zeros(3, np.int64)
            want = decide(words, near, s.points[f], s.good[f], depth.reshape(-1).astype(np.int64) << FMT.s,
                          *directions(matrix, w, ray_x, ray_y), f, AXIS, work)
            start = time.monotonic()
            got = run_frame(fd, depth, ray_x, ray_y, matrix, w, f)
            took.append(time.monotonic() - start)
            differ = differences(got, want, depth, work)
            if differ:
                print(f"frame {f}: {differ} differences", flush=True)
            wrong += differ
            size.append(packed_size(got[0]))
            tallies.append(got[2])
    finally:
        os.close(fd)
    one, two = (np.array([getattr(t, n) for t in tallies]) / CLK_MHZ / 1000 for n in ("clocks1", "clocks2"))
    print(f"{len(size)} frames of {W}x{H}, {np.median(took):.2f} s each over serial")
    print(f"differences from the reference: {wrong} in {len(size) * W * H:,} readings")
    print(f"sent {np.mean(size) / 1000:.2f} KB a frame, most {max(size) / 1000:.1f}")
    print("on the board, ms a frame      mean    most")
    for what, ms in (("points and their cubes", one), ("looking through", two), ("both", one + two)):
        print(f"{what:27s} {ms.mean():6.1f} {ms.max():7.1f}")
    return int(wrong > 0)


if __name__ == "__main__":
    sys.exit(main())
