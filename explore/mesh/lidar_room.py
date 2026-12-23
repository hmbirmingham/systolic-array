"""Many real lidar frames -> one mesh of the room.

Takes 71 frames spread over the scan, places each with its recorded position, corrects
the drift in those positions, and averages the depth into one surface.

Needs scikit-image and SciPy as well as NumPy and Pillow.
"""
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from skimage.measure import marching_cubes

from lidar_scan import Scan, rotation
from room_mesh import OUT, draw, label

FRAMES = 71            # about one every half second
FAR_APART = 5.0         # seconds. Later than this counts as coming back to a place.
MATCH = 0.15            # m. Surfaces further apart than this are different surfaces.
SINGLE = 10             # the frame shown on its own
VOXEL = 0.02            # m
SEEN = 3                # frames that must have measured a voxel before I trust it
EYE, AT = (-.9, 2.0, -1.55), (1.35, -.1, -.3)   # x right, y up, z away
SLICE = 0.5             # m, height of the slice in the scan's own axes
V, U = np.mgrid[:192, :256]


class Frame:
    """Points and surface directions of one frame, in the camera's own axes."""

    def __init__(self, scan, t):
        self.t, self.k = float(t), scan.intrinsics(t)
        self.z = z = scan.depth(t) / 1000.0
        fx, fy, cx, cy = self.k
        self.p = p = np.stack([(U - cx) / fx * z, (V - cy) / fy * z, z], -1)
        n = np.zeros_like(p)
        n[2:-2, 2:-2] = np.cross(p[4:, 2:-2] - p[:-4, 2:-2], p[2:-2, 4:] - p[2:-2, :-4])
        size = np.linalg.norm(n, axis=-1, keepdims=True)
        self.n = n / np.maximum(size, 1e-12)
        q = np.stack([z[2:-2, 2:-2], z[:-4, 2:-2], z[4:, 2:-2], z[2:-2, :-4], z[2:-2, 4:]])
        self.good = np.zeros(z.shape, bool)         # high confidence, away from edges
        self.good[2:-2, 2:-2] = (q.min(0) > 0) & (np.ptp(q, 0) < .04 * q[0])
        self.good &= (scan.confidence(t) == 2) & (size[..., 0] > 0)


def match(a, b, Ta, Tb):
    """Where frame a's points land on frame b's surface.

    Returns world points, b's surface direction there, and the distance to b's surface
    along it. Zero distance means the two frames agree.
    """
    x = a.p[a.good][::2] @ Ta[:3, :3].T + Ta[:3, 3]
    na = a.n[a.good][::2] @ Ta[:3, :3].T
    q = (x - Tb[:3, 3]) @ Tb[:3, :3]
    fx, fy, cx, cy = b.k
    front = q[:, 2] > .2
    x, na, q = x[front], na[front], q[front]
    u = np.rint(q[:, 0] / q[:, 2] * fx + cx).astype(int)
    v = np.rint(q[:, 1] / q[:, 2] * fy + cy).astype(int)
    ok = (u >= 0) & (u < 256) & (v >= 0) & (v < 192)
    x, na, u, v = x[ok], na[ok], u[ok], v[ok]
    nb = b.n[v, u] @ Tb[:3, :3].T
    d = ((x - (b.p[v, u] @ Tb[:3, :3].T + Tb[:3, 3])) * nb).sum(1)
    ok = b.good[v, u] & ((na * nb).sum(1) > .8) & (np.abs(d) < MATCH)
    return x[ok], nb[ok], d[ok]


def align(frames, poses, pairs, rounds=25):
    """Nudge every pose so matched surfaces meet.

    Matching says how frames sit against each other, not where the room is, so at the end
    I shift everything back to the average recorded position. Neighbouring poses are held together softly, because their recorded motion is good.
    """
    poses, n = [p.copy() for p in poses], len(poses)
    # What a step between neighbours may change: about 0.3 degrees and 5 mm.
    hold = np.diag([1 / .005 ** 2] * 6)
    start = [p.copy() for p in poses]
    with ThreadPoolExecutor(6) as pool:
        for step in range(rounds):
            H, g = np.zeros((6 * n, 6 * n)), np.zeros(6 * n)
            limit = max(.03, .15 * .85 ** step)     # trust far matches less each round
            got = pool.map(lambda ij: match(frames[ij[0]], frames[ij[1]], poses[ij[0]], poses[ij[1]]), pairs)
            for (i, j), (x, nb, d) in zip(pairs, got):
                if len(d) < 1000:
                    continue
                J = np.hstack([np.cross(x, nb), nb])
                w = np.maximum(0, 1 - (d / limit) ** 2) ** 2 / .01 ** 2 * min(1, 300 / len(d))
                h, b = (J * w[:, None]).T @ J, J.T @ (w * d)
                si, sj = slice(6 * i, 6 * i + 6), slice(6 * j, 6 * j + 6)
                H[si, si] += h; H[sj, sj] += h; H[si, sj] -= h; H[sj, si] -= h
                g[si] += b; g[sj] -= b
            for i in range(n - 1):
                si, sj = slice(6 * i, 6 * i + 6), slice(6 * i + 6, 6 * i + 12)
                now = small(poses[i + 1] @ np.linalg.inv(start[i + 1])) - small(poses[i] @ np.linalg.inv(start[i]))
                H[si, si] += hold; H[sj, sj] += hold; H[si, sj] -= hold; H[sj, si] -= hold
                g[sj] += hold @ now; g[si] -= hold @ now
            move = np.zeros(6 * n)
            move[6:] = -np.linalg.solve(H[6:, 6:], g[6:])
            for i in range(n):
                T = np.eye(4)
                T[:3, :3], T[:3, 3] = rotation(move[6 * i:6 * i + 3]), move[6 * i + 3:6 * i + 6]
                poses[i] = T @ poses[i]
    mean = np.mean([small(p @ np.linalg.inv(s)) for p, s in zip(poses, start)], 0)
    back = np.eye(4)
    back[:3, :3], back[:3, 3] = rotation(mean[:3]), mean[3:]
    return [np.linalg.inv(back) @ p for p in poses]


def small(T):
    """A small motion as six numbers: turn, then shift."""
    R = T[:3, :3]
    return np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1], *(2 * T[:3, 3])]) / 2


def carry(frames, poses, fit, fixed):
    """Give every frame the correction of the fitted frames before and after it."""
    fix = np.array([small(f @ np.linalg.inv(poses[i])) for i, f in zip(fit, fixed)])
    t = [frames[i].t for i in fit]
    out = []
    for f, p in zip(frames, poses):
        c, T = np.array([np.interp(f.t, t, fix[:, n]) for n in range(6)]), np.eye(4)
        T[:3, :3], T[:3, 3] = rotation(c[:3]), c[3:]
        out.append(T @ p)
    return out


def agreement(frames, poses, pairs):
    """Distance between the same surface seen in two frames, mm."""
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda ij: match(frames[ij[0]], frames[ij[1]], poses[ij[0]], poses[ij[1]])[2], pairs))
    got = [d for d in got if len(d) >= 1000]
    d = np.abs(np.concatenate(got)) * 1000
    return len(got), np.median(d), np.percentile(d, 90)


def box(frames, poses):
    """Opposite corners of the space the frames cover."""
    cloud = np.concatenate([f.p[f.good] @ T[:3, :3].T + T[:3, 3] for f, T in zip(frames, poses)])
    return np.percentile(cloud, .1, 0) - .1, np.percentile(cloud, 99.9, 0) + .1


def fuse(frames, poses, corners=None):
    """Average signed distance to the surface in a grid of voxels, then mesh the zero level.

    Pass the same `corners` to compare two rooms. A grid moved by a fraction of a
    millimetre gives a slightly different mesh even for the same points.
    """
    lo, hi = corners or box(frames, poses)
    shape = np.ceil((hi - lo) / VOXEL).astype(int)
    grid = (np.stack(np.meshgrid(*map(np.arange, shape), indexing="ij"), -1).reshape(-1, 3) * VOXEL + lo).astype(np.float32)
    band = 4 * VOXEL

    def one(job):
        f, T = job
        q = (grid - T[:3, 3].astype(np.float32)) @ T[:3, :3].astype(np.float32)
        fx, fy, cx, cy = f.k
        idx = np.flatnonzero(q[:, 2] > .15)
        q = q[idx]
        u = np.rint(q[:, 0] / q[:, 2] * fx + cx).astype(int)
        v = np.rint(q[:, 1] / q[:, 2] * fy + cy).astype(int)
        h, w = f.z.shape
        ok = (u >= 0) & (u < w) & (v >= 0) & (v < h)
        idx, u, v, z = idx[ok], u[ok], v[ok], q[ok, 2]
        d = f.z[v, u] - z
        ok = f.good[v, u] & (d > -band)
        return idx[ok], np.minimum(d[ok] / band, 1), 1 / f.z[v[ok], u[ok]]

    total, weight, count = np.zeros(len(grid)), np.zeros(len(grid)), np.zeros(len(grid), int)
    with ThreadPoolExecutor(4) as pool:
        for idx, d, w in pool.map(one, zip(frames, poses)):
            total[idx] += d * w
            weight[idx] += w
            count[idx] += 1
    return (*zero_level(total, weight, count, lo, shape, min(SEEN, len(frames))), shape)


def zero_level(total, weight, count, lo, shape, need):
    """Mesh the zero level of a grid of averaged distances."""
    sdf = np.where(weight > 0, total / np.maximum(weight, 1e-9), 1).reshape(shape)
    P, tri, _, _ = marching_cubes(sdf, 0)
    # Keep a triangle only if all eight corners of its cube were measured. Otherwise the
    # edge of what was seen turns into a false surface.
    seen = (count >= need).reshape(shape)
    whole = np.ones(shape - 1, bool)
    for c in np.ndindex(2, 2, 2):
        whole &= seen[tuple(slice(o, n - 1 + o) for o, n in zip(c, shape))]
    cube = np.minimum(P[tri].mean(1).astype(int), shape - 2)
    tri = tri[whole[tuple(cube.T)]]
    used, tri = np.unique(tri, return_inverse=True)
    return P[used] * VOXEL + lo, tri.reshape(-1, 3)


def level(P):
    """World is z up. The drawing code wants x right, y up, z away from the viewer."""
    return P[:, [0, 2, 1]]


def look_inside(P, tri, eye, at, tint):
    """Draw only surfaces facing the viewer, so the near walls don't hide the room."""
    P, tri = level(P), tri[:, ::-1]                 # swapping two axes flips the winding
    n = np.cross(P[tri[:, 1]] - P[tri[:, 0]], P[tri[:, 2]] - P[tri[:, 0]])
    return draw(P, tri[(n * (eye - P[tri].mean(1))).sum(1) > 0], eye=eye, at=at, tint=tint)


def main_piece(P, tri):
    """The largest connected piece. Drops scraps of the next room seen through the door."""
    n = len(P)
    ends = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]]])
    _, piece = connected_components(coo_matrix((np.ones(len(ends)), ends.T), (n, n)), directed=False)
    return tri[piece[tri[:, 0]] == np.bincount(piece[tri[:, 0]]).argmax()]


def slice_view(frames, poses, height, lo, hi, size=(1024, 600)):
    """Every reading within 1 cm of one height, from above. A doubled wall shows as two lines."""
    W, H = size
    img = np.full((H, W, 3), (16, 18, 24), np.uint8)
    k = min(W / (hi[0] - lo[0]), H / (hi[1] - lo[1]))
    hits = np.zeros((H, W))
    for f, T in zip(frames, poses):
        x = f.p[f.good] @ T[:3, :3].T + T[:3, 3]
        x = x[np.abs(x[:, 2] - height) < .01]
        u = ((x[:, 0] - (lo[0] + hi[0]) / 2) * k + W / 2).astype(int)
        v = (H / 2 - (x[:, 1] - (lo[1] + hi[1]) / 2) * k).astype(int)
        ok = (u >= 0) & (u < W) & (v >= 0) & (v < H)
        np.add.at(hits, (v[ok], u[ok]), 1)
    bright = np.clip(hits / 6, 0, 1)[..., None] ** .5
    return (img * (1 - bright) + np.array([255, 190, 110]) * bright).astype(np.uint8)


def main():
    scan = Scan()
    first, last = scan.traj[0, 0], scan.traj[-1, 0]
    usable = [t for t in scan.times if first < float(t) < last]
    times = [usable[round(k)] for k in np.linspace(0, len(usable) - 1, FRAMES)]
    frames = [Frame(scan, t) for t in times]
    # The scan has a few frames with no trusted depth at all, such as while it starts up.
    keep = [f.good.mean() > .3 for f in frames]
    times, frames = [t for t, k in zip(times, keep) if k], [f for f, k in zip(frames, keep) if k]
    nearest = [scan.camera_to_world(t)[0] for t in times]
    blended = [scan.camera_to_world_between(t) for t in times]

    # Every other frame does the fitting. The rest only get the correction of the frames
    # around them, so they check it without having been part of it.
    fit, test = range(0, len(frames), 2), range(1, len(frames), 2)
    fixed = align([frames[i] for i in fit], [blended[i] for i in fit],
                  [(a, b) for a in range(len(fit)) for b in range(a + 1, len(fit))])
    aligned = carry(frames, blended, fit, fixed)
    pairs = [(i, j) for i in test for j in test if i < j]
    late = [p for p in pairs if frames[p[1]].t - frames[p[0]].t > FAR_APART]
    soon = [p for p in pairs if frames[p[1]].t - frames[p[0]].t <= FAR_APART]

    print(f"{len(frames)} of {FRAMES} frames used, over {frames[-1].t - frames[0].t:.0f} s")
    print("distance between the same surface in two frames, on frames the fit never used")
    for name, poses in (("nearest recorded position", nearest), ("blended position", blended), ("drift corrected", aligned)):
        for what, sel in (("within 5 s", soon), ("more than 5 s", late)):
            n, mid, top = agreement(frames, poses, sel)
            print(f"  {name:26s} {what:14s} {n:3d} pairs  median {mid:5.1f} mm  90% {top:5.1f} mm")
    moved = [np.linalg.norm(a[:3, 3] - b[:3, 3]) * 1000 for a, b in zip(aligned, blended)]
    print(f"largest correction to a position: {max(moved):.0f} mm")

    rooms = {}
    for name, poses in (("one", [aligned[SINGLE]]), ("blended", blended), ("aligned", aligned)):
        P, tri, shape = fuse(frames[SINGLE:SINGLE + 1] if name == "one" else frames, poses)
        rooms[name] = P, tri
        print(f"{name}: {len(tri)} triangles, grid {'x'.join(map(str, shape))} at {VOXEL * 1000:.0f} mm")
    np.savez_compressed(OUT / "data" / scan.scan / "room.npz", times=times, blended=blended, aligned=aligned,
                        P=rooms["aligned"][0], tri=rooms["aligned"][1], P0=rooms["blended"][0], tri0=rooms["blended"][1])

    room = main_piece(*rooms["aligned"])
    print(f"the bathroom itself is {len(room)} of {len(rooms['aligned'][1])} triangles")
    look = dict(eye=np.array(EYE), at=np.array(AT), tint=(-1.6, 1.4))
    sheet = Image.new("RGB", (2060, 1212), (255, 255, 255))
    lo, hi = np.array([-.4, -1.35]), np.array([2.8, .6])
    for n, (img, text) in enumerate((
            (look_inside(*rooms["one"], **look), "1. One lidar frame"),
            (look_inside(rooms["aligned"][0], room, **look), f"2. {len(frames)} frames joined, drift corrected"),
            (slice_view(frames, blended, SLICE, lo, hi), "3. Slice from above, recorded positions"),
            (slice_view(frames, aligned, SLICE, lo, hi), "4. Same slice, drift corrected"))):
        sheet.paste(label(img, text), ((n % 2) * 1036, (n // 2) * 612))
    sheet.save(OUT / "lidar_room.png")


if __name__ == "__main__":
    main()
