"""The change-only rule as the FPGA runs it, against the one I simulated first.

    python3 explore/mesh/lidar_room.py        # once, for the corrected positions
    python3 explore/mesh/lidar_changes_fpga.py

Same scan, same moved box and same receiver as lidar_moves.py. Only the sender differs: it is
golden/change_ref.py, in whole numbers, with one 16-bit word a cube. The board has 2^24 words,
which is less than this room at 2 cm, so far apart cubes share one. `roomy` has enough for
every cube, to show what the sharing costs. No board needed.
"""
import sys
from concurrent.futures import ProcessPoolExecutor

import numba
import numpy as np
from scipy.spatial import cKDTree

from lidar_changes import FMT, behind
from lidar_moves import SEEN, SPOTS, VOXEL, box_share, receive, run, scenes, zero_level
from lidar_room_fpga import H, W

from change_ref import blank, changes, directions

ROOMY = (10, 9, 9)
SIZES = {"5.1 x 5.1 x 5.1 m": (8, 8, 8), "10.2 x 5.1 x 2.6 m": (9, 8, 7), "roomy": ROOMY}
decide = numba.njit(changes)


def play(job):
    """The whole scan through the whole-number sender and one receiver."""
    s, bits = job
    words, near = blank(bits)
    shape = np.ceil((s.corners[1] - s.corners[0]) / VOXEL).astype(int)
    n = int(shape.prod())
    total, weight, seen, against = np.zeros(n), np.zeros(n), np.zeros(n, np.int64), np.zeros(n, np.uint8)
    held, sent, work, halfway = np.zeros((n, 2)), [], [], None
    for f, (depth, ray_x, ray_y, matrix, w) in enumerate(s.asked):
        T, tally = s.poses[f], np.zeros(3, np.int64)
        send = decide(words, near, s.points[f], s.good[f], depth.reshape(-1).astype(np.int64) << FMT.s,
                      *directions(matrix, w, ray_x, ray_y), f, bits, tally)
        sent.append([int(send.sum()), int(send.reshape(-1, 8).any(1).sum())])
        work.append(tally)
        p = (s.points[f].T * FMT.step_mm / 1000 - T[:3, 3]) @ T[:3, :3]
        receive(total, weight, seen, against, held, s.corners[0], shape, T[:3, :3].copy(), T[:3, 3].copy(), s.k[f],
                p[:, 2].copy().reshape(H, W), send.reshape(H, W))
        if f == s.moved - 1:
            halfway = zero_level(total, weight, seen, s.corners[0], shape, SEEN)
    return zero_level(total, weight, seen, s.corners[0], shape, SEEN), halfway, sent, np.array(work)


def main():
    s = scenes()
    moves = {"a to b": (*SPOTS, "only b"), "b to a": (*SPOTS[::-1], "only a")}
    with ProcessPoolExecutor(6) as pool:
        new = {(n, z): pool.submit(play, (s[n], b)) for n in ("still", *moves) for z, b in SIZES.items()}
        old = {(n, r): pool.submit(run, (s[n], r, None, False)) for n in ("still", *moves)
               for r in ("everything", "look through")}
        only = {n: pool.submit(run, (s[n], "everything", None, False)) for n in ("only a", "only b")}
        new, old, only = ({k: f.result() for k, f in d.items()} for d in (new, old, only))
    low, high = s["still"].low, s["still"].high
    print(f"{len(s['still'].poses)} frames. Room: {' x '.join(f'{x:.1f}' for x in (high - low) * FMT.step_mm / 1000)} m\n")
    print("scene   sender                     packed KB   late   room there  extra  old box left  new box there")
    for name in ("still", *moves):
        full = only[moves[name][2]][0] if name in moves else old[name, "everything"][0]
        rows = [("first simulation", old[name, "look through"])] + [(z, new[name, z]) for z in SIZES]
        for label, got in rows:
            sent = np.array(got[2])
            size = W * H / 64 + sent[:, 1] + 2 * sent[:, 0]
            there = (cKDTree(got[0][0]).query(full[0])[0] < .02).mean()
            extra = (cKDTree(full[0]).query(got[0][0])[0] >= .02).mean()
            line = f"{name:7s} {label:24s} {size.mean() / 1000:9.2f} {behind(size, s['still'].times, 0, 1):6.1f} s {there:9.1%} {extra:7.1%}"
            if name in moves:
                a, b, truth = moves[name]
                line += " %11.1f%% %12.1f%%" % tuple(100 * x for x in box_share(got, old[name, "everything"][1], full, a, b))
            print(line)
    work = np.concatenate([new[n, "10.2 x 5.1 x 2.6 m"][3] for n in ("still", *moves)])
    print("\nlooking through, a frame     steps    memory reads   writes")
    for what, row in (("mean", work.mean(0)), ("most", work.max(0))):
        print(f"{what:24s} {row[0]:9.0f} {row[1]:14.0f} {row[2]:8.0f}")


if __name__ == "__main__":
    main()
