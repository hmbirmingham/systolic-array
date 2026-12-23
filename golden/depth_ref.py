"""Depth to points in fixed point: the reference for doing it on the FPGA.

A depth sensor gives one distance per cell, z. The point it saw is

    x = ray_x[column] * z      y = ray_y[row] * z      z

where ray_x and ray_y depend only on the lens. The array then moves the point into place.

Lengths are integers in units of 1/2^s mm, not a binary fraction of a metre. The sensor
already reports whole millimetres, so z needs a shift and no multiplier. That leaves two
multiplies a point.

Everything here is integer arithmetic that RTL can copy: one rounding after each ray
multiply and one after the array, both to nearest with halves going up.
"""

from dataclasses import dataclass

import numpy as np

INT16 = 2**15 - 1
MISSING = -(2**15)      # all three coordinates, when there is no point to give


@dataclass(frozen=True)
class DepthFormat:
    s: int = 1              # lengths are in 1/2^s mm
    f_ray: int = 16         # fraction bits of a ray slope
    ray_bits: int = 18      # an ECP5 multiplier takes 18
    f_matrix: int = 14      # as in ADR-0002

    @property
    def step_mm(self) -> float:
        return 1 / (1 << self.s)

    @property
    def reach_m(self) -> float:
        return (INT16 + 1) * self.step_mm / 1000


def round_shift(value, bits: int):
    """Divide by 2^bits, to nearest, halves up. An adder and a shift in RTL."""
    return (value + (1 << (bits - 1))) >> bits if bits else value


def quantize_rays(slopes, fmt: DepthFormat) -> np.ndarray:
    q = np.floor(np.asarray(slopes, float) * (1 << fmt.f_ray) + 0.5).astype(np.int64)
    if np.abs(q).max() >= 1 << (fmt.ray_bits - 1):
        raise ValueError(f"a ray slope does not fit {fmt}")
    return q


def quantize_pose(pose, fmt: DepthFormat):
    """Pose in metres to (3x4 integers, w). The fourth point component is w, a power of
    two in length units, so the shift column fits the matrix format (ADR-0002)."""
    shift = pose[:3, 3] * 1000 * (1 << fmt.s)
    w = 1 << max(0, int(np.ceil(np.log2(max(np.abs(shift).max(), 1) / 1.99))))
    m = np.column_stack([pose[:3, :3], shift / w]) * (1 << fmt.f_matrix)
    m = np.floor(m + 0.5).astype(np.int64)
    if np.abs(m).max() > INT16 or w > INT16:
        raise ValueError(f"pose does not fit {fmt}")
    return m, w


def camera_points(depth_mm, ray_x, ray_y, fmt: DepthFormat):
    """(H, W) depth to (3, H*W) camera points in length units, and which ones are usable.

    A depth of 0 is a missing reading. One past the reach does not fit 16 bits.
    """
    z = np.asarray(depth_mm, np.int64) << fmt.s
    x = round_shift(ray_x[None, :] * z, fmt.f_ray)
    y = round_shift(ray_y[:, None] * z, fmt.f_ray)
    p = np.stack([x, y, z]).reshape(3, -1)
    return p, (p[2] > 0) & (np.abs(p) <= INT16).all(0)


def move(points, matrix, w: int, fmt: DepthFormat):
    """What the array computes, rounded to 16 bits. Returns (points, sums, which fit)."""
    sums = matrix[:, :3] @ points + matrix[:, 3:] * w
    sums = ((sums + 2**31) & (2**32 - 1)) - 2**31       # 32-bit accumulators
    out = round_shift(sums, fmt.f_matrix)
    return out, sums, (np.abs(out) <= INT16).all(0)


def depth_to_world(depth_mm, ray_x, ray_y, matrix, w: int, fmt: DepthFormat) -> np.ndarray:
    """The whole calculation, as the FPGA returns it: (3, H*W), MISSING where unusable."""
    points, usable = camera_points(depth_mm, ray_x, ray_y, fmt)
    out, _, fits = move(points, matrix, w, fmt)
    return np.where(usable & fits, out, MISSING)


def error_bound_mm(pose, max_z_m: float, max_slope: float, fmt: DepthFormat) -> float:
    """Worst case for one coordinate, derived and not observed."""
    z, half = max_z_m * 1000, fmt.step_mm / 2
    lateral = z * 2.0 ** -(fmt.f_ray + 1) + half        # ray rounding, then x or y rounding
    d_m = 2.0 ** -(fmt.f_matrix + 1)
    _, w = quantize_pose(pose, fmt)
    r = np.abs(pose[:3, :3])
    size = z * np.array([max_slope, max_slope, 1])
    rows = (r[:, 0] + r[:, 1] + 2 * d_m) * lateral + d_m * size.sum() + d_m * w * fmt.step_mm + half
    return float(rows.max())
