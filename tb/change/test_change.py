"""cocotb suite for choosing what to send, byte stream in and out, with a modelled SDRAM.

Every answer and every word left in the memory is compared with golden/change_ref.py.
"""

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer, with_timeout
from cocotb.utils import get_sim_time

from change_protocol import decode_frame, encode_erase, encode_go
from change_ref import blank, changes, directions
from depth_protocol import ACK, REFUSAL, encode_camera, encode_pose, encode_row
from depth_ref import MISSING, DepthFormat, depth_to_world, quantize_pose, quantize_rays
from sdram_bus import chip_task
from sdram_model import Sdram

COLS, ROWS, CLK_NS = 16, 12, 20
CELLS, BITS = COLS * ROWS, (5, 4, 4)
FMT = DepthFormat()


class Board:
    """The board on one side and the golden model on the other, given the same frames."""

    def __init__(self, dut):
        self.dut, self.chip = dut, Sdram(now=get_sim_time("ns"))
        self.words, self.near = blank(BITS)
        self.got = bytearray()

    async def start(self):
        dut = self.dut
        dut.in_valid.value = dut.out_ready.value = dut.in_data.value = dut.dq_i.value = 0
        dut.rst_n.value = 0
        cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
        await Timer(5 * CLK_NS, unit="ns")
        await FallingEdge(dut.clk)
        dut.rst_n.value = 1
        cocotb.start_soon(chip_task(dut, self.chip, CLK_NS))
        cocotb.start_soon(self.listen())
        return self

    async def listen(self, rng=np.random.default_rng(0)):
        while True:
            await FallingEdge(self.dut.clk)
            self.dut.out_ready.value = int(rng.random() < .8)
            await RisingEdge(self.dut.clk)
            if self.dut.out_ready.value and self.dut.out_valid.value:
                self.got.append(int(self.dut.out_data.value))

    async def send(self, data):
        for byte in data:
            await FallingEdge(self.dut.clk)
            self.dut.in_valid.value, self.dut.in_data.value = 1, byte
            await RisingEdge(self.dut.clk)
            while not self.dut.in_ready.value:
                await RisingEdge(self.dut.clk)
        await FallingEdge(self.dut.clk)
        self.dut.in_valid.value = 0

    async def answer(self, quiet=60, ms=20):
        """Everything up to `quiet` clocks of silence once it has started."""
        async def collect():
            while not self.got:
                await RisingEdge(self.dut.clk)
            seen = -1
            while seen != len(self.got):
                seen = len(self.got)
                await Timer(quiet * CLK_NS, unit="ns")
        self.got.clear()
        await with_timeout(collect(), ms, "ms")
        return bytes(self.got)

    async def ask(self, data):
        reader = cocotb.start_soon(self.answer(quiet=160))
        await self.send(data)
        return await reader

    async def load(self, depth, rays, pose):
        for part in (encode_camera(*rays), encode_pose(*pose), *(encode_row(r, d) for r, d in enumerate(depth))):
            assert await self.ask(part) == bytes([ACK])

    async def erase(self):
        assert await self.ask(encode_erase()) == bytes([ACK])
        self.words, self.near = blank(BITS)

    async def frame(self, depth, rays, pose, now):
        """Runs one frame on both. Returns which readings were sent and the board's tally."""
        await self.load(depth, rays, pose)
        points = depth_to_world(depth, *rays, *pose, FMT)
        usable, want = (points != MISSING).all(0), np.zeros(3, np.int64)
        send = changes(self.words, self.near, points, usable, depth.reshape(-1).astype(np.int64) * 2,
                       *directions(*pose, *rays), now, BITS, want)
        reply = await self.ask(encode_go(now))
        at = 0

        def read(n):
            nonlocal at
            at += n
            assert at <= len(reply), "the reply stopped early"
            return reply[at - n:at]

        got, gave, tally = decode_frame(read, CELLS)
        assert at == len(reply), "bytes after the end"
        assert np.array_equal(got, send), f"frame {now}: {np.flatnonzero(got != send)} differ"
        assert np.array_equal(gave, np.where(send, depth.reshape(-1), 0))
        assert (tally.steps, tally.reads, tally.writes) == tuple(want)
        self.compare()
        return send, tally

    def compare(self):
        for (bank, row, column), word in self.chip.cells.items():
            assert word == self.words[row << 11 | bank << 9 | column]
        assert len(self.chip.cells) == len(self.words)


def view(angle=0., at=(0., 0., 0.)):
    c, s = np.cos(angle), np.sin(angle)
    T = np.eye(4)
    T[:3, :3], T[:3, 3] = [[c, 0, s], [0, 1, 0], [-s, 0, c]], at
    rays = [quantize_rays(np.linspace(-.5, .5, n), FMT) for n in (COLS, ROWS)]
    return rays, quantize_pose(T, FMT)


@cocotb.test()
async def a_wall_goes_quiet_and_a_moved_one_clears(dut):
    """The rule itself, seen from outside: three frames of wall, then silence. When the
    wall steps back, five frames of looking through where it was, then silence."""
    board = await Board(dut).start()
    await board.erase()
    wall, back = np.full((ROWS, COLS), 260), np.full((ROWS, COLS), 420)
    lens, sent = view(), []
    for now in range(5):
        sent.append((await board.frame(wall, *lens, now))[0].sum())
    assert sent == [CELLS] * 3 + [0, 0]
    sent = [(await board.frame(back, *lens, now))[0].sum() for now in range(5, 12)]
    assert min(sent[:5]) > 0 and sent[5:] == [0, 0]
    # And the first wall is new again if it comes back.
    assert (await board.frame(wall, *lens, 12))[0].sum() > 0


@cocotb.test()
async def random_rooms_match(dut):
    """Moving sensor, holes, readings too far to fit, and frame numbers that wrap."""
    board = await Board(dut).start()
    await board.erase()
    rng = np.random.default_rng(5)
    base = rng.integers(200, 500, (ROWS, COLS))
    for f in range(14):
        depth = np.where(rng.random(base.shape) < .15, rng.integers(120, 900, base.shape), base)
        depth[rng.random(base.shape) < .1] = 0
        depth[rng.random(base.shape) < .02] = 17_000
        lens = view(rng.normal(0, .1), rng.normal(0, .02, 3) + np.array([-7, .5, 3]) * (f % 5 == 4))
        await board.frame(depth, *lens, 1018 + f)


@cocotb.test()
async def erase_forgets(dut):
    board = await Board(dut).start()
    depth, lens = np.full((ROWS, COLS), 300), view()
    await board.load(depth, *lens)
    assert await board.ask(encode_go(0)) == bytes([REFUSAL])        # memory is still noise
    await board.erase()
    for now in range(4):
        send, _ = await board.frame(depth, *lens, now)
    assert not send.any()
    await board.erase()
    assert (await board.frame(depth, *lens, 4))[0].all()


@cocotb.test()
async def bad_requests_change_nothing(dut):
    board = await Board(dut).start()
    await board.erase()
    depth, lens = np.full((ROWS, COLS), 300), view()
    await board.frame(depth, *lens, 0)
    no = bytes([REFUSAL])
    assert await board.ask(encode_go(1)) == no                      # rows are used once
    await board.load(depth, *lens)
    bad = bytearray(encode_row(5, depth[5]))
    bad[9] ^= 1
    assert await board.ask(bad) == no
    assert await board.ask(encode_go(1)) == no                      # row 5 is now in doubt
    assert await board.ask(encode_row(ROWS, depth[0])) == no
    await board.send(encode_pose(*lens[1])[:9])                     # and one that stops halfway
    await Timer(600 * CLK_NS, unit="ns")
    board.compare()
    await board.frame(depth, *lens, 1)
