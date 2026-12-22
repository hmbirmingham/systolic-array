"""Noise test at 80x60 and 160x120, scored per object. Same noise model as room_noise.py."""
import numpy as np
from PIL import Image
from room_mesh import (OUT, FMT, POSE, dequantize, draw, label, render_depth,
                       to_points, transform_fixed, triangles)
SEEDS, DROP, EDGE = 20, .02, .5


def hood(z):
    h, w = z.shape
    p = np.pad(z, 1, mode="edge")
    return np.stack([p[i:i+h, j:j+w] for i in range(3) for j in range(3)])


def noisy(mm, pct, rng):
    z = mm.astype(float); n = hood(z); lo, hi = n.min(0), n.max(0)
    edge = (hi - lo > np.maximum(60, .10 * lo)) & (rng.random(z.shape) < EDGE)
    z = np.where(edge, lo + rng.random(z.shape) * (hi - lo), z)
    z = z * (1 + rng.normal(0, pct / 100, z.shape))
    z[rng.random(z.shape) < DROP] = 0
    return np.rint(np.clip(z, 0, 65535)).astype(np.uint16)


def median(mm):
    n = hood(mm.astype(float)); n[n == 0] = np.nan
    return np.rint(np.nan_to_num(np.nanmedian(n, 0))).astype(np.uint16)


def normals(mm):
    h, w = mm.shape
    P = to_points(mm)[:3].T.reshape(h, w, 3)
    n = np.cross(P[:-1, 1:] - P[:-1, :-1], P[1:, :-1] - P[:-1, :-1])
    return n / (np.linalg.norm(n, axis=-1, keepdims=True) + 1e-12)


OBJ = {"table top": [1], "table legs": [2, 3, 4, 5], "chair seat+back": [6, 7],
       "chair legs": [8, 9, 10, 11], "ball": [99]}
print("percent of each object's squares that are kept AND within 10 cm of the true depth")
print(f"{'grid':>8} {'noise':>5} {'cleanup':>9} {'holes%':>6} {'joins%':>6} {'err mm':>6} {'tilt':>5}  " + "  ".join(OBJ))
pics = {}
for w, h in ((80, 60), (160, 120)):
    clean, sid = render_depth(w, h)
    _, ok0 = triangles(clean); n0 = normals(clean)
    q = np.stack([sid[:-1, :-1], sid[:-1, 1:], sid[1:, :-1], sid[1:, 1:]])
    masks = {k: np.isin(q, v).all(0) & ok0 for k, v in OBJ.items()}
    print(f"{w}x{h} squares per object:", {k: int(m.sum()) for k, m in masks.items()})
    for pct in (1, 2, 4):
        for name, f in (("none", lambda m: m), ("median", median), ("median x2", lambda m: median(median(m)))):
            r = []
            for seed in range(SEEDS):
                mm = f(noisy(clean, pct, np.random.default_rng(seed)))
                _, ok = triangles(mm); both = ok & ok0
                d = np.abs(mm.astype(float) - clean)
                worst = np.stack([d[:-1, :-1], d[:-1, 1:], d[1:, :-1], d[1:, 1:]]).max(0)
                ang = np.degrees(np.arccos(np.clip((normals(mm) * n0).sum(-1), -1, 1)))
                r.append([100*(ok0 & ~ok).sum()/ok0.sum(), 100*(ok & ~ok0).sum()/(~ok0).sum(),
                          np.median(d[:-1, :-1][both]), np.median(ang[both])] +
                         [100*(ok & (worst < 100))[m].mean() if m.any() else np.nan for m in masks.values()])
                if seed == 0 and (pct, name) in ((2, "none"), (2, "median"), (4, "median x2")):
                    P = dequantize(transform_fixed(POSE, to_points(mm), FMT), FMT)[:3].T
                    pics[w, pct, name] = draw(P, triangles(mm)[0])
            a = np.mean(r, 0)
            print(f"{w:>4}x{h:<3} {pct:>4}% {name:>9} {a[0]:6.1f} {a[1]:6.1f} {a[2]:6.1f} {a[3]:5.1f}  " +
                  "  ".join(f"{v:{len(k)}.0f}" for k, v in zip(OBJ, a[4:])))
sheet = Image.new("RGB", (2060, 1824), (255, 255, 255))
txt = {"none": "no cleanup", "median": "3x3 median", "median x2": "3x3 median twice"}
for k, (p, n) in enumerate(((2, "none"), (2, "median"), (4, "median x2"))):
    for c, (w, h) in enumerate(((80, 60), (160, 120))):
        sheet.paste(label(pics[w, p, n], f"{w}x{h}, {p}% noise, {txt[n]}"), (c * 1036, k * 612))
sheet.save(OUT / "room_sizes.png")
