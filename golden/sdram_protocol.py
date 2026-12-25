"""The bytes that `rtl/sdram_check.sv` exchanges with the Mac."""

import struct
from dataclasses import dataclass

WRITE, CHECK = 0, 1
REPLY_LEN = 22


@dataclass(frozen=True)
class Run:
    clocks: int
    words: int
    wrong: int
    first: int      # address of the first wrong word
    bits: int       # a one for every data line that was ever wrong


def encode(op: int, late: int, start: int, step: int, count: int, seed: int) -> bytes:
    """Addresses count 16-bit words. `step` can be negative."""
    return b"\x4d" + struct.pack("<BBIIII", op, late, start, step & 0xFFFFFFFF, count, seed)


def decode_run(reply: bytes) -> Run:
    if len(reply) != REPLY_LEN or reply[0] != 0x5A or sum(reply[1:21]) & 0xFF != reply[21]:
        raise ValueError(f"not a reply: {len(reply)} bytes, {reply.hex()}")
    return Run(*struct.unpack("<5I", reply[1:21]))


def pattern(addr: int, seed: int) -> int:
    return (((addr ^ seed) * 0x9E3779B1) & 0xFFFFFFFF) >> 16
