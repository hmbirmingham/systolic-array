"""cocotb suite for the UART, through the board top that echoes bytes.

The testbench plays the Mac: it drives the line from `golden/uart_model.py` and
decodes the reply with the same model. Bit times come from the baud rate, not
from the RTL's divider, so a wrong divider fails here.
"""

import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, SimTimeoutError, Timer, with_timeout
from cocotb.utils import get_sim_time

from uart_model import decode, frame

CLK_NS = 40
BAUD = int(os.environ.get("BAUD", 115_200))
BIT_PS = round(1e12 / BAUD)


async def start(dut):
    """Fresh power-up. There is no reset pin, so I rewind the power-on counter."""
    dut.ftdi_txd.value = 1
    cocotb.start_soon(Clock(dut.clk_25mhz, CLK_NS, unit="ns").start())
    dut.por.value = 0
    await Timer(40 * CLK_NS, unit="ns")
    assert dut.ftdi_rxd.value == 1, "line must idle high"


async def send(dut, data, bit_ps=BIT_PS):
    """Back to back, no gap after the stop bit."""
    for byte in data:
        for level in frame(byte):
            dut.ftdi_txd.value = level
            await Timer(bit_ps, unit="ps")


async def receive(dut, count):
    """Sample each bit in the middle, as a receiver with its own clock would."""
    got = []
    for _ in range(count):
        await with_timeout(FallingEdge(dut.ftdi_rxd), 400 * BIT_PS, "ps")
        await Timer(BIT_PS // 2, unit="ps")
        levels = [int(dut.ftdi_rxd.value)]
        for _ in range(9):
            await Timer(BIT_PS, unit="ps")
            levels.append(int(dut.ftdi_rxd.value))
        got.append(decode(levels))
    return got


async def echo(dut, data, bit_ps=BIT_PS):
    reader = cocotb.start_soon(receive(dut, len(data)))
    await send(dut, data, bit_ps)
    got = await reader
    assert got == list(data), f"sent {list(data)}, got {got}"
    assert dut.led.value[1] == 0, "error LED is on after a clean transfer"


async def assert_quiet(dut, bits):
    """Nothing is transmitted for this many bit times."""
    for _ in range(bits * 4):
        await Timer(BIT_PS // 4, unit="ps")
        assert dut.ftdi_rxd.value == 1, "transmitted something it should not have"


@cocotb.test()
async def test_every_byte(dut):
    """All 256 values, back to back."""
    await start(dut)
    await echo(dut, list(range(256)))


@cocotb.test()
async def test_sender_clock_off(dut):
    """The sender's clock is never exactly mine. 2% either way must work."""
    await start(dut)
    rng = random.Random(1)
    for scale in (0.98, 1.02):
        await echo(dut, [rng.randrange(256) for _ in range(64)], round(BIT_PS * scale))
        await Timer(20 * BIT_PS, unit="ps")


@cocotb.test()
async def test_transmit_timing(dut):
    """Every transmitted edge is within one clock of the ideal baud grid."""
    await start(dut)
    cocotb.start_soon(send(dut, [0x55]))
    await FallingEdge(dut.ftdi_rxd)
    t0 = get_sim_time("ps")
    for n in range(1, 10):  # 0x55 framed is alternating, so every bit has an edge
        await with_timeout(dut.ftdi_rxd.value_change, 2 * BIT_PS, "ps")
        drift = abs(get_sim_time("ps") - t0 - n * BIT_PS)
        assert drift <= CLK_NS * 1000, f"edge {n} is {drift} ps off"


@cocotb.test()
async def test_no_gap_between_queued_bytes(dut):
    """With bytes waiting, start bits are exactly ten bit times apart."""
    await start(dut)
    # 4% fast, so the FIFO holds a byte or two by the time I measure.
    cocotb.start_soon(send(dut, [0xFF] * 60, round(BIT_PS * 0.96)))
    starts = []
    for _ in range(60):  # 0xFF framed falls only at the start bit
        await with_timeout(FallingEdge(dut.ftdi_rxd), 40 * BIT_PS, "ps")
        starts.append(get_sim_time("ps"))
    gaps = {b - a for a, b in zip(starts[40:], starts[41:])}
    ten_bits = 10 * round(BIT_PS / (CLK_NS * 1000)) * CLK_NS * 1000
    assert gaps == {ten_bits}, f"gaps {gaps}, expected {ten_bits}"


@cocotb.test()
async def test_glitch_is_ignored(dut):
    """A low pulse shorter than half a bit is not a start bit."""
    await start(dut)
    dut.ftdi_txd.value = 0
    await Timer(BIT_PS // 4, unit="ps")
    dut.ftdi_txd.value = 1
    await assert_quiet(dut, 15)
    await echo(dut, [0xA5])


@cocotb.test()
async def test_framing_error(dut):
    """A low stop bit drops the byte and lights led[1]. The next byte is fine."""
    await start(dut)
    for level in frame(0x3C)[:9] + [0, 0, 0]:
        dut.ftdi_txd.value = level
        await Timer(BIT_PS, unit="ps")
    dut.ftdi_txd.value = 1
    await assert_quiet(dut, 15)
    assert dut.led.value[1] == 1
    reader = cocotb.start_soon(receive(dut, 1))
    await send(dut, [0x5A])
    assert await reader == [0x5A]


@cocotb.test()
async def test_overrun_drops_only_new_bytes(dut):
    """A sender 4% fast outruns the FIFO. led[1] says so, and what does come
    back is still in order: the byte that did not fit is lost, not one queued."""
    await start(dut)
    rng = random.Random(2)
    data = [rng.randrange(256) for _ in range(480)]
    got = []

    async def collect():
        try:
            while True:
                got.extend(await receive(dut, 1))
        except SimTimeoutError:  # line has gone quiet, so the FIFO is empty
            return

    reader = cocotb.start_soon(collect())
    await send(dut, data, round(BIT_PS * 0.96))
    await reader
    assert dut.led.value[1] == 1
    assert len(data) - 16 <= len(got) < len(data), f"got {len(got)} of {len(data)}"
    remaining = iter(data)
    assert all(byte in remaining for byte in got), "bytes came back out of order"
