"""The whole room again, but the board now starts from raw lidar depth.

    python3 explore/mesh/lidar_room.py          # finds the corrected positions
    bash boards/ulx3s/depth_uart.sh --load      # once per power-up
    python3 explore/mesh/lidar_depth_fpga.py [--frames N]

The Mac sends distances and gets points in the room back. It only builds the mesh. Every
coordinate must equal golden/depth_ref.py.
"""
import argparse
import glob
import os
import sys
import time

import numpy as np

from lidar_depth_format import slopes
from lidar_mesh import cells, to_points
from lidar_room import Frame, box, fuse, main_piece
from lidar_room_fpga import H, W, gap_between, small_frame
from lidar_scan import Scan
from room_mesh import OUT
from transform_ref import transform_exact

from depth_check import BAUD, FMT, open_port, run_frame  # lidar_fpga put it on the path
from depth_ref import depth_to_world, quantize_pose, quantize_rays


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames", type=int)
    args = parser.parse_args()
    ports = glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}")
    scan = Scan()
    saved = OUT / "data" / scan.scan / "room.npz"
    if not saved.exists():
        sys.exit("run lidar_room.py first, it works out where each frame goes")
    with np.load(saved) as room:
        times, poses = [str(t) for t in room["times"]][:args.frames], room["aligned"][:args.frames]
    v, u = cells(W, H)
    jobs = []
    for t, T in zip(times, poses):
        sx, sy = slopes(scan.intrinsics(t), v, u)
        jobs.append((scan.depth(t)[np.ix_(v, u)], quantize_rays(sx, FMT), quantize_rays(sy, FMT), *quantize_pose(T, FMT)))

    got, took = [], []
    fd = open_port(ports[0], BAUD)
    try:
        for job in jobs:
            start = time.monotonic()
            got.append(run_frame(fd, *job))
            took.append(time.monotonic() - start)
    finally:
        os.close(fd)

    wrong = sum(int((g != depth_to_world(*job, FMT)).any(0).sum()) for g, job in zip(got, jobs))
    exact = [transform_exact(T, to_points(job[0], scan.intrinsics(t), v, u))[:3] for t, T, job in zip(times, poses, jobs)]
    board = [g * FMT.step_mm / 1000 for g in got]
    error = max(np.abs(b - e).max() for b, e in zip(board, exact)) * 1000
    print(f"{len(got)} frames of {W}x{H}, {sum(g.shape[1] for g in got)} points, {sum(took):.1f} s over serial, "
          f"{np.median(took):.2f} s per frame, slowest {max(took):.2f} s")
    print(f"points from the board that differ from the reference: {wrong}")
    print(f"largest error against floating point: {error:.2f} mm")
    if args.frames:
        return int(wrong > 0)

    frames = [Frame(scan, t) for t in times]
    rooms, corners = [], None
    for world in (exact, board):
        small = [small_frame(f, w, T) for f, w, T in zip(frames, world, poses)]
        corners = corners or box(small, poses)          # one grid for both rooms
        P, tri, _ = fuse(small, poses, corners)
        tri = main_piece(P, tri)
        used, tri = np.unique(tri, return_inverse=True)
        rooms.append((P[used], tri.reshape(-1, 3)))
    d = gap_between(rooms[1], rooms[0])
    print(f"room from the board: {len(rooms[1][1])} triangles, from floating point: {len(rooms[0][1])}")
    print(f"distance between the two rooms: median {np.median(d):.2f} mm, 99% {np.percentile(d, 99):.2f} mm")
    return int(wrong > 0)


if __name__ == "__main__":
    sys.exit(main())
