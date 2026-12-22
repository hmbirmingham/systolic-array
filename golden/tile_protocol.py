"""The bytes `rtl/tile_host.sv` takes and returns. Used by the testbench and by
the script that talks to the board, so both check the same definition."""

import numpy as np

REQUEST, REPLY, REFUSAL = 0xA5, 0x5A, 0xEE
REPLY_LEN = 66


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def encode_request(a, b) -> bytes:
    """A and B are 4x4 and must fit in int16."""
    data = b""
    for m in (np.asarray(a), np.asarray(b)):
        if m.shape != (4, 4) or m.min() < -(2**15) or m.max() >= 2**15:
            raise ValueError("operands must be 4x4 int16")
        data += m.astype("<i2").tobytes()
    return bytes([REQUEST]) + data + bytes([checksum(data)])


def decode_reply(reply: bytes) -> np.ndarray:
    """The 4x4 int32 result. Raises if the reply is not a good one."""
    if len(reply) != REPLY_LEN or reply[0] != REPLY:
        raise ValueError(f"not a reply: {len(reply)} bytes, starts {reply[:1].hex()}")
    if checksum(reply[1:-1]) != reply[-1]:
        raise ValueError("reply checksum is wrong")
    return np.frombuffer(reply[1:-1], dtype="<i4").reshape(4, 4)
