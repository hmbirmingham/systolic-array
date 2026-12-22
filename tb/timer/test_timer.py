"""cocotb suite for the on-chip timer.

A timer that is wrong still prints a plausible number, so the clock count is also
taken here, by watching the array's own ports, and compared with what it reports.
"""

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer, with_timeout

from array_model import matmul_reference
from timer_protocol import (
    BACK_TO_BACK, EVERY_TILE, REPLY_LEN, decode_run, encode_load, encode_run, expected_clocks,
    expected_words, load_reply,
)
from uart_model import decode, frame

CLK_NS = 40
BIT_NS = 1000
STORED = 4
LO, HI = -(2**15), 2**15


async def start(dut, fclk_ps=23_300):
    """fclk has no fixed relation to clk, as on the board."""
    dut.rx.value = 1
    dut.rst_n.value = dut.frst_n.value = 0
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    cocotb.start_soon(Clock(dut.fclk, fclk_ps, unit="ps", period_high=fclk_ps // 2).start())
    await Timer(10 * CLK_NS, unit="ns")
    dut.rst_n.value = dut.frst_n.value = 1
    await Timer(10 * CLK_NS, unit="ns")


async def ask(dut, request, count):
    got = bytearray()

    async def listen():
        while len(got) < count:
            await FallingEdge(dut.tx)
            await Timer(BIT_NS // 2, unit="ns")
            levels = [int(dut.tx.value)]
            for _ in range(9):
                await Timer(BIT_NS, unit="ns")
                levels.append(int(dut.tx.value))
            got.append(decode(levels))

    reader = cocotb.start_soon(listen())
    for byte in request:
        for level in frame(byte):
            dut.rx.value = level
            await Timer(BIT_NS, unit="ns")
    await with_timeout(reader, 2, "ms")
    return bytes(got)


def random_tiles(seed):
    return np.random.default_rng(seed).integers(LO, HI, size=(2, STORED, 4, 4), dtype=np.int64)


async def load(dut, *args):
    request = encode_load(*args)
    assert await ask(dut, request, 1) == load_reply(request)


async def run(dut, mode, tiles):
    return decode_run(await ask(dut, encode_run(mode, tiles), REPLY_LEN))


async def watch(dut, seen):
    """Clocks from the first clear to the last result word, seen from outside."""
    clock = first = 0
    while True:
        await RisingEdge(dut.fclk)
        clock += 1
        if dut.u_array.clear.value == 1:
            seen["clears"].append(clock)
            first = first or clock
        if dut.u_array.result_valid.value == 1:
            seen["clocks"] = clock - first + 1


@cocotb.test()
async def test_counts_match_the_array(dut):
    """Both modes, at fast clocks above and below the link's clock."""
    await start(dut)
    await load(dut, *random_tiles(1))
    for mode, period in ((EVERY_TILE, 16), (BACK_TO_BACK, 10)):
        for tiles in (1, 2, 13):
            seen = {"clears": [], "clocks": 0}
            watcher = cocotb.start_soon(watch(dut, seen))
            got = await run(dut, mode, tiles)
            watcher.cancel()
            assert got.wrong == 0, got
            assert got.clocks == expected_clocks(mode, tiles), got
            assert got.words == expected_words(mode, tiles), got
            assert len(seen["clears"]) == tiles
            assert set(np.diff(seen["clears"])) <= {period}
            if mode == EVERY_TILE:
                assert seen["clocks"] == got.clocks, (seen, got)


@cocotb.test()
@cocotb.parametrize(fclk_ps=[7_000, 61_000])
async def test_reference_clock_gives_the_frequency(dut, fclk_ps):
    """The 25 MHz count over the same run must give fclk back."""
    await start(dut, fclk_ps)
    await load(dut, *random_tiles(2))
    await run(dut, EVERY_TILE, 3)       # the count must start again
    got = await run(dut, EVERY_TILE, 60)
    assert got.wrong == 0
    want = got.clocks * fclk_ps / 1000 / CLK_NS
    assert abs(got.ref_clocks - want) <= 2, (got, want)


@cocotb.test()
async def test_wrong_answers_are_counted(dut):
    """One wrong stored word is reported once per time it is checked, and the
    count starts again on the next run."""
    await start(dut)
    a, b = random_tiles(3)
    good = np.stack([matmul_reference(x, y, 32) for x, y in zip(a, b)])
    for tile, row, col, bit in ((0, 0, 0, 0), (3, 3, 3, 31)):
        bad = good.copy()
        bad[tile, row, col] ^= -(2**31) if bit == 31 else 1 << bit
        await load(dut, a, b, bad)
        assert (await run(dut, EVERY_TILE, 3 * STORED)).wrong == 3
        assert dut.wrong_led.value == 1
        assert (await run(dut, BACK_TO_BACK, 6 * STORED)).wrong == 2
    await load(dut, a, b, good)
    assert (await run(dut, EVERY_TILE, STORED)).wrong == 0


@cocotb.test()
async def test_array_faults_are_caught(dut):
    """Break one accumulator bit inside the array for one clock."""
    await start(dut)
    await load(dut, *random_tiles(4))

    async def upset():
        for _ in range(6):
            await FallingEdge(dut.clear)
        cell = dut.u_array.u_array._id("g_row[2]", extended=False)._id("g_col[1]", extended=False).u_pe
        await FallingEdge(dut.fclk)
        cell.acc.value = int(cell.acc.value) ^ 0x100

    cocotb.start_soon(upset())
    got = await run(dut, EVERY_TILE, 12)
    assert got.wrong == 1, got


@cocotb.test()
async def test_half_a_request_is_dropped(dut):
    await start(dut)
    a, b = random_tiles(5)
    await load(dut, a, b)
    for byte in encode_run(EVERY_TILE, 9)[:-1]:
        for level in frame(byte):
            dut.rx.value = level
            await Timer(BIT_NS, unit="ns")
    await Timer(2100 * CLK_NS, unit="ns")
    assert (await run(dut, EVERY_TILE, 5)).words == 80
