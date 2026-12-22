"""Is the finished room the right shape and size? Checks it against the laser scanner.

    python3 explore/mesh/lidar_room.py          # builds the room
    python3 explore/mesh/lidar_room_check.py

The laser saw the two ends of the room and never a surface that ties them together, so
each end is its own reference and the overall length can't be checked. I join the laser
frames of an end using only the laser's own surfaces, then lay the lidar room on top as
one rigid piece. Any bend or wrong size in the lidar room is left over as distance.
"""
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy.spatial import cKDTree

from lidar_mesh import normals
from lidar_room import Frame, agreement, align, carry, fuse
from lidar_scan import Scan, rotation
from room_mesh import OUT

SHOWER = 5, 11.5        # s after the first laser frame. The rest is the basin end.
REACH = 0.15            # m. Further than this is a different surface.
BESIDE = 0.02           # m. Further sideways than this and the laser has no surface there.


class Laser:
    """The laser's depth, in the shape `Frame` expects."""

    def __init__(self, scan):
        self.intrinsics, self.depth = scan.intrinsics, scan.reference

    def confidence(self, t):
        return np.where(self.depth(t) > 0, 2, 0)


class Shifted:
    """The lidar with a fixed distance, in mm, added to every reading."""

    def __init__(self, scan, add):
        self.scan, self.add = scan, add
        self.intrinsics, self.confidence = scan.intrinsics, scan.confidence

    def depth(self, t):
        z = self.scan.depth(t).astype(float)
        return np.where(z > 0, z + self.add, 0)


def ends(scan):
    """Laser frames at each end of the room."""
    age = [float(t) - float(scan.ref_times[0]) for t in scan.ref_times]
    shower = [SHOWER[0] < a < SHOWER[1] for a in age]
    return {"basin": [t for t, s in zip(scan.ref_times, shower) if not s][::3],
            "shower": [t for t, s in zip(scan.ref_times, shower) if s]}


def laser_end(scan, times):
    """The laser's surface at one end, and how well its own frames agree (mm)."""
    frames = [Frame(Laser(scan), t) for t in times]
    pairs = [(a, b) for a in range(len(frames)) for b in range(a + 1, len(frames))]
    poses = [scan.camera_to_world_between(t) for t in times]
    for _ in range(2):              # the second pass lets go of the recorded motion
        poses = align(frames, poses, pairs)
    return surface(*fuse(frames, poses)[:2]), agreement(frames, poses, pairs)[1]


def short_by(scan, times):
    """How much too short the lidar reads, mm. Median over trusted readings."""
    out = []
    for t in times:
        d, r = scan.depth(t).astype(float), scan.reference(t).astype(float)
        out.append((r - d)[(d > 0) & (r > 0) & (scan.confidence(t) == 2)])
    return float(np.median(np.concatenate(out)))


def build(add):
    """lidar_room.py's room, with `add` mm on every reading."""
    scan = Scan()
    with np.load(OUT / "data" / scan.scan / "room.npz") as room:
        times = [str(t) for t in room["times"]]
    frames = [Frame(Shifted(scan, add), t) for t in times]
    poses = [scan.camera_to_world_between(t) for t in times]
    fit = range(0, len(frames), 2)
    fixed = align([frames[i] for i in fit], [poses[i] for i in fit],
                  [(a, b) for a in range(len(fit)) for b in range(a + 1, len(fit))])
    return surface(*fuse(frames, carry(frames, poses, fit, fixed))[:2])


def surface(P, tri):
    """Vertices in use and the direction each one faces."""
    n = np.zeros_like(P)
    face = normals(P, tri)
    for c in range(3):
        np.add.at(n, tri[:, c], face)
    used = np.unique(tri)
    n = n[used]
    return P[used], n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-15)


def gaps(P, n, ref, tree):
    """Signed distance from each point to the reference surface, and which ones have one.

    Positive is on the side the sensor was on.
    """
    Q, m = ref
    dist, k = tree.query(P, workers=4)
    d = ((P - Q[k]) * m[k]).sum(1)
    side = np.sqrt(np.maximum(dist ** 2 - d ** 2, 0))
    return d, (np.abs(d) < REACH) & (side < BESIDE) & ((n * m[k]).sum(1) > .8), k


def lay_on(P, n, ref, tree, resize=False, rounds=30):
    """Best rigid placement of (P, n) on the reference. Returns 4x4, and the size change."""
    T, size = np.eye(4), 1.0
    mid = P.mean(0)
    for _ in range(rounds):
        x, face = (P - mid) * size @ T[:3, :3].T + T[:3, 3] + mid, n @ T[:3, :3].T
        d, ok, k = gaps(x, face, ref, tree)
        x, m, d = x[ok] - mid, ref[1][k[ok]], d[ok]
        J = np.hstack([np.cross(x, m), m] + ([(x * m).sum(1)[:, None]] if resize else []))
        w = 1 / np.maximum(np.abs(d), .005)
        s = -np.linalg.solve((J * w[:, None]).T @ J, J.T @ (w * d))
        step = np.eye(4)
        step[:3, :3], step[:3, 3] = rotation(s[:3]), s[3:6]
        T = step @ T
        size *= 1 + (s[6] if resize else 0)
    T[:3, 3] += mid - T[:3, :3] @ mid * size
    return T, size


def report(name, P, n, ref, tree):
    T, _ = lay_on(P, n, ref, tree)
    d, ok, _ = gaps(P @ T[:3, :3].T + T[:3, 3], n @ T[:3, :3].T, ref, tree)
    mm = np.abs(d[ok]) * 1000
    _, grow = lay_on(P, n, ref, tree, resize=True)
    print(f"  {name:36s} median {np.median(mm):4.1f} mm  90% {np.percentile(mm, 90):5.1f} mm  "
          f"size {(1 / grow - 1) * 100:+5.1f}%")


def main():
    scan = Scan()
    saved = OUT / "data" / scan.scan / "room.npz"
    if not saved.exists():
        sys.exit("run lidar_room.py first")
    with np.load(saved) as room:
        recorded, fixed = surface(room["P0"], room["tri0"]), surface(room["P"], room["tri"])
    parts = ends(scan)
    short = {end: short_by(scan, times) for end, times in parts.items()}
    # Each end is judged with the offset learned at the other one.
    other = {"basin": short["shower"], "shower": short["basin"]}
    with ProcessPoolExecutor(2) as pool:
        rebuilt = dict(zip(other, pool.map(build, other.values())))

    for end, times in parts.items():
        ref, own = laser_end(scan, times)
        tree = cKDTree(ref[0])
        seen = gaps(*fixed, ref, tree)[1].mean()
        print(f"{end} end: {len(times)} laser frames, which agree to {own:.2f} mm. "
              f"The lidar reads {short[end]:.0f} mm short here. {seen:.0%} of the lidar room has a laser surface")
        report("recorded positions", *recorded, ref, tree)
        report("drift corrected", *fixed, ref, tree)
        report(f"and {other[end]:.0f} mm added to every reading", *rebuilt[end], ref, tree)
        mid = fixed[0].mean(0)
        report("planted error: drift corrected, +1%", (fixed[0] - mid) * 1.01 + mid, fixed[1], ref, tree)


if __name__ == "__main__":
    main()
