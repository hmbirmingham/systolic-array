"""cocotb suite for the SDRAM controller and its tester.

The chip is golden/sdram_model.py, which raises if I break one of its timing rules.
Read data is only on the pins for the window I expect on the board, and is noise
the rest of the time.
"""

import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer, with_timeout

from sdram_bus import ACCESS, HOLD, TO_CHIP, chip_task
from sdram_model import RD, REF, Sdram
from sdram_protocol import CHECK, REPLY_LEN, WRITE, decode_run, encode, pattern
from uart_model import decode, frame

CLK_MHZ = int(os.environ["CLK_MHZ"])
CLK_NS = 1000 / CLK_MHZ
BIT_NS = 1000
SCATTER = 0x9E3779B1        # odd, so it reaches every address once
LATE = 1 if CLK_MHZ <= 66 else 2


async def start(dut, broken=None, **kind):
    chip = Sdram(now=cocotb.utils.get_sim_time("ns"), **kind)
    dut.rx.value, dut.dq_i.value, dut.rst_n.value = 1, 0, 0
    cocotb.start_soon(Clock(dut.clk, round(CLK_NS * 1000), unit="ps").start())
    await Timer(100, unit="ns")
    dut.rst_n.value = 1
    task = cocotb.start_soon(chip_task(dut, chip, CLK_NS, broken))
    # A cocotb task that raises fails the test, so a broken rule cannot pass quietly.
    return chip, task


async def ask(dut, *request):
    got = bytearray()

    async def listen():
        while len(got) < REPLY_LEN:
            await FallingEdge(dut.tx)
            await Timer(BIT_NS // 2, unit="ns")
            levels = [int(dut.tx.value)]
            for _ in range(9):
                await Timer(BIT_NS, unit="ns")
                levels.append(int(dut.tx.value))
            got.append(decode(levels))

    reader = cocotb.start_soon(listen())
    for byte in encode(*request):
        for level in frame(byte):
            dut.rx.value = level
            await Timer(BIT_NS, unit="ns")
    await with_timeout(reader, 3, "ms")
    return decode_run(bytes(got))


@cocotb.test()
async def scattered_words_come_back(dut):
    """Long enough to need many refreshes in the middle of the traffic."""
    chip, _ = await start(dut)
    count = 1500
    wrote = await ask(dut, WRITE, LATE, 5, SCATTER, count, 77)
    assert (wrote.words, wrote.wrong) == (count, 0)
    for n in range(count):
        addr = (5 + n * SCATTER) & 0x1FFFFFF
        key = addr >> 9 & 3, addr >> 11 & 0x1FFF, addr & 0x1FF
        assert chip.cells[key] == pattern(addr, 77)
    before = chip.refreshes
    read = await ask(dut, CHECK, LATE, 5, SCATTER, count, 77)
    assert (read.words, read.wrong, read.bits) == (count, 0, 0)
    assert chip.commands[RD] == count
    assert chip.refreshes > before + 5 and chip.commands[REF] == chip.refreshes
    dut._log.info(f"{CLK_MHZ} MHz: {wrote.clocks / count:.2f} clocks a write, {read.clocks / count:.2f} a read")


@cocotb.test()
async def wrong_words_are_found(dut):
    await start(dut)
    await ask(dut, WRITE, LATE, 0, 1, 300, 9)
    await ask(dut, WRITE, LATE, 123, 1, 1, 10)
    read = await ask(dut, CHECK, LATE, 0, 1, 300, 9)
    assert (read.words, read.wrong, read.first) == (300, 1, 123)
    assert read.bits == pattern(123, 9) ^ pattern(123, 10)
    # Two more, with different lines wrong: `first` keeps the first, `bits` keeps all.
    await ask(dut, WRITE, LATE, 200, 1, 2, 10)
    read = await ask(dut, CHECK, LATE, 0, 1, 300, 9)
    flips = [pattern(n, 9) ^ pattern(n, 10) for n in (123, 200, 201)]
    assert flips[2] != flips[0] | flips[1] | flips[2]
    assert (read.wrong, read.first, read.bits) == (3, 123, flips[0] | flips[1] | flips[2])
    # And from the top down, which stops short of them.
    read = await ask(dut, CHECK, LATE, 299, -1, 90, 9)
    assert (read.words, read.wrong) == (90, 0)


@cocotb.test()
async def broken_wires_are_found(dut):
    """Data line 6 stuck low, and address line 3 stuck low."""
    broken = {"data": 1 << 6}
    await start(dut, broken)
    await ask(dut, WRITE, LATE, 0, 1, 64, 3)
    assert (await ask(dut, CHECK, LATE, 0, 1, 64, 3)).bits == 1 << 6
    broken.clear()
    broken["address"] = 1 << 3
    await ask(dut, WRITE, LATE, 0, 1, 64, 3)
    assert (await ask(dut, CHECK, LATE, 0, 1, 64, 3)).wrong == 32


async def size_probe(dut, bits):
    await start(dut, column_bits=bits)
    await ask(dut, WRITE, LATE, 0, 1, 1, 3)
    await ask(dut, WRITE, LATE, 1 << 24, 1, 1, 3)
    return (await ask(dut, CHECK, LATE, 0, 1, 1, 3)).wrong


@cocotb.test()
async def a_32_mb_chip_wraps(dut):
    assert await size_probe(dut, 9) == 1


@cocotb.test()
async def a_64_mb_chip_does_not(dut):
    assert await size_probe(dut, 10) == 0


@cocotb.test()
async def sampling_time_matters(dut):
    await start(dut)
    await ask(dut, WRITE, LATE, 0, 1, 50, 3)
    good = [late for late in range(4) if (await ask(dut, CHECK, late, 0, 1, 50, 3)).wrong == 0]
    arrives, leaves = 1.5 * CLK_NS + TO_CHIP + ACCESS, 2.5 * CLK_NS + TO_CHIP + HOLD
    assert good == [late for late in range(4) if arrives < (2 + late / 2) * CLK_NS < leaves]
    assert LATE in good


@cocotb.test()
async def half_a_request_is_dropped(dut):
    await start(dut)
    for byte in encode(WRITE, LATE, 0, 1, 1, 3)[:7]:
        for level in frame(byte):
            dut.rx.value = level
            await Timer(BIT_NS, unit="ns")
    await Timer(2100 * CLK_NS, unit="ns")
    assert (await ask(dut, WRITE, LATE, 0, 1, 1, 3)).words == 1
