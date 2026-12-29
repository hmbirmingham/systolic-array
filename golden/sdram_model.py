"""An SDRAM chip that refuses to be driven wrongly.

It keeps time in nanoseconds and raises on any command that comes too soon, in the
wrong order, or too long after the last refresh. The limits are the slowest among
the chips in the ULX3S manual, so passing here covers all of them.
"""

NOP, ACT, RD, WR, PRE, REF, MRS = 0b0111, 0b0011, 0b0101, 0b0100, 0b0010, 0b0001, 0b0000

T_POWER, T_RCD, T_RP, T_RAS, T_RC, T_RFC = 200_000, 21, 21, 45, 67.5, 70
T_REFRESH = 64e6 / 8192


class Sdram:
    def __init__(self, column_bits=9, now=0, empty=0xDEAD):
        self.columns = 1 << column_bits
        self.cells, self.empty = {}, empty
        self.open = [None] * 4          # row
        self.opened = [-1e9] * 4
        self.free = [0.0] * 4           # when a bank may be opened again
        self.quiet_until = now + T_POWER      # when any command is allowed
        self.precharged = False
        self.mode = None
        self.refreshes = 0
        self.refresh_due = None
        self.commands = {}

    def clock(self, now, period, cmd, ba, a, dqm, dq):
        """One rising edge. `dq` is None if nobody drives it. Returns the word a read
        will put on the pins two edges later, or None."""
        if self.refresh_due is not None:
            assert now <= self.refresh_due, f"refresh late at {now} ns"
        if cmd & 0b1000 or cmd == NOP:
            return None
        self.commands[cmd] = self.commands.get(cmd, 0) + 1
        assert now >= self.quiet_until, f"command {cmd:04b} too soon at {now} ns"
        if cmd == PRE:
            assert a >> 10 & 1 and self.mode is None, "only used for all banks, at start-up"
            self.precharged, self.quiet_until = True, now + T_RP
        elif cmd == REF:
            assert self.precharged and all(r is None for r in self.open), "refresh with a row open"
            assert now >= max(self.free), f"refresh too soon after closing a row at {now} ns"
            self.refreshes += 1
            self.quiet_until = now + T_RFC
            if self.mode is not None:
                # A chip allows a few to be postponed. I ask for them on time.
                self.refresh_due = now + T_REFRESH
        elif cmd == MRS:
            assert self.refreshes >= 8, "mode set before eight refreshes"
            assert a & 0x7F == 0x20, f"expected CAS 2 and one word, got {a:013b}"
            self.mode, self.quiet_until, self.refresh_due = a, now + 2 * period, now + T_REFRESH
        elif cmd == ACT:
            assert self.mode is not None, "used before the mode was set"
            assert self.open[ba] is None, f"bank {ba} is already open"
            assert now >= self.free[ba], f"bank {ba} opened too soon at {now} ns"
            self.open[ba], self.opened[ba] = a, now
        else:
            row = self.open[ba]
            assert row is not None, f"bank {ba} is closed"
            assert now >= self.opened[ba] + T_RCD, f"column too soon after its row at {now} ns"
            assert a >> 10 & 1, "the row was left open"
            assert dqm == 0, "masked"
            closes = now + (period if cmd == RD else 2 * period)
            assert closes >= self.opened[ba] + T_RAS, f"row closed too soon at {now} ns"
            self.open[ba] = None
            self.free[ba] = max(closes + T_RP, self.opened[ba] + T_RC)
            key = ba, row, a & (self.columns - 1) & 0x3FF
            if cmd == WR:
                assert dq is not None, "a write with no data on the pins"
                self.cells[key] = dq
            else:
                assert dq is None, "I drove the pins during a read"
                return self.cells.get(key, self.empty)
        return None
