"""Depth frame -> fixed-point 3D points -> triangle mesh, from a made-up room.

Uses the repo's own fixed-point reference (read only) so the points are what the
4x4 array should produce. Writes a picture next to itself; `--save` also writes the
depth, accumulator words and triangles as .npz.
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "golden"))
from transform_ref import (  # noqa: E402
    Format, accumulator_headroom, dequantize, error_bound_m,
    transform_exact, transform_fixed,
)

OUT = Path(__file__).parent
FMT = Format(14, 8)
HFOV, VFOV = np.radians(70), np.radians(55)
CAM_H, PITCH = 1.4, np.radians(15)      # sensor height (m), tilted down
GAP = 0.10                              # skip a square if depth jumps > 10%
GAP_MIN = 0.06                          # ... but always allow 6 cm

# camera: x right, y down, z forward.  world: x right, y up, z forward.
c, s = np.cos(PITCH), np.sin(PITCH)
POSE = np.eye(4)
POSE[:3, :3] = [[1, 0, 0], [0, -c, -s], [0, -s, c]]
POSE[:3, 3] = [0, CAM_H, 0]

ROOM = ((-2.5, 0, -1), (2.5, 2.6, 5))
BOXES = [                                                   # (lo, hi)
    ((-1.9, .68, 2.2), (-.6, .75, 3.0)),                     # table top
    ((-1.9, 0, 2.2), (-1.82, .68, 2.28)), ((-.68, 0, 2.2), (-.6, .68, 2.28)),
    ((-1.9, 0, 2.92), (-1.82, .68, 3.0)), ((-.68, 0, 2.92), (-.6, .68, 3.0)),
    ((.5, .40, 2.3), (1.0, .46, 2.8)), ((.5, .46, 2.74), (1.0, .95, 2.8)),  # chair
    ((.5, 0, 2.3), (.56, .40, 2.36)), ((.94, 0, 2.3), (1.0, .40, 2.36)),
    ((.5, 0, 2.74), (.56, .40, 2.8)), ((.94, 0, 2.74), (1.0, .40, 2.8)),
    ((1.5, 0, 3.8), (2.4, 1.9, 4.5)),                        # cabinet
]
BALL = (np.array([-.1, .25, 3.4]), .25)


def slab(o, d, lo, hi):
    with np.errstate(divide="ignore", invalid="ignore"):
        a, b = (np.array(lo) - o) / d, (np.array(hi) - o) / d
    return np.fmin(a, b).max(-1), np.fmax(a, b).min(-1)


def intrinsics(w, h):
    return w / 2 / np.tan(HFOV / 2), h / 2 / np.tan(VFOV / 2), (w - 1) / 2, (h - 1) / 2


def render_depth(w, h):
    """Ray cast. Returns depth in whole millimetres and a surface id per cell."""
    fx, fy, cx, cy = intrinsics(w, h)
    v, u = np.mgrid[:h, :w]
    ray = np.stack([(u - cx) / fx, (v - cy) / fy, np.ones((h, w))], -1)
    d, o = ray @ POSE[:3, :3].T, POSE[:3, 3]
    _, z = slab(o, d, *ROOM)
    sid = np.zeros((h, w), int)
    for k, (lo, hi) in enumerate(BOXES, 1):
        near, far = slab(o, d, lo, hi)
        hit = (near <= far) & (near > 0) & (near < z)
        z, sid = np.where(hit, near, z), np.where(hit, k, sid)
    oc = o - BALL[0]
    A, B, C = (d * d).sum(-1), (d @ oc), oc @ oc - BALL[1] ** 2
    disc = B * B - A * C
    t = (-B - np.sqrt(np.maximum(disc, 0))) / A
    hit = (disc > 0) & (t > 0) & (t < z)
    z, sid = np.where(hit, t, z), np.where(hit, 99, sid)
    return np.rint(z * 1000).astype(np.uint16), sid


def to_points(depth_mm):
    h, w = depth_mm.shape
    fx, fy, cx, cy = intrinsics(w, h)
    v, u = np.mgrid[:h, :w]
    z = depth_mm / 1000.0
    return np.stack([(u - cx) / fx * z, (v - cy) / fy * z, z, np.ones_like(z)]).reshape(4, -1)


def triangles(depth_mm, gap_rule=True):
    """Two triangles per 2x2 square. Returns (tri, kept-mask per square)."""
    h, w = depth_mm.shape
    z = depth_mm / 1000.0
    q = np.stack([z[:-1, :-1], z[:-1, 1:], z[1:, :-1], z[1:, 1:]])
    ok = (np.ptp(q, 0) <= np.maximum(GAP_MIN, GAP * q.min(0))) if gap_rule else np.ones(q.shape[1:], bool)
    i = np.arange(h * w).reshape(h, w)
    a, b, cc, dd = i[:-1, :-1][ok], i[:-1, 1:][ok], i[1:, :-1][ok], i[1:, 1:][ok]
    return np.concatenate([np.stack([a, cc, b], 1), np.stack([b, cc, dd], 1)]), ok


def draw(P, tri, size=(1024, 600), eye=(1.5, 2.15, -0.5), at=(-.1, .6, 3.2), wire=False,
         tint=(1.5, 5.0)):
    """Plain z-buffered flat shading, at the display's own resolution."""
    W, H = size
    eye, at = np.array(eye), np.array(at)
    f = at - eye; f /= np.linalg.norm(f)
    r = np.cross([0, 1, 0], f); r /= np.linalg.norm(r)
    up = np.cross(f, r)
    cam = (P - eye) @ np.stack([r, up, f], 1)
    k = W / 2 / np.tan(np.radians(37))
    zc = cam[:, 2]
    sx = W / 2 + k * cam[:, 0] / np.maximum(zc, 1e-3)
    sy = H / 2 - k * cam[:, 1] / np.maximum(zc, 1e-3)
    img = np.full((H, W, 3), (16, 18, 24), np.uint8)
    buf = np.zeros((H, W))                                   # holds 1/z
    light = np.array([.35, .8, -.5]); light /= np.linalg.norm(light)
    n = np.cross(P[tri[:, 1]] - P[tri[:, 0]], P[tri[:, 2]] - P[tri[:, 0]])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    shade = .30 + .70 * np.abs(n @ light)
    near, far = np.array([255, 176, 92]), np.array([70, 130, 210])
    for t, sh in zip(tri, shade):
        if zc[t].min() < .05:
            continue
        x, y, iz = sx[t], sy[t], 1 / zc[t]
        x0, x1 = max(int(x.min()), 0), min(int(x.max()) + 1, W - 1)
        y0, y1 = max(int(y.min()), 0), min(int(y.max()) + 1, H - 1)
        area = (x[1]-x[0])*(y[2]-y[0]) - (x[2]-x[0])*(y[1]-y[0])
        if x0 > x1 or y0 > y1 or abs(area) < 1e-9:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
        l1 = ((gx-x[0])*(y[2]-y[0]) - (x[2]-x[0])*(gy-y[0])) / area
        l2 = ((x[1]-x[0])*(gy-y[0]) - (gx-x[0])*(y[1]-y[0])) / area
        l0 = 1 - l1 - l2
        inv = l0*iz[0] + l1*iz[1] + l2*iz[2]
        win = buf[y0:y1+1, x0:x1+1]
        m = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6) & (inv > win)
        mix = np.clip((P[t, 2].mean() - tint[0]) / (tint[1] - tint[0]), 0, 1)
        col = (near * (1 - mix) + far * mix) * sh
        win[m] = inv[m]
        img[y0:y1+1, x0:x1+1][m] = col.astype(np.uint8)
        if wire:
            e = m & (np.minimum(np.minimum(l0, l1), l2) * abs(area) < 9)
            img[y0:y1+1, x0:x1+1][e] = (col * .55).astype(np.uint8)
    return img


def label(img, text):
    im = Image.fromarray(img)
    ImageDraw.Draw(im).text((16, 12), text, fill=(255, 255, 255), font_size=24)
    return im


def main():
    panels = {}
    for w, h in ((80, 60), (160, 120)):
        depth, sid = render_depth(w, h)
        cam = to_points(depth)
        acc = transform_fixed(POSE, cam, FMT)                   # what the array outputs
        P = dequantize(acc, FMT)[:3].T
        exact = transform_exact(POSE, cam)[:3].T
        err = np.abs(P - exact).max() * 1000
        bound = error_bound_m(POSE, np.abs(cam[:3]).max(), FMT) * 1000
        assert err <= bound, (err, bound)

        tri, ok = triangles(depth)
        tri_all, _ = triangles(depth, gap_rule=False)
        q = np.stack([sid[:-1, :-1], sid[:-1, 1:], sid[1:, :-1], sid[1:, 1:]])
        same = (q == q[0]).all(0)
        assert tri.max() < w * h and len(tri) == 2 * ok.sum()
        print(f"{w}x{h}: {w*h} points, {len(tri)} of {len(tri_all)} triangles kept")
        print(f"   array error: max {err:.2f} mm (bound {bound:.2f} mm), "
              f"accumulator {accumulator_headroom(acc)} of 31 bits")
        print(f"   squares on one surface wrongly dropped: {(same & ~ok).sum()} of {same.sum()}")
        print(f"   squares spanning two surfaces still joined: {(~same & ok).sum()} of {(~same).sum()}")
        print(f"   size: depth {w*h*2} bytes, points {w*h*6} bytes; "
              f"array cycles/frame at 4 per point: {w*h*4}")
        if "--save" in sys.argv:
            np.savez(OUT / f"room_{w}x{h}.npz", depth_mm=depth, acc=acc.astype(np.int64), triangles=tri, pose=POSE)

        if w == 80:
            g = 255 - (255 * np.clip((depth / 1000 - 1) / 4.5, 0, 1)).astype(np.uint8)
            panels["depth"] = label(np.array(Image.fromarray(g).resize((1024, 600), 0).convert("RGB")),
                                    "1. Depth frame, 80x60 (brighter = closer)")
            panels["nogap"] = label(draw(P, tri_all), "2. Mesh 80x60, every neighbor joined")
            panels["mesh80"] = label(draw(P, tri, wire=True), "3. Mesh 80x60, big depth jumps skipped")
        else:
            panels["mesh160"] = label(draw(P, tri), "4. Mesh 160x120, big depth jumps skipped")

    sheet = Image.new("RGB", (2048 + 12, 1200 + 12), (255, 255, 255))
    for k, im in enumerate(panels.values()):
        sheet.paste(im, ((k % 2) * 1036, (k // 2) * 612))
    sheet.save(OUT / "room_mesh.png")


if __name__ == '__main__':
    main()
