# Experiment: depth frame to mesh

**Status: open.** Started 2026-12-13. Simulated on my Mac only. Nothing here has
run on hardware.

**Question:** can one depth frame become a recognizable 3D mesh using the number
format the 4x4 array already has, and what does that ask of the hardware around it?

The scene is a made-up room (table, chair, ball, cabinet), so the true depth is
known. The points come from `golden/transform_ref.py` in Q1.14 / Q7.8 (ADR-0002),
not from the RTL.

## Run it

Needs NumPy and Pillow. Full printed output is in [results.txt](results.txt).

    python3 explore/mesh/room_mesh.py     # clean depth, with and without the gap rule
    python3 explore/mesh/room_noise.py    # noise, comparing cleanup methods at 80x60
    python3 explore/mesh/room_sizes.py    # noise, 80x60 against 160x120, per object

## What I found

**1. The number format is good enough.** The largest coordinate error is 2.44 mm at
80x60 and 2.54 mm at 160x120, inside the derived bound of 5.63 mm. The accumulator
uses 25 of its 31 magnitude bits.

**2. The mesh needs a gap rule.** Joining every neighbor smears objects into the
wall behind them. Skipping a square when its depth jumps by more than 10% (or 6 cm,
whichever is larger) fixes that, and wrongly dropped none of the 4,287 squares that
sit on a single surface at 80x60.

![Clean mesh](room_mesh.png)

**3. Noise breaks small objects at 80x60.** A 3x3 median fixes most of the holes. At
2% noise, over 20 seeds:

| Cleanup | Holes in good surfaces | Median depth error | Median tilt error | Real gaps wrongly joined |
|---|---|---|---|---|
| None | 16.6% | 45.5 mm | 51.3° | 6.0% |
| 3x3 median | 3.5% | 23.9 mm | 22.0° | 25.1% |
| Average of 4 frames | 6.4% | 23.9 mm | 32.1° | 13.1% |
| Median, then average of 4 | 3.0% | 12.8 mm | 13.5° | 24.0% |

The median is not free: it blurs object edges, so more real gaps get joined.

![Noise and cleanup](room_noise.png)

**4. 160x120 brings the small objects back.** Share of each object's squares kept and
within 10 cm of the true depth, with one 3x3 median:

| Object | 80x60, 2% noise | 160x120, 2% noise | 160x120, 4% noise |
|---|---|---|---|
| Table top | 47% | 88% | 77% |
| Table legs | 20% | 71% | 55% |
| Chair seat and back | 75% | 90% | 78% |
| Chair legs | 21% | 74% | 55% |
| Ball | 65% | 86% | 63% |

The 4% column is there because smaller sensor cells may be noisier per cell. It costs
four times the points (115.2 KB per frame) and about four times the triangles
(36,786 on the clean frame against 8,792).

![Grid sizes](room_sizes.png)

## What this means for the design

Decided:

- Get the mesh working before adding any obstacle detection.

Where the results point, not final while this is open:

| Decision | Leaning | Evidence | What would change it |
|---|---|---|---|
| Grid size | 160x120, kept as a setting | Finding 4 | The display can't draw about 37,000 triangles fast enough |
| Depth cleanup | One 3x3 median before the array | Finding 3 | A real sensor is clean enough without it, or loses too many edges with it |
| Averaging frames | Leave out | It should smear when anything moves, which I have not tested | Surfaces are still too rough with a still sensor |
| Joining points | Grid neighbors plus the gap rule | Finding 2 | A sensor that doesn't give a regular grid |
| Extra hardware | Depth-to-point step before the array, about two multiplies per point | The array only does the matrix step | Nothing so far |

**Estimated cost of one median, not synthesized:** about 1,000 to 1,500 LUTs, no
multipliers, 1 to 2 memory blocks and about one row of delay (roughly 7 µs at 25 MHz).
That is 1 to 2% of an LFE5U-85F's logic.

## Still open

- [ ] How fast can the display board draw each grid size?
- [ ] How noisy is a real sensor? The 1 to 4% noise, 2% missing cells and blurred edges
      are my assumptions, not measurements.
- [ ] Does a simple hardware median still work with missing readings? Mine skips them.
      Filling each one with the last good reading is cheaper, but untested.
- [ ] What does the median really cost once synthesized?
- [ ] Does the RTL give the same points as the Python reference on this scene?

**I'll close this when** a saved scene shows up on the display as a recognizable mesh and
the FPGA's points match the ones calculated here.

## Log

- **2026-12-13:** Built the clean mesh, added the gap rule, then tested noise, cleanup and
  grid size. Started out leaning to 80x60 and moved to 160x120 after finding 4.
