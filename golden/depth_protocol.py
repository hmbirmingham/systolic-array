"""The bytes `rtl/depth_host.sv` takes and returns. Used by the testbench and by the
script that talks to the board, so both check the same definition."""

import numpy as np

CAMERA, POSE, ROW = 0x43, 0x50, 0x44
ACK, REPLY, REFUSAL = 0x06, 0x5A, 0xEE


def message(kind: int, data: bytes) -> bytes:
    return bytes([kind]) + data + bytes([sum(data) & 0xFF])


def encode_camera(ray_x, ray_y) -> bytes:
    """One slope per column, then one per row, from `quantize_rays`."""
    q = np.concatenate([ray_x, ray_y]).astype("<i4")
    if np.abs(q).max() >= 2**17:
        raise ValueError("a ray slope must fit 18 bits")
    return message(CAMERA, q.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())


def encode_pose(matrix, w: int) -> bytes:
    """The 3x4 matrix and w, from `quantize_pose`."""
    m = np.asarray(matrix)
    if m.shape != (3, 4) or np.abs(m).max() >= 2**15 or not 0 < w < 2**15:
        raise ValueError("the pose must be 3x4 int16 with a positive int16 w")
    return message(POSE, m.astype("<i2").tobytes() + int(w).to_bytes(2, "little"))


def encode_row(row: int, depth_mm) -> bytes:
    return message(ROW, bytes([row]) + np.asarray(depth_mm).astype("<u2").tobytes())


def reply_len(cols: int) -> int:
    return 3 + 6 * cols


def decode_row(reply: bytes, cols: int):
    """(row number, (3, cols) int16 points). Raises if the reply is not a good one."""
    if len(reply) != reply_len(cols) or reply[0] != REPLY:
        raise ValueError(f"not a reply: {len(reply)} bytes, starts {reply[:1].hex()}")
    if sum(reply[1:-1]) & 0xFF != reply[-1]:
        raise ValueError("reply checksum is wrong")
    return reply[1], np.frombuffer(reply[2:-1], "<i2").reshape(cols, 3).T.astype(np.int64)
