"""The bytes that `rtl/array_timer.sv` exchanges with the Mac."""

import struct
from dataclasses import dataclass

import numpy as np

from array_model import matmul_reference

EVERY_TILE, BACK_TO_BACK = 0, 1     # modes: a tile every 16 clocks, or every 10
PERIOD = {EVERY_TILE: 16, BACK_TO_BACK: 10}
REPLY_LEN = 18


@dataclass(frozen=True)
class Run:
    clocks: int         # the array's clock
    ref_clocks: int     # the 25 MHz clock, over the same run
    words: int          # result words checked
    wrong: int


def encode_load(a, b, products=None) -> bytes:
    """`a` and `b` are (tiles, 4, 4). Pass `products` only to plant a wrong answer."""
    if products is None:
        products = np.stack([matmul_reference(x, y, 32) for x, y in zip(a, b)])
    # Column k of A next to row k of B, k = 0..3.
    operands = np.concatenate([a.transpose(0, 2, 1), b], axis=2).astype("<i2").tobytes()
    return b"\x4c" + operands + products.astype("<i4").tobytes()


def load_reply(request: bytes) -> bytes:
    return bytes([sum(request[1:]) & 0xFF])


def encode_run(mode: int, tiles: int) -> bytes:
    return b"\x52" + struct.pack("<BI", mode, tiles)


def decode_run(reply: bytes) -> Run:
    if len(reply) != REPLY_LEN or reply[0] != 0x5A or sum(reply[1:17]) & 0xFF != reply[17]:
        raise ValueError(f"not a reply: {len(reply)} bytes, {reply.hex()}")
    return Run(*struct.unpack("<4I", reply[1:17]))


def expected_clocks(mode: int, tiles: int) -> int:
    """From the first clear to the last word. The last tile needs 10 clocks to
    finish, one to snapshot and 16 to read out."""
    return PERIOD[mode] * (tiles - 1) + 27


def expected_words(mode: int, tiles: int) -> int:
    """Back to back, only every third tile is read out."""
    return 16 * (tiles if mode == EVERY_TILE else (tiles + 2) // 3)
