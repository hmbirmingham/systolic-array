"""Does the room recover when something moves, or when messages get lost?

    python3 explore/mesh/lidar_room.py        # once, for the corrected positions
    python3 explore/mesh/lidar_moves.py

Puts a 25 cm box into the real scan at 10 frames a second and moves it partway through.
The sender keeps one small count per 2 cm cube, as in lidar_changes.py: it sends a cube
until that cube has been sent in KEEP frames.

`look through` adds one rule. When a reading ends well behind a cube the sender believes is
full, the reading is sent. After LOOKS frames of that with no surface in the cube, the sender
marks it empty. The receiver holds readings that disagree with what it has, and switches to
them after CLEAR in a row, for places that empty and places that fill. Needs Numba as well.
"""
import sys
from concurrent.futures import ProcessPoolExecutor
from types import SimpleNamespace

import numba
import numpy as np
from scipy.spatial import cKDTree

from lidar_changes import FMT, LINK, RATE, behind, replay
from lidar_depth_format import slopes
from lidar_mesh import cells
from lidar_room import SEEN, VOXEL, box, zero_level
from lidar_room_fpga import H, W
from lidar_scan import Scan
from room_mesh import OUT

from depth_ref import MISSING, depth_to_world, quantize_pose, quantize_rays

CUBE, KEEP = .02, 3
FMT_STEP = FMT.step_mm
BEHIND = .10            # m a reading must end behind a cube to count against it
LOOKS = 5               # frames looking through a cube before the sender marks it empty
CLEAR = 2               # readings that disagree before the receiver believes them
SIZE = .25              # m, the box
FLOOR = -1.22           # m, in the scan's own axes
SPOTS = (1.38, .09), (1.58, -.81)       # free floor the camera sees early and late
MOVE_AT = .4            # share of the scan
WOBBLE = .005, .002     # m of made-up error on the box, per frame and per reading


def corners_of(spot):
    lo = np.array([spot[0] - SIZE / 2, spot[1] - SIZE / 2, FLOOR])
    return lo, lo + SIZE


def add_box(depth, good, rays, T, spot, rng):
    """Depth and trusted readings with a box standing at `spot`."""
    lo, hi = corners_of(spot)
    d = rays @ T[:3, :3].T
    with np.errstate(divide="ignore", invalid="ignore"):
        a, b = (lo - T[:3, 3]) / d, (hi - T[:3, 3]) / d
    near, far = np.minimum(a, b).max(1), np.maximum(a, b).min(1)
    z = near + rng.normal(0, WOBBLE[0]) + rng.normal(0, WOBBLE[1], len(near))
    hit = ((near < far) & (near > .2) & ((depth == 0) | (z * 1000 < depth))).reshape(H, W)
    # Readings next to the outline are not trusted, on either side of it.
    p = np.pad(hit, 1, mode="edge")
    around = np.stack([p[1:-1, 1:-1], p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]])
    inside, outside = around.all(0).reshape(-1), ~around.any(0).reshape(-1)
    hit = hit.reshape(-1)
    return np.where(hit, np.rint(z * 1000), depth).astype(depth.dtype), inside | (good & outside)


@numba.njit(cache=False)
def decide(count, away, side, span, low, start, points, good, arrived, look, counted_if_arrived, tag, now):
    """One frame at the sender. Changes `count` and returns which readings get sent.

    `tag` holds the last frame each cube was touched in: 2*now for a surface, 2*now-1 for
    a reading passing through, so a cube changes at most once a frame and surfaces win.
    """
    n = points.shape[1]
    send = np.zeros(n, numba.boolean)
    full = np.zeros(n, numba.int64)
    for i in range(n):
        if good[i]:
            c0, c1, c2 = (points[0, i] - low[0]) // side, (points[1, i] - low[1]) // side, (points[2, i] - low[2]) // side
            at = full[i] = (c0 * span[1] + c1) * span[2] + c2
            send[i] = count[at] < KEEP
            tag[at] = 2 * now                       # there is a surface here in this frame
    down = []
    if look:
        for i in range(n):
            if not good[i]:
                continue
            d0, d1, d2 = points[0, i] - start[0], points[1, i] - start[1], points[2, i] - start[2]
            far = np.sqrt(d0 * d0 + d1 * d1 + d2 * d2)
            step = 0.
            while step < far - BEHIND * 1000 / FMT_STEP:
                f = step / far
                c0 = int(np.floor((start[0] + d0 * f - low[0]) / side))
                c1 = int(np.floor((start[1] + d1 * f - low[1]) / side))
                c2 = int(np.floor((start[2] + d2 * f - low[2]) / side))
                step += side
                if c0 < 0 or c1 < 0 or c2 < 0 or c0 >= span[0] or c1 >= span[1] or c2 >= span[2]:
                    continue
                at = (c0 * span[1] + c1) * span[2] + c2
                if count[at] and tag[at] != 2 * now:
                    send[i] = True
                    if tag[at] != 2 * now - 1 and (arrived[i] or not counted_if_arrived):
                        tag[at] = 2 * now - 1
                        down.append(at)
    up = set()
    for i in range(n):
        if send[i] and count[full[i]] < KEEP and (arrived[i] or not counted_if_arrived):
            up.add(full[i])
    for at in up:
        count[at] += 1
    for i in range(n):
        if good[i]:
            away[full[i]] = 0
    for at in down:
        away[at] += 1
        if away[at] >= LOOKS:
            count[at], away[at] = 0, 0
    return send


@numba.njit(cache=False)
def receive(total, weight, count, against, held, lo, shape, R, t, k, z, got):
    """One frame at the receiver: the averaging in lidar_room.fuse, plus changing its mind."""
    band, i = 4 * VOXEL, 0
    for a in range(shape[0]):
        x = a * VOXEL + lo[0] - t[0]
        for b in range(shape[1]):
            y = b * VOXEL + lo[1] - t[1]
            for c in range(shape[2]):
                h, i = c * VOXEL + lo[2] - t[2], i + 1
                q2 = x * R[0, 2] + y * R[1, 2] + h * R[2, 2]
                if q2 <= .15:
                    continue
                u = int(np.rint((x * R[0, 0] + y * R[1, 0] + h * R[2, 0]) / q2 * k[0] + k[2]))
                v = int(np.rint((x * R[0, 1] + y * R[1, 1] + h * R[2, 1]) / q2 * k[1] + k[3]))
                if u < 0 or v < 0 or u >= W or v >= H or not got[v, u]:
                    continue
                d, at = z[v, u] - q2, i - 1
                if d <= -band:
                    continue
                empty = total[at] > .99 * weight[at]
                gone = d > BEHIND and not empty
                came = d < band / 2 and empty
                if count[at] and (gone or came):
                    # Hold readings that disagree, and switch to them once there are enough.
                    against[at] += 1
                    held[at, 0] += min(d / band, 1) / z[v, u]
                    held[at, 1] += 1 / z[v, u]
                    if against[at] >= CLEAR:
                        total[at], weight[at], count[at] = held[at, 0], held[at, 1], against[at]
                        against[at], held[at] = 0, 0
                    continue
                against[at], held[at] = 0, 0
                total[at] += min(d / band, 1) / z[v, u]
                weight[at] += 1 / z[v, u]
                count[at] += 1


def run(job):
    """Play the whole scan through one sender and one receiver."""
    s, rule, lost, track = job
    side = round(CUBE * 1000 / FMT_STEP)
    low, high = (s.low + 2 ** 15) // side * side - 2 ** 15, s.high      # same cubes as lidar_changes.py
    span = (high - low) // side + 1
    count, away = np.zeros(int(span.prod()), np.uint8), np.zeros(int(span.prod()), np.uint8)
    tag = np.zeros(int(span.prod()), np.int32)
    shape = np.ceil((s.corners[1] - s.corners[0]) / VOXEL).astype(int)
    n = int(shape.prod())
    total, weight, seen, against = np.zeros(n), np.zeros(n), np.zeros(n, np.int64), np.zeros(n, np.uint8)
    held = np.zeros((n, 2))
    sent, halfway = [], None
    for f in range(len(s.poses)):
        T, good = s.poses[f], s.good[f]
        arrived = np.ones(W * H, bool) if lost is None else np.repeat(~lost[f], W)
        if rule == "everything":
            send = good
        else:
            send = decide(count, away, side, span, low, T[:3, 3] * 1000 / FMT_STEP, s.points[f], good, arrived,
                          rule == "look through", track, tag, f + 1)
        sent.append([int(send.sum()), int(send.reshape(-1, 8).any(1).sum())])
        p = (s.points[f].T * FMT_STEP / 1000 - T[:3, 3]) @ T[:3, :3]
        receive(total, weight, seen, against, held, s.corners[0], shape, T[:3, :3].copy(), T[:3, 3].copy(), s.k[f],
                p[:, 2].copy().reshape(H, W), (send & arrived).reshape(H, W))
        if f == s.moved - 1:
            halfway = zero_level(total, weight, seen, s.corners[0], shape, SEEN)
    return zero_level(total, weight, seen, s.corners[0], shape, SEEN), halfway, sent


def on_box(room, spot):
    """Area in m2 of the mesh lying on the box's sides and top, away from the floor."""
    lo, hi = corners_of(spot)
    P, tri = room
    m = P[tri].mean(1)
    out = np.maximum(np.maximum(lo - m, m - hi), 0)
    near = (np.linalg.norm(out, axis=1) < .03) & (np.minimum(m - lo, hi - m).min(1) < .10) & (m[:, 2] > FLOOR + .06)
    a = np.cross(P[tri[:, 1]] - P[tri[:, 0]], P[tri[:, 2]] - P[tri[:, 0]])
    return np.linalg.norm(a[near], axis=1).sum() / 2


def box_share(got, was, full, old, new):
    """How much of the old box is still in the room, and how much of the new one is there."""
    return on_box(got[0], old) / on_box(was, old), on_box(got[0], new) / on_box(full, new)


def scenes():
    scan = Scan()
    saved = OUT / "data" / scan.scan / "room.npz"
    if not saved.exists():
        sys.exit("run lidar_room.py first, it works out where each frame goes")
    times, frames, _, poses = replay(scan, saved)
    v, u = cells(W, H)
    moved = int(MOVE_AT * len(times))
    raw = [scan.depth(t)[np.ix_(v, u)].reshape(-1) for t in times]
    trust = [f.good[np.ix_(v, u)].reshape(-1) for f in frames]
    corners = box(frames[::5], poses[::5])

    def scene(first, then):
        rng = np.random.default_rng(1)
        s = SimpleNamespace(poses=poses, points=[], good=[], asked=[], k=[], corners=corners, moved=moved, times=times)
        for f, t in enumerate(times):
            k = scan.intrinsics(t)
            sx, sy = slopes(k, v, u)
            rays = np.stack([np.tile(sx, H), np.repeat(sy, W), np.ones(W * H)], 1)
            depth, good, spot = raw[f], trust[f], first if f < moved else then
            if spot is not None:
                depth, good = add_box(depth, good, rays, poses[f], spot, rng)
            lens = quantize_rays(sx, FMT), quantize_rays(sy, FMT), *quantize_pose(poses[f], FMT)
            p = depth_to_world(depth.reshape(H, W), *lens, FMT)
            s.points.append(p.astype(np.int64))
            s.good.append(good & (p != MISSING).all(0))
            s.asked.append((np.where(s.good[-1], depth, 0).reshape(H, W), *lens))      # what the FPGA would get
            fx, fy, cx, cy = k
            s.k.append(np.array([fx * W / 256, fy * H / 192, (cx + .5) * W / 256 - .5, (cy + .5) * H / 192 - .5]))
        every = np.concatenate([p[:, g] for p, g in zip(s.points, s.good)], 1)
        s.low, s.high = every.min(1), every.max(1)
        return s

    a, b = SPOTS
    return {"still": scene(None, None), "a to b": scene(a, b), "b to a": scene(b, a),
            "only b": scene(None, b), "only a": scene(None, a)}


def losses(frames):
    """Which of the 120 row messages of each frame get lost."""
    rng = np.random.default_rng(2)
    out = {f"{share:.0%} of rows": rng.random((frames, H)) < share for share in (.01, .05, .2)}
    out["1 s cut, three times"] = np.zeros((frames, H), bool)
    for at in (.2, .5, .8):
        out["1 s cut, three times"][int(at * frames):int(at * frames) + RATE] = True
    return out


def main():
    s = scenes()
    jobs = {(name, "truth"): (s[name], "everything", None, False) for name in ("only a", "only b")}
    for name in ("still", "a to b", "b to a"):
        for rule in ("everything", "counts only", "look through"):
            jobs[name, rule] = (s[name], rule, None, False)
    for what, lost in losses(len(s["still"].poses)).items():
        for track in (False, True):
            for name in ("still", "a to b", "b to a"):
                jobs["lost", what, track, name] = (s[name], "look through", lost, track)
    with ProcessPoolExecutor(6) as pool:
        got = dict(zip(jobs, pool.map(run, jobs.values())))

    def close(room, full):
        there = cKDTree(room[0]).query(full[0])[0] < .02
        extra = cKDTree(full[0]).query(room[0])[0] < .02
        return there.mean(), 1 - extra.mean()

    def traffic(sent):
        """Plain bitmap, and a packed one that leaves out groups of 8 pixels with nothing sent."""
        n, groups = np.array(sent).T
        out = []
        for size in (W * H / 8 + 2 * n, W * H / 64 + groups + 2 * n):
            out += [size.mean() / 1000, behind(size, s["still"].times, 0, 1)]
        return tuple(out)

    def box_left(key, name):
        old, new, truth = moves[name]
        return box_share(got[key], got[name, "everything"][1], got[truth, "truth"][0], old, new)

    moves = {"a to b": (*SPOTS, "only b"), "b to a": (*SPOTS[::-1], "only a")}
    print(f"{len(s['still'].poses)} frames, box moved after frame {s['still'].moved}, link carries {LINK / RATE / 1000:.0f} KB a frame\n")
    print("scene   rule           KB a frame   late   packed   late   room there  extra  old box left  new box there")
    for name in ("still", *moves):
        full = got[moves[name][2], "truth"][0] if name in moves else got["still", "everything"][0]
        for rule in ("everything", "counts only", "look through"):
            room, _, sent = got[name, rule]
            line = "%-7s %-14s %7.1f %8.1f s %6.1f %6.1f s %9.1f%% %6.1f%%" % (
                name, rule, *traffic(sent), *(100 * x for x in close(room, full)))
            if name in moves:
                line += " %10.1f%% %12.1f%%" % tuple(100 * x for x in box_left((name, rule), name))
            print(line)
    print("\nlook through, with lost messages                    still scene           a to b        b to a")
    print("                                                  packed KB  room there   old   new     old   new")
    base = got["still", "everything"][0]
    for what in losses(1):
        for track in (False, True):
            room, _, sent = got["lost", what, track, "still"]
            boxes = [100 * x for name in moves for x in box_left(("lost", what, track, name), name)]
            print("%-22s %-26s %6.1f %9.1f%% %7.1f%% %4.0f%% %6.1f%% %4.0f%%" % (
                what, "sender told what was lost" if track else "sender never told",
                traffic(sent)[2], 100 * close(room, base)[0], *boxes))
    np.savez_compressed(OUT / "data" / "45261179" / "moves.npz",
                        **{f"{'|'.join(map(str, k))}|{x}": a for k, r in got.items() for x, a in zip("Pt", r[0])})


if __name__ == "__main__":
    main()
