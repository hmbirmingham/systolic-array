"""The bytes `rtl/change_host.sv` takes and returns. Slopes, pose and rows are the same
messages as in depth_protocol.py."""

import struct
from dataclasses import dataclass

import numpy as np

from depth_protocol import message

ERASE, GO = 0x45, 0x47
FRAME = 0x5A


@dataclass(frozen=True)
class Tally:
    clocks1: int        # turning readings into points and looking up their cubes
    clocks2: int        # looking through
    steps: int
    reads: int
    writes: int


def encode_erase() -> bytes:
    return message(ERASE, b"")


def encode_go(now: int) -> bytes:
    return message(GO, struct.pack("<H", now & 0xFFFF))


def packed_size(send) -> int:
    """Bytes for which readings and their depths, without the tally around them."""
    send = np.asarray(send).reshape(-1, 8)
    return len(send) // 8 + int(send.any(1).sum()) + 2 * int(send.sum())


def encode_frame(send, depth_mm, tally: Tally) -> bytes:
    """What the board should answer."""
    send, depth = np.asarray(send, bool).reshape(-1, 8, 8), np.asarray(depth_mm).reshape(-1, 8, 8)
    out = bytearray()
    for s, d in zip(send, depth):
        out += np.packbits(s.any(1), bitorder="little").tobytes()
        for one, z in zip(s, d):
            if one.any():
                out += np.packbits(one, bitorder="little").tobytes() + z[one].astype("<u2").tobytes()
    out += struct.pack("<5I", *(getattr(tally, n) for n in tally.__dataclass_fields__))
    return bytes([FRAME]) + bytes(out) + bytes([sum(out) & 0xFF])


def decode_frame(read, cells: int):
    """`read(n)` returns the next n bytes. Gives (send, depth or 0, tally)."""
    first = read(1)
    if first != bytes([FRAME]):
        raise ValueError(f"not a frame: starts {first.hex()}")
    total = 0

    def take(n):
        nonlocal total
        got = read(n)
        total += sum(got)
        return got

    send, depth = np.zeros(cells, bool), np.zeros(cells, np.int64)
    for base in range(0, cells, 64):
        groups = take(1)[0]
        for g in range(8):
            if groups >> g & 1:
                mask = take(1)[0]
                at = base + g * 8 + np.flatnonzero([mask >> b & 1 for b in range(8)])
                send[at] = True
                depth[at] = np.frombuffer(take(2 * len(at)), "<u2")
    tally = Tally(*struct.unpack("<5I", take(20)))
    if read(1)[0] != total & 0xFF:
        raise ValueError("the frame's checksum is wrong")
    return send, depth, tally
