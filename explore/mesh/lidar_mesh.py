"""One real lidar frame -> fixed-point 3D points -> triangle mesh.

Same maths and gap rule as room_mesh.py, on a real room instead of a made-up one.
Checks the depth against a laser scanner over every frame that has one.
"""
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image

from lidar_scan import Scan
from room_mesh import FMT, GAP, GAP_MIN, OUT, draw, label
from transform_ref import (
    Format, accumulator_headroom, dequantize, error_bound_m, transform_exact, transform_fixed,
)

FRAME = "2877.116"      # toilet, basin and pedestal all in view
SIZES = ((256, 192), (160, 120), (80, 60))


def cells(w, h):
    """Which lidar pixels a smaller grid keeps."""
    return (np.floor((np.arange(h) + .5) * 192 / h).astype(int),
            np.floor((np.arange(w) + .5) * 256 / w).astype(int))


def to_points(depth_mm, k, v, u):
    fx, fy, cx, cy = k
    z = depth_mm / 1000.0
    return np.stack([(u[None] - cx) / fx * z, (v[:, None] - cy) / fy * z, z, np.ones_like(z)]).reshape(4, -1)


def squares(depth_mm):
    """2x2 squares that pass the gap rule and have all four readings."""
    z = depth_mm / 1000.0
    q = np.stack([z[:-1, :-1], z[:-1, 1:], z[1:, :-1], z[1:, 1:]])
    has = (q > 0).all(0)
    return has & (np.ptp(q, 0) <= np.maximum(GAP_MIN, GAP * q.min(0))), has


def triangles(ok):
    h, w = ok.shape[0] + 1, ok.shape[1] + 1
    i = np.arange(h * w).reshape(h, w)
    a, b, c, d = i[:-1, :-1][ok], i[:-1, 1:][ok], i[1:, :-1][ok], i[1:, 1:][ok]
    return np.concatenate([np.stack([a, c, b], 1), np.stack([b, c, d], 1)])


def view_pose(cam_to_world):
    """Camera to a level frame: x right, y up, z the way the camera faces."""
    up, look = np.array([0, 0, 1.0]), cam_to_world[:3, 2].copy()
    look[2] = 0
    look /= np.linalg.norm(look)
    level = np.eye(4)
    level[:3, :3] = np.stack([np.cross(look, up), up, look])
    level[:3, 3] = -level[:3, :3] @ (cam_to_world[:3, 3] * [1, 1, 0])
    return level @ cam_to_world


def cell_noise(depth_mm):
    """Cell-to-cell noise as a share of depth. Zero on any flat surface.

    1/depth is linear across a plane, so its second difference is only noise.
    """
    q = 1 / np.where(depth_mm > 0, depth_mm, np.nan)
    d2 = np.abs(q[:, :-2] - 2 * q[:, 1:-1] + q[:, 2:]) / q[:, 1:-1]
    return np.nanmedian(d2) / 0.6745 / np.sqrt(6)


def normals(P, tri):
    n = np.cross(P[tri[:, 1]] - P[tri[:, 0]], P[tri[:, 2]] - P[tri[:, 0]])
    return n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-15)


def fixed_points(pose, cam, fmt):
    return dequantize(transform_fixed(pose, cam, fmt), fmt)[:3].T


def show_formats(depth, k, pose):
    """How far each number format tilts the triangles, against floating point."""
    v, u = cells(160, 120)
    d = depth[np.ix_(v, u)]
    cam, tri = to_points(d, k, v, u), triangles(squares(d)[0])
    exact = normals(transform_exact(pose, cam)[:3].T, tri)
    print("\npoint format at 160x120: reach, step, triangle tilt from rounding (median, 90%)")
    for f_point in (8, 9, 10, 11):
        fmt = Format(14, f_point)
        dot = (normals(fixed_points(pose, cam, fmt), tri) * exact).sum(1)
        tilt = np.degrees(np.arccos(np.clip(dot, -1, 1)))
        print(f"  Q{15 - f_point}.{f_point:<3d} {fmt.point_extent:5.0f} m {1000 * fmt.point_resolution:6.2f} mm "
              f"{np.median(tilt):6.1f} deg {np.percentile(tilt, 90):6.1f} deg")


def missed_gaps(scan, t):
    """Per grid size: gaps the laser sees, and those with no lidar gap within 1 cell."""
    out = []
    for w, h in SIZES:
        at = np.ix_(*cells(w, h))
        (ok_d, has_d), (ok_r, has_r) = squares(scan.depth(t)[at]), squares(scan.reference(t)[at])
        gap, near = has_d & has_r & ~ok_r, np.pad(~ok_d, 1)
        near = np.max([near[1 + a:near.shape[0] - 1 + a, 1 + b:near.shape[1] - 1 + b]
                       for a in (-1, 0, 1) for b in (-1, 0, 1)], 0)
        out.append((gap.sum(), (gap & ~near).sum()))
    return np.array(out)


def compare(scan, t):
    d, r, c = scan.depth(t).astype(float), scan.reference(t).astype(float), scan.confidence(t)
    m = (d > 0) & (r > 0)
    ok_d, has_d = squares(d)
    ok_r, has_r = squares(r)
    both = has_d & has_r
    return (d - r)[m], r[m], c[m], (both & ok_r).sum(), (both & ok_r & ~ok_d).sum(), \
        cell_noise(d), (d == 0).mean()


def main():
    scan = Scan()
    depth, k = scan.depth(FRAME), scan.intrinsics(FRAME)
    ref = scan.reference(FRAME)
    cam_to_world, age = scan.camera_to_world(FRAME)
    pose = view_pose(cam_to_world)
    print(f"frame {FRAME}: {np.percentile(depth, 1) / 1000:.2f} to {np.percentile(depth, 99) / 1000:.2f} m, "
          f"pose {age * 1000:.0f} ms away")

    meshes = {}
    for w, h in SIZES:
        v, u = cells(w, h)
        for name, src in (("lidar", depth), ("laser", ref)):
            d = src[np.ix_(v, u)]
            cam = to_points(d, k, v, u)
            acc = transform_fixed(pose, cam, FMT)
            P = dequantize(acc, FMT)[:3].T
            err = np.abs(P - transform_exact(pose, cam)[:3].T).max() * 1000
            bound = error_bound_m(pose, np.abs(cam[:3]).max(), FMT) * 1000
            assert err <= bound, (err, bound)
            ok, has = squares(d)
            meshes[name, w] = P, triangles(ok)
            if name == "lidar":
                print(f"{w}x{h}: {w * h} points, {2 * ok.sum()} of {2 * ok.size} triangles kept, "
                      f"number format error max {err:.2f} mm (bound {bound:.2f} mm), "
                      f"accumulator {accumulator_headroom(acc)} of 31 bits")

    show_formats(depth, k, pose)

    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(lambda t: compare(scan, t), scan.ref_times))
        found = sum(pool.map(lambda t: missed_gaps(scan, t), scan.ref_times))
    e, r, c = (np.concatenate([row[n] for row in rows]) for n in range(3))
    print(f"\nagainst the laser scanner, {len(rows)} frames, {len(e)} readings, "
          f"{np.percentile(r, 1) / 1000:.2f} to {np.percentile(r, 99) / 1000:.2f} m")
    print("  confidence   share   median error   90% within   average offset (median)")
    for name, m in (("all", c >= 0), ("high", c == 2), ("medium", c == 1), ("low", c == 0)):
        a = np.abs(e[m])
        print(f"  {name:10s} {m.mean():6.1%} {np.median(a):9.1f} mm {np.percentile(a, 90):9.1f} mm "
              f"{np.median(e[m]):+9.1f} mm")
    good, dropped = (sum(row[n] for row in rows) for n in (3, 4))
    print(f"  squares the laser keeps but the lidar drops: {dropped / good:.2%} of {good}")
    for (w, h), (gaps, missed) in zip(SIZES, found):
        print(f"  gaps the laser sees with no lidar gap within one cell, {w}x{h}: {missed / gaps:.1%} of {gaps}")
    print(f"  cell-to-cell noise, median frame: {np.median([row[5] for row in rows]):.3%} of depth")
    print(f"  missing readings: {np.mean([row[6] for row in rows]):.2%}")
    per = [np.median(np.abs(row[0])) for row in rows]
    n = scan.ref_times.index(FRAME)
    print(f"  median error per frame: {min(per):.1f} to {max(per):.1f} mm, this frame {per[n]:.1f} mm")

    # Look from beside the sensor, not from it, or any depth would look right.
    centre = np.median(meshes["lidar", 160][0], 0)
    cam_at = pose[:3, 3]
    side = centre + (cam_at - centre) * 1.05 + [0.45, 0.25, 0]
    look = dict(eye=side, at=centre, tint=(centre[2] - .8, centre[2] + .8))
    g = np.uint8(255 * np.clip(1 - (depth / 1000 - .3) / 2.4, 0, 1))
    v, u = cells(160, 120)
    fine = fixed_points(pose, to_points(depth[np.ix_(v, u)], k, v, u), Format(14, 10))
    grey = np.full((600, 1024, 3), (16, 18, 24), np.uint8)
    grey[:, 112:912] = np.array(Image.fromarray(g).resize((800, 600)).convert("RGB"))
    sheet = Image.new("RGB", (2060, 1212), (255, 255, 255))
    panels = (label(grey, "1. Lidar depth, 256x192 (brighter = closer)"),
              label(draw(*meshes["lidar", 160], **look), "2. Lidar mesh, 160x120, points in Q7.8"),
              label(draw(fine, meshes["lidar", 160][1], **look), "3. The same mesh, points in Q5.10"),
              label(draw(*meshes["laser", 160], **look), "4. Laser scanner, same view, points in Q7.8"))
    for n, im in enumerate(panels):
        sheet.paste(im, ((n % 2) * 1036, (n // 2) * 612))
    out = sys.argv[1] if len(sys.argv) > 1 else OUT / "lidar_mesh.png"
    sheet.save(out)


if __name__ == "__main__":
    main()
