"""The board version at its real size, 160x120, over a 1M baud serial line.

Two rows are in flight at once, as on the board, so this also checks that the queue in
front of depth_host is deep enough.
"""

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import Event, FallingEdge, Timer, with_timeout

from depth_protocol import ACK, decode_row, encode_camera, encode_pose, encode_row, reply_len
from depth_ref import DepthFormat, depth_to_world, quantize_pose, quantize_rays
from uart_model import decode, frame

COLS, ROWS, BIT_NS = 160, 120, 1000


@cocotb.test()
async def test_rows_over_the_link(dut):
    dut.ftdi_txd.value = 1
    cocotb.start_soon(Clock(dut.clk_25mhz, 40, unit="ns").start())
    dut.por.value = 0
    await Timer(2, unit="us")

    fmt, rng = DepthFormat(), np.random.default_rng(1)
    ray_x = quantize_rays((np.arange(COLS) - 79.3) / 131, fmt)
    ray_y = quantize_rays((np.arange(ROWS) - 60.1) / 131, fmt)
    turn = np.array([[.36, -.48, .8, 1.7], [.8, .6, 0, -2.2], [-.48, .64, .6, .9], [0, 0, 0, 1]])
    pose = quantize_pose(turn, fmt)
    rows = [0, 57, 119]
    depth = rng.integers(200, 5800, (3, COLS))
    depth[rng.random(depth.shape) < .1] = 0

    got, arrived = bytearray(), Event()

    async def listen():
        while True:
            await FallingEdge(dut.ftdi_rxd)
            await Timer(BIT_NS // 2, unit="ns")
            levels = [int(dut.ftdi_rxd.value)]
            for _ in range(9):
                await Timer(BIT_NS, unit="ns")
                levels.append(int(dut.ftdi_rxd.value))
            got.append(decode(levels))
            arrived.set()

    async def send(data):
        for byte in data:
            for level in frame(byte):
                dut.ftdi_txd.value = level
                await Timer(BIT_NS, unit="ns")

    async def wait_for(count):
        while len(got) < count:
            arrived.clear()
            await with_timeout(arrived.wait(), 1, "ms")

    cocotb.start_soon(listen())
    await send(encode_camera(ray_x, ray_y) + encode_pose(*pose))
    await wait_for(2)
    assert got == bytes([ACK, ACK])
    got.clear()

    size = reply_len(COLS)
    await send(encode_row(rows[0], depth[0]) + encode_row(rows[1], depth[1]))
    await wait_for(size)
    await send(encode_row(rows[2], depth[2]))
    await wait_for(3 * size)
    for i, row in enumerate(rows):
        number, points = decode_row(bytes(got[i * size:(i + 1) * size]), COLS)
        assert number == row
        want = depth_to_world(depth[i:i + 1], ray_x, ray_y[row:row + 1], *pose, fmt)
        assert np.array_equal(points, want), f"row {row}"
    assert dut.led.value == 0b01, "three rows done and no error"
