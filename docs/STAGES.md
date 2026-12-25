# The FPGA stages side by side

Four designs so far, each building on the one before. All ran on the same ULX3S (LFE5U-85F)
with the same real lidar scan, except the memory test, which has its own patterns. A frame
is 160x120, 19,200 readings. Updated 2026-12-25.

| | 1. Array | 2. Raw depth | 3. External memory | 4. Only what changed |
|---|---|---|---|---|
| What the FPGA does | Moves points into place | Works out the points too | Writes and checks 32 MB | Also decides what is worth sending |
| Main file | `tile_host.sv` | `depth_points.sv` | `sdram.sv` | `change_points.sv` |
| Mac sends, a frame | 307 KB of points | 38 KB of depth | | 39 KB of depth |
| FPGA answers, a frame | 307 KB | 115 KB | | **9.1 KB** |
| Time a frame over serial | 3.2 s | 1.17 s | | **0.52 s** |
| Time a frame on the chip | | about 12 ms, simulated | | **34 ms, 49 at most** |
| Compared with the reference | 1,324,800 points | 1,324,800 points | 67 million words | 6,796,800 readings |
| Differences | 0 | 0 | 0 | 0 |
| Planted bugs caught | 20 of 22 | 29 of 29 | 16 of 16 | 22 of 22 |
| Clock, and nextpnr's estimate | 25, 55.8 MHz | 25, 59.7 MHz | 50, 84.4 MHz | 50, **51.9 MHz** |
| Multipliers, of 156 | 16 | 14 | 6 | 27 |
| Memory blocks, of 208 | 1 | 3 | 0 | 41 |
| Logic cells, of 83,640 | 2,895 | 2,959 | 1,202 | 6,024 |

The other two planted bugs in stage 1 restart a readout, and the build log explains why they don't show.
Stages 1 and 2 used 69 frames. Stage 4 used 354 frames at 10 a second, with a made-up box
that moves halfway.

## What the comparison says

**The answer is now small enough, the question is not.** At 10 frames a second the link
carries about 10 KB a frame each way. Stage 4's answers fit at 9.1 KB. The depth going in
is 39 KB, because the Mac stands in for the sensor. A sensor wired to the FPGA would not
use this link.

**The chip keeps up.** 34 ms on average and 49 ms at worst, out of 100. Three quarters of it is
looking through old surfaces. That walk takes 775,000 steps a frame. One bit for each block of
4x4x4 cubes, kept on the chip, tells it where to skip the memory, so it only reads 30,500 times.

**Timing is the tight part, not space.** Stage 4 uses 7% of the logic, but its estimate is only
4% above its clock. nextpnr moves by 7 to 8% between runs, so the next change may miss 50 MHz.

## The rule in whole numbers

The simulation of 2026-12-23 used square roots and division. The FPGA version steps by 2 cm of
depth instead of 2 cm of distance, and needs neither. Each cube is one 16-bit word.

| | KB a frame | Late | Room there | Old box left | New box there |
|---|---|---|---|---|---|
| First simulation | 9.1 to 9.2 | 2.7 s | 94.1% | 1.1% and 5.8% | 81.1% and 94.5% |
| As built | 9.0 to 9.1 | 2.6 s | 93.8% | 1.1% and 5.3% | 80.9% and 94.5% |

"Late" and the room figures come from the Mac's receiver. The board's choices are identical to
the ones it was given.

The memory holds 10.2 x 5.1 x 2.6 m of cubes. Past that, two cubes share a word. This room is
3.4 m high, so some do, and it gave the same figures as a memory with a word for every cube.

## What broke

- **Memory.** Sampling the reply 2 clocks after the request gave 0 wrong words in one run and
  2,199 of 100,000 in the next. 2.5, 3 and 3.5 clocks gave 0 in both, and I use 2.5.
- **Memory.** My first check reported 8,388,639 wrong words. The script tested 25 address bits and
  the chip has 24. A model of a perfect chip predicted the same number.
- **Memory.** The first tests missed 3 of 16 planted bugs. I made the model stricter.
- **Change-only.** The second half of the row slopes was never stored. An index
  worked out from a signed number went negative. The first simulation run caught it.

## Flags for the next stages

| Flag | Why it matters | What would settle it |
|---|---|---|
| **No receiver yet** | The FPGA sends changes, and only a simulation on the Mac turns them into a room | Build the receiving side, starting on the Mac |
| **2.6 s late at worst** | Too late to warn about an obstacle | Decide on the FPGA and send that first |
| **The Mac still filters** | It drops readings near edges and ones the lidar is unsure of. Without that the first rule grew from 9.7 to 11.8 KB, which does not fit | Put the filter on the FPGA |
| **4% timing margin** | Obstacle detection will add logic | Split the slowest path. It selects what to feed the array, multiplies and adds, all in one clock |
| **100 MHz memory does not build** | nextpnr estimates 82 MHz, so 50 MHz is what I have | Only needed if 50 MHz runs out |
| **No sensor** | Depth comes from a file and Apple has processed it | Wire one to the FPGA |
| **Positions come from the Mac** | They are corrected using the whole scan, which can't be done live | Correct drift as frames arrive |
| **Lost messages** | Losing 5% of rows leaves 90.6% of the room. Sending them again is untested | Add it to the simulation first |
| **Things that keep moving** | The box jumps once. A person does not | A scene with steady motion |

Heat, voltage and long runs are not covered either. The longest run was about 3 minutes.

I'd take the receiver first. It is the missing half of stage 4 and needs no new hardware. Then
obstacles by plain geometry on the FPGA, and a neural network only after that.

## Run it

```bash
bash boards/ulx3s/sdram_test.sh 50 --load      # SRAM only, gone at power-off
.venv/bin/python boards/ulx3s/sdram_test_check.py
bash boards/ulx3s/change_uart.sh --load
.venv/bin/python boards/ulx3s/change_check.py  # made-up frames, about 20 s
python3 explore/mesh/lidar_changes_board.py    # the real scan, about 4 minutes
python3 explore/mesh/lidar_changes_fpga.py     # the second table, no board
```
