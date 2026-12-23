"""cocotb suite for depth to points, byte stream in and out.

Every point is compared with golden/depth_ref.py, with no tolerance.
"""

import random

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, with_timeout

from depth_protocol import ACK, REFUSAL, decode_row, encode_camera, encode_pose, encode_row, reply_len
from depth_ref import (
    MISSING, DepthFormat, camera_points, depth_to_world, quantize_pose, quantize_rays,
)

COLS, ROWS, TIMEOUT = 8, 6, 500
FMT = DepthFormat()
ONE = 1 << FMT.f_matrix
STILL = np.array([[ONE, 0, 0, 0], [0, ONE, 0, 0], [0, 0, ONE, 0]])     # changes nothing


async def start(dut):
    dut.in_valid.value = dut.out_ready.value = dut.in_data.value = 0
    dut.rst_n.value = 0
    cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1


async def send(dut, data, rng=None):
    """Signals change on the falling edge and are read just before the rising one."""
    for byte in data:
        while rng and rng.random() < .3:
            await FallingEdge(dut.clk)
        dut.in_valid.value, dut.in_data.value = 1, byte
        while not dut.in_ready.value:
            await FallingEdge(dut.clk)
        await FallingEdge(dut.clk)
        dut.in_valid.value = 0


async def receive(dut, count, rng=None):
    got = bytearray()
    while len(got) < count:
        take = not rng or rng.random() < .6
        dut.out_ready.value = take
        await RisingEdge(dut.clk)
        if take and dut.out_valid.value:
            got.append(int(dut.out_data.value))
        await FallingEdge(dut.clk)
    dut.out_ready.value = 0
    return bytes(got)


async def ask(dut, request, count, rng=None):
    reader = cocotb.start_soon(receive(dut, count, rng))
    await send(dut, request, rng)
    return await with_timeout(reader, 2, "ms")


async def setup(dut, rays, pose, rng=None):
    assert await ask(dut, encode_camera(*rays), 1, rng) == bytes([ACK])
    assert await ask(dut, encode_pose(*pose), 1, rng) == bytes([ACK])


async def check_row(dut, row, depth, rays, pose, rng=None):
    number, got = decode_row(await ask(dut, encode_row(row, depth), reply_len(COLS), rng), COLS)
    want = depth_to_world(depth[None], rays[0], rays[1][row:row + 1], *pose, FMT)
    assert number == row
    assert np.array_equal(got, want), f"row {row}:\n{got}\nwanted\n{want}"
    return want


def random_pose(rng):
    q, r = np.linalg.qr(rng.normal(size=(3, 3)))
    T = np.eye(4)
    T[:3, :3], T[:3, 3] = q * np.sign(np.diag(r)), rng.uniform(-6, 6, 3)
    return quantize_pose(T, FMT)


def lens(rng, steepest=.7):
    return [quantize_rays(np.clip(rng.uniform(-steepest, steepest, n), -1.99, 1.99), FMT) for n in (COLS, ROWS)]


@cocotb.test()
async def test_frames_match_the_model(dut):
    """Real-looking poses, with missing readings, and both sides stalling at random."""
    await start(dut)
    rng, stalls = np.random.default_rng(1), random.Random(1)
    missing = 0
    for frame in range(12):
        rays, pose = lens(rng), random_pose(rng)
        stall = stalls if frame % 2 else None
        await setup(dut, rays, pose, stall)
        for row in rng.permutation(ROWS):
            depth = rng.integers(150, 6000, COLS)
            depth[rng.random(COLS) < .15] = 0
            want = await check_row(dut, int(row), depth, rays, pose, stall)
            assert ((want == MISSING).all(0) == (depth == 0)).all()
            missing += (depth == 0).sum()
    assert missing > 20


@cocotb.test()
async def test_any_bits(dut):
    """Every input over its full range. Nonsense as a camera, but it must still match."""
    await start(dut)
    rng = np.random.default_rng(2)
    good = bad = 0
    for _ in range(12):
        rays = [rng.integers(-2**17 + 1, 2**17, n) for n in (COLS, ROWS)]
        pose = rng.integers(-2**15 + 1, 2**15, (3, 4)), int(rng.integers(1, 2**15))
        await setup(dut, rays, pose)
        for row in range(ROWS):
            depth = rng.integers(0, 2 ** rng.integers(8, 17), COLS)
            want = await check_row(dut, row, depth, rays, pose)
            bad += (want[0] == MISSING).sum()
            good += (want[0] != MISSING).sum()
    assert good > 50 and bad > 50, (good, bad)


@cocotb.test()
async def test_rounding_and_limits(dut):
    """The exact values where rounding turns over and where a point stops fitting."""
    await start(dut)
    half = 1 << (FMT.f_ray - 2)         # a quarter, so an odd depth lands on a half
    rays = [np.array([half, -half, 2**17 - 1, -2**17 + 1, 0, 1, -1, 2**16]), np.array([0, half, -half, 2**16, -2**16, 1])]
    await setup(dut, rays, (STILL, 1))
    points, _ = camera_points([[1] * COLS], rays[0], rays[1][:1], FMT)
    assert points[0, 0] == 1 and points[0, 1] == 0, "a half must round up, on both sides of zero"
    for row in range(ROWS):
        for depth in (1, 3, 8191, 8192, 16383, 16384, 32768, 65535):
            want = await check_row(dut, row, np.full(COLS, depth), rays, (STILL, 1))
            assert depth < 16384 or (want == MISSING).all()
    # The same turning points after the array: a shift of whole and of half steps.
    zero = [np.zeros(COLS, int), np.zeros(ROWS, int)]
    for shift, w in ((1, ONE), (-1, ONE), (ONE // 2, 1), (-ONE // 2, 1), (-ONE // 2 - 1, 1), (ONE // 2 - 1, 1), (-2 * ONE + 1, ONE)):
        for axis in range(3):
            m = STILL.copy()
            m[axis, 3] = shift
            await setup(dut, zero, (m, w))
            await check_row(dut, 0, np.array([1, 2, 8191, 8192, 16382, 16383, 0, 5]), zero, (m, w))

    # One past the largest value, going into the array and coming out of it. The pose
    # halves x and y, or the array's own limit would hide a wrong one before it.
    edge = 65540
    rays = [np.array([edge, -edge, edge - 2, 2 - edge, 0, 0, 0, 0]), np.array([0, edge, -edge, edge - 2, 2 - edge, 0])]
    points, _ = camera_points([[16383] * COLS], rays[0], rays[1][1:2], FMT)
    assert list(points[0, :4]) == [32768, -32768, 32767, -32767] and points[1, 0] == 32768
    halved = STILL.copy()
    halved[0, 0] = halved[1, 1] = ONE // 2
    await setup(dut, rays, (halved, 1))
    for row in range(ROWS):
        await check_row(dut, row, np.full(COLS, 16383), rays, (halved, 1))
    for shift, fits in ((-32766, False), (32766, False), (-32765, True), (32765, True)):
        m = STILL.copy()
        m[0, 3] = shift
        await setup(dut, zero, (m, ONE + 1))
        want = await check_row(dut, 0, np.full(COLS, 100), zero, (m, ONE + 1))
        assert (want[0] == (np.sign(shift) * 32767 if fits else MISSING)).all()


@cocotb.test()
async def test_refusals(dut):
    """Nothing is calculated from a camera or pose that did not arrive whole."""
    await start(dut)
    rng = np.random.default_rng(3)
    rays, pose, depth = lens(rng), random_pose(rng), rng.integers(200, 5000, COLS)
    camera, position, row = encode_camera(*rays), encode_pose(*pose), encode_row(2, depth)
    refused, yes = bytes([REFUSAL]), bytes([ACK])

    def spoil(message):
        at = int(rng.integers(1, len(message)))
        return message[:at] + bytes([message[at] ^ 1 << int(rng.integers(8))]) + message[at + 1:]

    assert await ask(dut, row, 1) == refused, "no camera, no pose"
    assert await ask(dut, camera, 1) == yes
    assert await ask(dut, row, 1) == refused, "no pose"
    assert await ask(dut, position, 1) == yes
    await check_row(dut, 2, depth, rays, pose)
    for _ in range(5):
        assert await ask(dut, spoil(row), 1) == refused
        await check_row(dut, 2, depth, rays, pose)
    for message in (camera, position):
        assert await ask(dut, spoil(message), 1) == refused
        assert await ask(dut, row, 1) == refused, "the old one was partly overwritten"
        assert await ask(dut, message, 1) == yes
        await check_row(dut, 2, depth, rays, pose)
    for number in (ROWS, 255):
        assert await ask(dut, encode_row(number, depth), 1) == refused
    await check_row(dut, ROWS - 1, depth, rays, pose)


@cocotb.test()
async def test_lost_bytes(dut):
    """Half a message is dropped after the timeout, and stray bytes are ignored."""
    await start(dut)
    rng = np.random.default_rng(4)
    rays, pose, depth = lens(rng), random_pose(rng), rng.integers(200, 5000, COLS)
    await setup(dut, rays, pose)
    await send(dut, bytes([0x00, 0xFF, 0xA5, ACK]))
    await check_row(dut, 1, depth, rays, pose)
    row = encode_row(1, depth)
    for cut in (1, 2, 9, len(row) - 1):
        await send(dut, row[:cut])
        await ClockCycles(dut.clk, TIMEOUT - 20)
        assert not dut.in_valid.value and dut.state.value != 0, "gave up too early"
        await ClockCycles(dut.clk, 40)
        await FallingEdge(dut.clk)
        assert not dut.out_valid.value
        await check_row(dut, 1, depth, rays, pose)
    await send(dut, encode_pose(*pose)[:10])
    await ClockCycles(dut.clk, TIMEOUT + 20)
    await FallingEdge(dut.clk)
    assert await ask(dut, row, 1) == bytes([REFUSAL]), "half of a new pose must not be used"


@cocotb.test()
async def test_speed(dut):
    """Clocks from one point to the same point of the next group, with no link in the way."""
    await start(dut)
    rng = np.random.default_rng(5)
    rays, pose = lens(rng), random_pose(rng)
    await setup(dut, rays, pose)
    seen, clock = [], 0
    task = cocotb.start_soon(ask(dut, encode_row(0, rng.integers(200, 5000, COLS)), reply_len(COLS)))
    while not task.done():
        await RisingEdge(dut.clk)
        clock += 1
        if dut.u_points.out_valid.value and dut.u_points.out_ready.value:
            seen.append(clock)
    group = seen[4] - seen[0]
    dut._log.info(f"{group} clocks per four points, 24 of them sending bytes")
    assert group < 70
