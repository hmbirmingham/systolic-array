"""Same room, with an assumed depth-sensor noise model, with and without a 3x3 median."""
import sys
import numpy as np
from PIL import Image
from room_mesh import (OUT, FMT, POSE, dequantize, draw, label, render_depth,
                       to_points, transform_fixed, triangles)

W, H, SEEDS = 80, 60, 20
DROP, EDGE = .02, .5        # 2% of cells missing; half of edge cells blurred


def hood(z):
    p = np.pad(z, 1, mode="edge")
    return np.stack([p[i:i+H, j:j+W] for i in range(3) for j in range(3)])


def noisy(mm, pct, rng):
    z = mm.astype(float)
    n = hood(z)
    lo, hi = n.min(0), n.max(0)
    edge = (hi - lo > np.maximum(60, .10 * lo)) & (rng.random(z.shape) < EDGE)
    z = np.where(edge, lo + rng.random(z.shape) * (hi - lo), z)   # blurred edge
    z = z * (1 + rng.normal(0, pct / 100, z.shape))               # grows with range
    z[rng.random(z.shape) < DROP] = 0                             # no reading
    return np.rint(np.clip(z, 0, 65535)).astype(np.uint16)


def median(mm):
    n = hood(mm.astype(float)); n[n == 0] = np.nan
    return np.rint(np.nan_to_num(np.nanmedian(n, 0))).astype(np.uint16)


def average(frames):                       # mean of valid readings per cell
    f = np.array(frames, float); f[f == 0] = np.nan
    return np.rint(np.nan_to_num(np.nanmean(f, 0))).astype(np.uint16)


def mesh(mm):
    P = dequantize(transform_fixed(POSE, to_points(mm), FMT), FMT)[:3].T
    tri, ok = triangles(mm)
    return P, tri, ok


def normals(mm):
    P = to_points(mm)[:3].T.reshape(H, W, 3)
    n = np.cross(P[:-1, 1:] - P[:-1, :-1], P[1:, :-1] - P[:-1, :-1])
    return n / (np.linalg.norm(n, axis=-1, keepdims=True) + 1e-12)


clean, _ = render_depth(W, H)
_, ok0 = triangles(clean); n0 = normals(clean)
WAYS = {"raw": lambda m: m(), "median": lambda m: median(m()),
        "avg of 4": lambda m: average([m() for _ in range(4)]),
        "median+avg 4": lambda m: average([median(m()) for _ in range(4)])}
print(f"{SEEDS} random runs each; good squares {ok0.sum()}, true gaps {(~ok0).sum()}")
print(f"{'noise':>6} {'cleanup':>13} {'holes %':>8} {'false joins %':>14} {'depth err mm':>13} {'tilt err deg':>13}")
for pct in (0.0, .5, 1, 2, 3):
    for name, way in WAYS.items():
        r = []
        for seed in range(SEEDS):
            rng = np.random.default_rng(seed)
            mm = way(lambda: noisy(clean, pct, rng))
            _, ok = triangles(mm)
            both = ok & ok0
            ang = np.degrees(np.arccos(np.clip((normals(mm) * n0).sum(-1), -1, 1)))[both]
            e = np.abs(mm.astype(float) - clean)[:-1, :-1][both]
            r.append([100 * (ok0 & ~ok).sum() / ok0.sum(), 100 * (ok & ~ok0).sum() / (~ok0).sum(),
                      np.median(e), np.median(ang)])
        a = np.mean(r, 0)
        print(f"{pct:>5}% {name:>13} {a[0]:8.1f} {a[1]:14.1f} {a[2]:13.1f} {a[3]:13.1f}")

ims = []
for pct, name in ((1, "raw"), (1, "median"), (2, "raw"), (2, "median"), (2, "avg of 4"), (2, "median+avg 4")):
    rng = np.random.default_rng(0)
    P, tri, _ = mesh(WAYS[name](lambda: noisy(clean, pct, rng)))
    txt = {"raw": "no cleanup", "median": "3x3 median", "avg of 4": "average of 4 frames", "median+avg 4": "median, then average of 4"}[name]
    ims.append(label(draw(P, tri), f"{len(ims)+1}. {pct}% noise, {txt}"))
sheet = Image.new("RGB", (2060, 1824), (255, 255, 255))
for k, im in enumerate(ims):
    sheet.paste(im, ((k % 2) * 1036, (k // 2) * 612))
sheet.save(OUT / "room_noise.png")
