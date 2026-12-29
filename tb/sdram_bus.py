"""Puts golden/sdram_model.py on a controller's pins.

Read data is only there for the window I expect on the board, and is noise the rest of
the time.
"""

import random

import cocotb
from cocotb.triggers import FallingEdge, Timer
from cocotb.utils import get_sim_time

# ns out of the FPGA, through the chip and back, and how long the chip holds a word.
TO_CHIP, ACCESS, HOLD = 3.0, 6.5, 2.5


async def chip_task(dut, chip, clk_ns, broken=None):
    """A broken timing rule raises here, which fails the test."""
    noise, broken = random.Random(1), {} if broken is None else broken

    async def answer(word):
        await Timer(round((clk_ns + TO_CHIP + ACCESS) * 1000), unit="ps")
        dut.dq_i.value = word
        await Timer(round((clk_ns + HOLD - ACCESS) * 1000), unit="ps")
        dut.dq_i.value = noise.getrandbits(16)

    while True:
        await FallingEdge(dut.clk)
        if not dut.rst_n.value:
            continue
        dq = int(dut.dq_o.value) if dut.dq_oe.value else None
        word = chip.clock(
            get_sim_time("ns"), clk_ns, int(dut.cmd.value), int(dut.ba.value),
            int(dut.a.value) & ~broken.get("address", 0), int(dut.dqm.value), dq,
        )
        if word is not None:
            cocotb.start_soon(answer(word & ~broken.get("data", 0)))
