"""cocotb suite for the array on the board: serial bytes in, serial bytes out.

Every result is compared bit for bit with `matmul_reference`, and the bytes come
from `golden/tile_protocol.py`, which the real board's script uses too.
"""

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from array_model import matmul_reference
from tile_protocol import REFUSAL, REPLY_LEN, REQUEST, decode_reply, encode_request
from transform_ref import (
    Format, dequantize, error_bound_m, quantize_points, quantize_transform, transform_exact,
)
from uart_model import decode, frame

CLK_NS = 40
BIT_NS = 1000  # 1M baud, set here and not read from the RTL
BYTE_NS = 10 * BIT_NS
TIMEOUT_NS = 2000 * CLK_NS
LO, HI = -(2**15), 2**15 - 1


class Link:
    """The Mac's end of the cable. Always listening."""

    def __init__(self, dut):
        self.dut = dut
        self.got = bytearray()

    async def listen(self):
        while True:
            await FallingEdge(self.dut.ftdi_rxd)
            await Timer(BIT_NS // 2, unit="ns")
            levels = [int(self.dut.ftdi_rxd.value)]
            for _ in range(9):
                await Timer(BIT_NS, unit="ns")
                levels.append(int(self.dut.ftdi_rxd.value))
            self.got.append(decode(levels))

    async def send(self, data, bit_ns=BIT_NS):
        for byte in data:
            for level in frame(byte):
                self.dut.ftdi_txd.value = level
                await Timer(bit_ns, unit="ns")

    async def take(self, count):
        """The next `count` bytes, or fail."""
        for _ in range(count + 40):
            if len(self.got) >= count:
                break
            await Timer(BYTE_NS, unit="ns")
        assert len(self.got) >= count, f"wanted {count} bytes, got {len(self.got)}"
        out = bytes(self.got[:count])
        del self.got[:count]
        return out

    async def expect_silence(self):
        await Timer(20 * BYTE_NS, unit="ns")
        assert not self.got, f"unexpected bytes: {self.got.hex()}"


async def start(dut):
    """Fresh power-up. There is no reset pin, so I rewind the power-on counter."""
    dut.ftdi_txd.value = 1
    cocotb.start_soon(Clock(dut.clk_25mhz, CLK_NS, unit="ns").start())
    dut.por.value = 0
    await Timer(40 * CLK_NS, unit="ns")
    link = Link(dut)
    cocotb.start_soon(link.listen())
    return link


def random_tile(rng):
    return tuple(rng.integers(LO, HI + 1, size=(4, 4), dtype=np.int64) for _ in range(2))


async def check_tile(link, a, b):
    await link.send(encode_request(a, b))
    got = decode_reply(await link.take(REPLY_LEN))
    want = matmul_reference(a, b, 32)
    assert np.array_equal(got, want), f"\ngot\n{got}\nwant\n{want}"


@cocotb.test()
async def test_random_tiles(dut):
    """Full-range operands, so sums that wrap 32 bits are included."""
    link = await start(dut)
    rng = np.random.default_rng(1)
    for _ in range(12):
        await check_tile(link, *random_tile(rng))
    for value in (LO, HI, 0):
        full = np.full((4, 4), value, dtype=np.int64)
        await check_tile(link, full, full)
    await link.expect_silence()
    assert dut.led.value[1] == 0


@cocotb.test()
async def test_requests_sent_early_wait_their_turn(dut):
    """Eight requests with no pause, from a sender 3% fast so that they pile up.

    The case that matters is a new request waiting while the array is being read
    out. At equal speeds that never happens, so I count it rather than assume it.
    """
    link = await start(dut)
    overlaps = 0

    async def count_overlaps():
        nonlocal overlaps
        while True:
            await RisingEdge(dut.u_host.result_valid)
            overlaps += int(dut.req_valid.value)

    cocotb.start_soon(count_overlaps())
    rng = np.random.default_rng(2)
    jobs = [random_tile(rng) for _ in range(8)]
    await link.send(b"".join(encode_request(a, b) for a, b in jobs), round(BIT_NS * 0.97))
    for n, (a, b) in enumerate(jobs):
        got = decode_reply(await link.take(REPLY_LEN))
        assert np.array_equal(got, matmul_reference(a, b, 32)), f"tile {n} is wrong"
    await link.expect_silence()
    assert overlaps >= 4, f"only {overlaps} readouts had a request waiting"
    assert dut.led.value[1] == 0


@cocotb.test()
async def test_corrupt_request_is_refused(dut):
    """One flipped bit gets a refusal and no result. The next tile is fine."""
    link = await start(dut)
    rng = np.random.default_rng(3)
    for position in (1, 40, 65):
        bad = bytearray(encode_request(*random_tile(rng)))
        bad[position] ^= 0x10
        await link.send(bad)
        assert await link.take(1) == bytes([REFUSAL])
        await link.expect_silence()
        assert dut.led.value[1] == 1
        await check_tile(link, *random_tile(rng))


@cocotb.test()
async def test_lost_byte_does_not_shift_the_next_request(dut):
    """A request one byte short is abandoned after the timeout."""
    link = await start(dut)
    rng = np.random.default_rng(4)
    await link.send(encode_request(*random_tile(rng))[:-1])
    assert dut.led.value[1] == 0
    await Timer(TIMEOUT_NS + 2 * BYTE_NS, unit="ns")
    assert dut.led.value[1] == 1
    await check_tile(link, *random_tile(rng))


@cocotb.test()
async def test_slow_sender_is_not_timed_out(dut):
    """The timeout is per byte, not for the whole request."""
    link = await start(dut)
    a, b = random_tile(np.random.default_rng(5))
    for byte in encode_request(a, b):
        await link.send([byte])
        await Timer(TIMEOUT_NS // 2, unit="ns")
    assert np.array_equal(decode_reply(await link.take(REPLY_LEN)), matmul_reference(a, b, 32))


@cocotb.test()
async def test_noise_before_a_request(dut):
    """Anything that is not a start byte is skipped without a reply."""
    link = await start(dut)
    await link.send(bytes(v for v in range(256) if v != REQUEST))
    await link.expect_silence()
    await check_tile(link, *random_tile(np.random.default_rng(6)))


@cocotb.test()
async def test_point_transform(dut):
    """The real workload: rotate and shift four points, within the derived bound."""
    link = await start(dut)
    fmt, extent = Format(f_matrix=14, f_point=8), 8.0
    c, s = np.cos(0.6), np.sin(0.6)
    pose = np.array([[c, -s, 0, 1.5], [s, c, 0, -3.0], [0, 0, 1, 0.75], [0, 0, 0, 1]])
    points = np.ones((4, 4))
    points[:3] = np.random.default_rng(7).uniform(-extent, extent, size=(3, 4))
    matrix_i, w = quantize_transform(pose, fmt)
    points_i = quantize_points(points, fmt, w)

    await link.send(encode_request(matrix_i, points_i))
    got = decode_reply(await link.take(REPLY_LEN))
    assert np.array_equal(got, matmul_reference(matrix_i, points_i, 32))
    error = np.abs(dequantize(got, fmt) - transform_exact(pose, points))[:3].max()
    assert error <= error_bound_m(pose, extent, fmt), f"{error} m"
