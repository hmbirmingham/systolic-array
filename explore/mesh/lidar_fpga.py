"""Sends one real lidar frame through the array on the ULX3S and meshes the reply.

    bash boards/ulx3s/array_uart.sh --load      # once per power-up
    python3 explore/mesh/lidar_fpga.py

Needs NumPy, Pillow, the scan (see lidar_scan.py) and the board plugged in.
Every word from the board must equal the fixed-point reference.
"""
import glob
import os
import sys
import time

import numpy as np
from PIL import Image

from lidar_mesh import FRAME, cells, squares, to_points, triangles, view_pose
from lidar_scan import Scan
from room_mesh import OUT, draw, label
from transform_ref import Format, dequantize, quantize_points, quantize_transform, tiles, transform_exact, transform_fixed

sys.path.insert(0, str(OUT.parents[1] / "boards" / "ulx3s"))
from array_check import exchange, open_port  # noqa: E402
from tile_protocol import REPLY_LEN, decode_reply, encode_request  # noqa: E402

FMT = Format(14, 10)    # 1 mm steps, 32 m reach
W, H = 160, 120
BATCH = 3               # requests in flight. The board queues 256 bytes, almost four.


def run_on_board(fd, matrix, points):
    """Transform (4, N) quantized points, four per tile. Returns (4, N) words."""
    blocks, out = [b for b, _ in tiles(points)], []
    for n in range(0, len(blocks), BATCH):
        group = blocks[n:n + BATCH]
        got = exchange(fd, b"".join(encode_request(matrix, b) for b in group), REPLY_LEN * len(group))
        out += [decode_reply(got[i * REPLY_LEN:(i + 1) * REPLY_LEN]) for i in range(len(group))]
    return np.hstack(out)[:, :points.shape[1]]


def main():
    ports = glob.glob("/dev/cu.usbserial-*")
    if len(ports) != 1:
        sys.exit(f"expected one serial port, found {ports}")
    scan = Scan()
    v, u = cells(W, H)
    depth = scan.depth(FRAME)[np.ix_(v, u)]
    pose = view_pose(scan.camera_to_world(FRAME)[0])
    cam = to_points(depth, scan.intrinsics(FRAME), v, u)

    matrix, w_scale = quantize_transform(pose, FMT)
    points = quantize_points(cam, FMT, w_scale)
    fd = open_port(ports[0])
    start = time.monotonic()
    try:
        board = run_on_board(fd, matrix, points)
    finally:
        os.close(fd)
    took = time.monotonic() - start

    want = transform_fixed(pose, cam, FMT).astype(np.int64)
    wrong = (board != want).any(0).sum()
    print(f"{W}x{H} frame, {board.shape[1]} points in {board.shape[1] // 4} tiles, {took:.1f} s over serial")
    print(f"points from the board that differ from the reference: {wrong}")
    P = dequantize(board, FMT)[:3].T
    err = np.abs(P - transform_exact(pose, cam)[:3].T).max() * 1000
    print(f"largest error against floating point: {err:.2f} mm")

    tri = triangles(squares(depth)[0])
    centre = np.median(P, 0)
    eye = centre + (pose[:3, 3] - centre) * 1.05 + [0.45, 0.25, 0]
    look = dict(eye=eye, at=centre, tint=(centre[2] - .8, centre[2] + .8))
    img = draw(P, tri, **look)
    same = np.array_equal(img, draw(dequantize(want, FMT)[:3].T, tri, **look))
    print(f"mesh: {len(tri)} triangles, picture identical to the one from the Mac's points: {same}")
    np.savez_compressed(OUT / "data" / scan.scan / f"board_{FRAME}_{W}x{H}.npz", words=board, matrix=matrix, points=points)
    label(img, "Real lidar frame, points computed on the FPGA").save(OUT / "lidar_fpga.png")
    return int(wrong > 0 or not same)


if __name__ == "__main__":
    sys.exit(main())
