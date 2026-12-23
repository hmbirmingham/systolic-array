"""The whole room, with every frame's points moved into place by the array on the ULX3S.

    python3 explore/mesh/lidar_room.py          # finds the corrected positions
    bash boards/ulx3s/array_uart.sh --load      # once per power-up
    python3 explore/mesh/lidar_room_fpga.py     # about 4 minutes

The Mac turns depth into points and builds the mesh. The board does the 4x4 transform for
every frame. Every word it sends back must equal the fixed-point reference.
"""
import glob
import os
import sys
import time
from types import SimpleNamespace

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

from lidar_fpga import FMT, H, W, run_on_board
from lidar_mesh import cells, normals, to_points
from lidar_room import AT, EYE, Frame, box, fuse, look_inside, main_piece
from lidar_scan import Scan
from room_mesh import OUT, label
from transform_ref import dequantize, quantize_points, quantize_transform, transform_exact, transform_fixed

from array_check import BAUD, open_port  # lidar_fpga put it on the path


def small_frame(frame, world, pose):
    """One frame at W x H for `fuse`, with its surface taken from world points (4, N).

    `fuse` measures along the camera's view, so the points go back to the camera's axes.
    """
    v, u = cells(W, H)
    p = ((world[:3].T - pose[:3, 3]) @ pose[:3, :3]).reshape(H, W, 3)
    fx, fy, cx, cy = frame.k
    sx, sy = W / 256, H / 192
    k = fx * sx, fy * sy, (cx + .5) * sx - .5, (cy + .5) * sy - .5
    return SimpleNamespace(p=p, z=p[..., 2], good=frame.good[np.ix_(v, u)], k=k)


def gap_between(a, b):
    """Distance from each vertex of mesh a to the surface of mesh b, mm."""
    P, tri = b
    n = np.zeros_like(P)
    for c in range(3):
        np.add.at(n, tri[:, c], normals(P, tri))
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-15
    near = cKDTree(P).query(a[0], workers=4)[1]
    return np.abs(((a[0] - P[near]) * n[near]).sum(1)) * 1000


def main():
    ports = glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}")
    scan = Scan()
    saved = OUT / "data" / scan.scan / "room.npz"
    if not saved.exists():
        sys.exit("run lidar_room.py first, it works out where each frame goes")
    with np.load(saved) as room:
        times, poses = [str(t) for t in room["times"]], room["aligned"]
    v, u = cells(W, H)
    clouds = [to_points(scan.depth(t)[np.ix_(v, u)], scan.intrinsics(t), v, u) for t in times]

    words, took = [], []
    fd = open_port(ports[0], BAUD)
    try:
        for cloud, pose in zip(clouds, poses):
            matrix, w_scale = quantize_transform(pose, FMT)
            points = quantize_points(cloud, FMT, w_scale)
            start = time.monotonic()
            words.append(run_on_board(fd, matrix, points))
            took.append(time.monotonic() - start)
    finally:
        os.close(fd)

    n = sum(w.shape[1] for w in words)
    wrong = sum((w != transform_fixed(T, c, FMT).astype(np.int64)).any(0).sum() for w, T, c in zip(words, poses, clouds))
    exact = [transform_exact(T, c) for T, c in zip(poses, clouds)]
    board = [dequantize(w, FMT) for w in words]
    print(f"{len(words)} frames of {W}x{H}, {n} points, {sum(took):.0f} s over serial, "
          f"{np.median(took):.2f} s per frame, slowest {max(took):.2f} s")
    print(f"points from the board that differ from the reference: {wrong}")
    print(f"largest error against floating point: {max(np.abs(b - e)[:3].max() for b, e in zip(board, exact)) * 1000:.2f} mm")

    frames = [Frame(scan, t) for t in times]
    look = dict(eye=np.array(EYE), at=np.array(AT), tint=(-1.6, 1.4))
    sheet, rooms = Image.new("RGB", (2060, 600), (255, 255, 255)), []
    corners = None
    for i, (world, text) in enumerate(((exact, "1. Points moved by the Mac, floating point"),
                                       (board, "2. Points moved by the FPGA, 16-bit"))):
        small = [small_frame(f, w, T) for f, w, T in zip(frames, world, poses)]
        corners = corners or box(small, poses)          # one grid for both rooms
        P, tri, _ = fuse(small, poses, corners)
        tri = main_piece(P, tri)
        used, tri = np.unique(tri, return_inverse=True)
        rooms.append((P[used], tri.reshape(-1, 3)))
        print(f"{text[3:]}: {len(tri.reshape(-1, 3))} triangles in the bathroom")
        sheet.paste(label(look_inside(*rooms[-1], **look), text), (i * 1036, 0))
    d = gap_between(rooms[1], rooms[0])
    print(f"distance between the two rooms: median {np.median(d):.2f} mm, 90% {np.percentile(d, 90):.2f} mm, "
          f"99% {np.percentile(d, 99):.2f} mm")
    np.savez_compressed(OUT / "data" / scan.scan / "board_room.npz", words=np.array(words, np.int32), times=times)
    sheet.save(OUT / "lidar_room_fpga.png")
    return int(wrong > 0)


if __name__ == "__main__":
    sys.exit(main())
