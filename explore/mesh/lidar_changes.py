"""How few points can the FPGA send and still give the same room?

    python3 explore/mesh/lidar_room.py        # once, for the corrected positions
    python3 explore/mesh/lidar_changes.py

Replays the scan at 10 frames a second. The room is split into cubes, and the sender keeps
a small count for each one. It sends every point in a cube until that cube has been sent
in `K` frames, then stays quiet about it. The room built from what was sent is compared with
the room built from everything. Points come from golden/depth_ref.py. No board needed.

Two messages are compared: 6 bytes for each point sent, or one bit per pixel saying which
were sent plus 2 bytes of depth for each. The second needs the receiver to redo the point maths.
"""
import os
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy.spatial import cKDTree

from lidar_depth_format import slopes
from lidar_mesh import cells
from lidar_room import Frame, box, fuse, small
from lidar_room_fpga import H, W, gap_between, small_frame
from lidar_scan import Scan, rotation
from room_mesh import OUT

from depth_ref import MISSING, DepthFormat, depth_to_world, quantize_pose, quantize_rays

RATE = 10               # frames a second
LINK = 100_000          # bytes a second at 1M baud
MESSAGES = (0, 6), (W * H // 8, 2)      # bytes a frame, bytes a point
CUBES = (.02, .05, .10, .20)
KEEP = (1, 3, 5, 10)
MESHED = ((.02, 3), (.05, 3), (.05, 5), (.05, 10), (.10, 10))
ROOM = 6 * 6 * 3        # m3, for the memory figure
FMT = DepthFormat()


def corrected(scan, times, saved):
    """Recorded positions, and the same with the drift correction found by lidar_room.py."""
    with np.load(saved) as room:
        at = room["times"].astype(float)
        fix = np.array([small(a @ np.linalg.inv(b)) for a, b in zip(room["aligned"], room["blended"])])
    recorded, out = [scan.camera_to_world_between(t) for t in times], []
    for t, p in zip(times, recorded):
        c, T = np.array([np.interp(float(t), at, fix[:, n]) for n in range(6)]), np.eye(4)
        T[:3, :3], T[:3, 3] = rotation(c[:3]), c[3:]
        out.append(T @ p)
    return recorded, out


def replay(scan, saved):
    """The scan at RATE frames a second, with recorded and corrected positions."""
    first, last = scan.traj[0, 0], scan.traj[-1, 0]
    every = np.array(scan.times)
    t = every.astype(float)
    pick = np.unique([np.abs(t - x).argmin() for x in np.arange(first + .05, last - .05, 1 / RATE)])
    times = [str(x) for x in every[pick]]
    frames = [Frame(scan, x) for x in times]
    keep = [f.good.mean() > .3 for f in frames]         # same rule as lidar_room.py
    times, frames = [x for x, k in zip(times, keep) if k], [f for f, k in zip(frames, keep) if k]
    recorded, poses = corrected(scan, times, saved)
    return times, frames, recorded, poses


def board_points(scan, times, poses):
    v, u = cells(W, H)
    out = []
    for t, T in zip(times, poses):
        sx, sy = slopes(scan.intrinsics(t), v, u)
        out.append(depth_to_world(scan.depth(t)[np.ix_(v, u)], quantize_rays(sx, FMT), quantize_rays(sy, FMT),
                                  *quantize_pose(T, FMT), FMT))
    return out


def choose(points, usable, cube, keep):
    """Which points get sent, one mask per frame."""
    side = round(cube * 1000 / FMT.step_mm)
    span = 2 ** 16 // side + 2
    count, out = np.zeros(span ** 3, np.uint8), []
    for p, ok in zip(points, usable):
        c = (p + 2 ** 15) // side
        at = (c[0] * span + c[1]) * span + c[2]
        send = ok & (count[at] < keep)
        count[np.unique(at[send])] += 1
        out.append(send)
    return out


def behind(sent, times, head, each):
    """Longest the link runs late if everything is queued, in seconds."""
    late, worst, before = 0., 0., None
    for t, n in zip(map(float, times), sent):
        if before is not None:
            late = max(0., late - (t - before))
        late, before = late + (head + n * each) / LINK, t
        worst = max(worst, late)
    return worst


def build(job):
    return fuse(*job)[:2]


def compare(room, full):
    """Two surfaces within 2 cm count as the same one.

    Share of the full room that is there, share that should not be, and distances in mm."""
    there = cKDTree(room[0]).query(full[0])[0]
    extra = cKDTree(full[0]).query(room[0])[0]
    near = extra < .02
    gap = gap_between(room, full)[near]
    return (there < .02).mean(), (~near).mean(), np.median(gap), np.percentile(gap, 99)


def main():
    scan = Scan()
    saved = OUT / "data" / scan.scan / "room.npz"
    if not saved.exists():
        sys.exit("run lidar_room.py first, it works out where each frame goes")
    times, frames, recorded, poses = replay(scan, saved)
    points, drifting = board_points(scan, times, poses), board_points(scan, times, recorded)
    v, u = cells(W, H)
    has = [(p != MISSING).all(0) for p in points]
    good = [f.good[np.ix_(v, u)].reshape(-1) & h for f, h in zip(frames, has)]
    print(f"{len(times)} frames over {float(times[-1]) - float(times[0]):.0f} s, "
          f"{np.median(np.diff(np.array(times, float))) * 1000:.0f} ms apart")
    print(f"clean points a frame (high confidence, away from edges): {np.mean([g.sum() for g in good]):.0f}")
    print(f"the link carries {LINK / RATE / 1000:.0f} KB a frame\n")

    def cost(m):
        n = np.array([x.sum() for x in m])
        return n.mean(), [((h + n.mean() * e) / 1000, behind(n, times, h, e)) for h, e in MESSAGES]

    masks = {}
    print("                                     points       bitmap + depth   same, all   same, recorded")
    print("cube  frames     memory  skipped    KB   late       KB   late      points       positions")
    for cube in CUBES:
        for k in KEEP:
            m = masks[cube, k] = choose(points, good, cube, k)
            n, ((a, la), (b, lb)) = cost(m)
            noisy, drift = (cost(choose(p, g, cube, k))[1][1][0] for p, g in ((points, has), (drifting, good)))
            kb = ROOM / cube ** 3 * int(k).bit_length() / 8 / 1000
            print(f"{cube * 100:3.0f} cm  {k:3d}  {kb:8.1f} KB  {1 - n / (W * H):6.1%}  {a:5.1f} {la:5.1f} s  "
                  f"{b:5.1f} {lb:5.1f} s   {noisy:5.1f} KB     {drift:5.1f} KB")

    world = [p * FMT.step_mm / 1000 for p in points]
    whole = [small_frame(f, w, T) for f, w, T in zip(frames, world, poses)]
    corners = box(whole, poses)

    def masked(m):
        out = [small_frame(f, w, T) for f, w, T in zip(frames, world, poses)]
        for f, s in zip(out, m):
            f.good = s.reshape(H, W)
        return out

    jobs = {"everything": (whole, poses, corners),
            "everything, 5 frames a second": (whole[::2], poses[::2], corners)}
    for cube, k in MESHED:
        jobs[f"{cube * 100:.0f} cm cubes, {k} frames"] = (masked(masks[cube, k]), poses, corners)
    with ProcessPoolExecutor(3) as pool:
        rooms = dict(zip(jobs, pool.map(build, jobs.values())))
    full = rooms.pop("everything")
    print(f"\nroom from everything: {len(full[1])} triangles")
    print("room from                       triangles  still there   extra   apart, median    99%")
    for name, room in rooms.items():
        there, extra, mid, top = compare(room, full)
        print(f"{name:30s} {len(room[1]):9d} {there:10.1%} {extra:9.1%} {mid:10.2f} mm {top:8.2f} mm")
    np.savez_compressed(OUT / "data" / scan.scan / "changes.npz",
                        **{f"{n}|{x}": a for n, r in {"everything": full, **rooms}.items() for x, a in zip("Pt", r)})


if __name__ == "__main__":
    main()
