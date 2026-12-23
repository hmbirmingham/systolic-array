"""Which number format lets the FPGA turn raw lidar depth into points?

    python3 explore/mesh/lidar_room.py             # once, for the frame positions
    python3 explore/mesh/lidar_depth_format.py

Runs golden/depth_ref.py on every frame of the room at 160x120 and compares it with
floating point. No board needed.
"""
import sys

import numpy as np

from lidar_mesh import cells, normals, squares, to_points, triangles
from lidar_room import Frame, box, fuse, main_piece
from lidar_room_fpga import FMT, H, W, gap_between, small_frame
from lidar_scan import Scan
from room_mesh import OUT
from transform_ref import dequantize, transform_exact, transform_fixed

from depth_ref import (  # transform_ref's folder is already on the path
    DepthFormat, camera_points, error_bound_mm, move, quantize_pose, quantize_rays,
)


def slopes(k, v, u):
    fx, fy, cx, cy = k
    return (u - cx) / fx, (v - cy) / fy


def from_depth(depth, k, v, u, pose, fmt):
    """World points (3, N) in metres, and the widest sum in the array."""
    sx, sy = slopes(k, v, u)
    points, usable = camera_points(depth, quantize_rays(sx, fmt), quantize_rays(sy, fmt), fmt)
    out, sums, fits = move(points, *quantize_pose(pose, fmt), fmt)
    if not (usable & fits).all():
        raise ValueError(f"some points do not fit {fmt}")
    return out * fmt.step_mm / 1000, int(np.abs(sums).max())


def tilt(P, exact, tri):
    dot = (normals(P.T, tri) * normals(exact.T, tri)).sum(1)
    return np.degrees(np.arccos(np.clip(dot, -1, 1)))


def main():
    scan = Scan()
    saved = OUT / "data" / scan.scan / "room.npz"
    if not saved.exists():
        sys.exit("run lidar_room.py first")
    with np.load(saved) as room:
        times, poses = [str(t) for t in room["times"]], room["aligned"]
    v, u = cells(W, H)
    depths = [scan.depth(t)[np.ix_(v, u)] for t in times]
    ks = [scan.intrinsics(t) for t in times]
    clouds = [to_points(d, k, v, u) for d, k in zip(depths, ks)]
    exact = [transform_exact(T, c)[:3] for T, c in zip(poses, clouds)]
    tris = [triangles(squares(d)[0]) for d in depths]
    far = max(d.max() for d in depths) / 1000
    steep = max(np.abs(np.concatenate(slopes(k, v, u))).max() for k in ks)
    print(f"{len(times)} frames of {W}x{H}, depth to {far:.2f} m, steepest ray {steep:.3f}")
    print("format                           reach   error max  median   bound   tilt median   90%   widest sum")

    def row(name, reach, worlds, bound, widest):
        e = np.concatenate([np.abs(p - q).max(0) for p, q in zip(worlds, exact)]) * 1000
        t = np.concatenate([tilt(p, q, tri) for p, q, tri in zip(worlds, exact, tris)])
        print(f"{name:32s} {reach:5.1f} m {e.max():7.2f} mm {np.median(e):5.2f} mm {bound:>8s} "
              f"{np.median(t):8.2f} deg {np.percentile(t, 90):5.2f} deg  {widest}")

    now = [transform_fixed(T, c, FMT).astype(np.int64) for T, c in zip(poses, clouds)]
    row("now: points from the Mac, 32 bit", FMT.point_extent, [dequantize(p, FMT)[:3] for p in now], "",
        f"{int(max(np.abs(p).max() for p in now)).bit_length()} bits")
    for fmt in [DepthFormat(s, f) for s, f in ((0, 16), (1, 12), (1, 14), (1, 16), (2, 16))]:
        got = [from_depth(d, k, v, u, T, fmt) for d, k, T in zip(depths, ks, poses)]
        bound = max(error_bound_mm(T, far, steep, fmt) for T in poses)
        row(f"{fmt.step_mm:g} mm steps, {fmt.f_ray} bit rays", fmt.reach_m, [g[0] for g in got], f"{bound:.2f} mm",
            f"{max(g[1] for g in got).bit_length()} bits")

    fmt = DepthFormat()
    frames = [Frame(scan, t) for t in times]
    rooms, corners = [], None
    for worlds in (exact, [from_depth(d, k, v, u, T, fmt)[0] for d, k, T in zip(depths, ks, poses)]):
        small = [small_frame(f, w, T) for f, w, T in zip(frames, worlds, poses)]
        corners = corners or box(small, poses)          # one grid for both rooms
        P, tri, _ = fuse(small, poses, corners)
        tri = main_piece(P, tri)
        used, tri = np.unique(tri, return_inverse=True)
        rooms.append((P[used], tri.reshape(-1, 3)))
    d = gap_between(rooms[1], rooms[0])
    print(f"room from {fmt.step_mm:g} mm steps against floating point: {len(rooms[1][1])} and {len(rooms[0][1])} triangles, "
          f"surfaces {np.median(d):.2f} mm apart (median), 99% within {np.percentile(d, 99):.2f} mm")


if __name__ == "__main__":
    main()
