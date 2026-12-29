# Experiment: depth frame to mesh

**Status: open.** Started 2026-12-13. Findings 1 to 4 use a made-up room, simulated
on my Mac. The rest use a real lidar scan. In findings 8 and 10 the FPGA moves the
points into place, and in finding 12 it works them out from raw depth. Findings 13 and 14
simulate on my Mac what the FPGA would send, and [`docs/STAGES.md`](../../docs/STAGES.md) has the built version.

**Question:** can one depth frame become a recognizable 3D mesh using the number
format the 4x4 array already has, and what does that ask of the hardware around it?

The first scene is a made-up room (table, chair, ball, cabinet), so the true depth is
known. Its points come from `golden/transform_ref.py` in Q1.14 / Q7.8 (ADR-0002),
not from the RTL.

## Run it

Needs NumPy and Pillow. Full printed output is in [results.txt](results.txt).

    python3 explore/mesh/room_mesh.py     # clean depth, with and without the gap rule
    python3 explore/mesh/room_noise.py    # noise, comparing cleanup methods at 80x60
    python3 explore/mesh/room_sizes.py    # noise, 80x60 against 160x120, per object
    python3 explore/mesh/lidar_mesh.py    # real lidar frame, checked against a laser scanner
    python3 explore/mesh/lidar_fpga.py    # the same frame through the board
    python3 explore/mesh/lidar_room.py    # many frames joined into one room
    python3 explore/mesh/lidar_room_fpga.py    # the same room through the board, about 4 minutes
    python3 explore/mesh/lidar_room_check.py   # the room against the laser scanner
    python3 explore/mesh/lidar_depth_format.py # number formats for doing depth on the FPGA
    python3 explore/mesh/lidar_depth_fpga.py   # the room from raw depth on the board, 81 s
    python3 explore/mesh/lidar_changes.py      # send only what changed: cube sizes and message sizes
    python3 explore/mesh/lidar_moves.py        # the same with a box that moves, and lost messages
    python3 explore/mesh/lidar_changes_fpga.py # the rule as the FPGA runs it, against the first one
    python3 explore/mesh/lidar_changes_board.py # the same rule on the board, about 4 minutes

The lidar scripts need one scan from Apple's
[ARKitScenes](https://github.com/apple/ARKitScenes), about 110 MB. I don't
redistribute it. From its `raw/Validation/45261179` folder, put `lowres_depth.zip`,
`confidence.zip`, `lowres_wide_intrinsics.zip`, `highres_depth.zip` and
`lowres_wide.traj` in `explore/mesh/data/45261179/`. Apple's licence applies to the
data. `lidar_fpga.py` and `lidar_room_fpga.py` also need the array loaded on a ULX3S
(`bash boards/ulx3s/array_uart.sh --load`), and `lidar_depth_fpga.py` needs the depth design
(`bash boards/ulx3s/depth_uart.sh --load`), and `lidar_changes_board.py` the change-only one
(`bash boards/ulx3s/change_uart.sh --load`). The `room` and `depth` scripts need scikit-image
and SciPy. So do the scripts named `lidar_changes` and `lidar_moves.py`. All but
`lidar_changes.py` also need Numba. Run
`lidar_room.py` before the others.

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

### With a real lidar scan

The scan is a bathroom recorded with an iPad Pro's lidar, 256x192 cells per frame.
115 of its frames also have depth from a separate laser scanner, which I use as the
reference. The mesh is one frame, 2877.116.

**5. The point format was too coarse.** Q7.8 stores points in 3.9 mm steps, and that
puts a ripple on flat walls. The format is only a choice of where the point sits in
the same 16 bits, so changing it needs no RTL change. Triangle tilt caused by rounding,
at 160x120:

| Point format | Reach | Step | Median tilt | 90% within |
|---|---|---|---|---|
| Q7.8 | 128 m | 3.91 mm | 8.0° | 22.8° |
| Q6.9 | 64 m | 1.95 mm | 4.2° | 10.8° |
| Q5.10 | 32 m | 0.98 mm | 1.8° | 4.7° |
| Q4.11 | 16 m | 0.49 mm | 1.0° | 2.4° |

![Lidar mesh](lidar_mesh.png)

**6. This depth is much cleaner than I assumed.** Cell-to-cell noise is about 0.06% of
the distance, against the 1 to 4% I made up, and no readings are missing. Against the
laser scanner the median error is 17 mm and 90% of readings are within 34 mm, over 4.9
million readings from 0.3 to 3.1 m. Most of that is a steady offset: the lidar reads
about 16 mm short. I can't tell whether that is the sensor or how the two scans were
lined up. Apple also processes this depth before saving it, so a bare sensor may be
noisier.

**7. Edges are the weak spot.** The gap rule cuts only 0.34% of the good surface. But
at 160x120, 47.5% of the gaps the laser scanner sees have no gap in the lidar mesh
within one cell, because the lidar blurs depth across the edges of objects.

**8. The FPGA gives the same points.** I sent the 160x120 frame through the array on a
ULX3S in Q5.10. All 19,200 points matched the reference bit for bit, and the largest
rounding error was 0.73 mm. The Mac still turns depth into points and draws the mesh;
the board does the 4x4 transform. The frame took 38.5 s, nearly all of it the serial
link. With a faster link it takes 3.2 s (finding 10).

![Mesh from the FPGA's points](lidar_fpga.png)

**9. Many frames join into one room, once the drift is corrected.** I took 71 frames
over 35 s and used 69; the other two have no trusted depth. The scan records where the
sensor was about 10 times a second, and those positions drift, so a wall seen again later
lands in a second place. Two fixes: work out the position at each frame's exact time,
then nudge the frames until shared surfaces meet. Half the frames did the fitting. This
is measured on the other half, as the distance between the same surface in two frames:

| Positions | Within 5 s, median | More than 5 s apart, median | More than 5 s, 90% within |
|---|---|---|---|
| Nearest recorded | 8.2 mm | 14.8 mm | 34.6 mm |
| Blended to the frame's time | 5.6 mm | 12.5 mm | 29.4 mm |
| Drift corrected | 5.9 mm | 5.3 mm | 16.7 mm |

Correcting drift makes the frames close in time no better, 5.9 mm against 5.6. All of
its gain is on places seen again later. This is how well the frames agree with each other,
not how accurate the room is. Finding 11 checks that.

The room is 71,412 triangles on a 2 cm grid. This ran on the Mac only.

![One room from many frames](lidar_room.png)

**10. The whole room works through the FPGA too.** I sent all 69 frames through the array
at 160x120, using the corrected positions from finding 9. All 1,324,800 points matched the
reference bit for bit. I built the room twice from the same frames, once with points moved
by the Mac in floating point and once with the board's:

| | Mac, floating point | FPGA, 16-bit |
|---|---|---|
| Triangles in the bathroom | 73,646 | 73,605 |
| Largest error on a point | reference | 0.89 mm |
| Distance between the two surfaces | reference | 0.05 mm median, 99% within 0.25 mm |

I first reported 99% within 1.12 mm. That was mostly my comparison: each room got its own
grid, and the two grids sat a fraction of a millimetre apart. Both now use one grid.

That is far below the 5 mm the frames themselves disagree by, so the 16-bit format is not
what limits this room. The Mac still turns depth into points, corrects the drift and builds
the mesh.

It took 223 s, or 3.2 s per frame. The serial link now runs at 1M baud instead of 115,200
and is still the limit. The lidar recorded 60 frames a second, so this is nowhere near live.

![The room from the FPGA's points](lidar_room_fpga.png)

**11. The room is about 2% too small, and correcting the drift did not make it more
accurate.** The laser scanner saw the two ends of the room. At each end I joined its frames
using only the laser's surfaces, then laid my room on top as one rigid piece. What is left
over is error in my room:

| Room | Basin end, median | Basin end, size | Shower end, median | Shower end, size |
|---|---|---|---|---|
| Recorded positions | 4.2 mm | -1.4% | 7.1 mm | -1.3% |
| Drift corrected | 4.7 mm | -1.8% | 7.9 mm | -1.6% |
| Drift corrected, lidar offset removed | 3.2 mm | -0.5% | 6.8 mm | -1.1% |

The lidar reads short, 15 mm at the basin and 21 mm at the shower, so walls land too close
and the room shrinks. In the last row each end uses the offset measured at the other end,
and both improve. That explains part of the shrinkage. I don't know what causes the rest.

The laser's own frames agree to 0.6 and 0.9 mm. When I made my room 1% bigger on purpose,
the check measured about 1% bigger. It covers only 16% of my room at one end and 21% at the
other, and no laser frame ties the ends together, so I can't check the overall length or
width.

**12. The FPGA can start from raw depth.** Until here the Mac turned each distance into a
point. Now the board does it, with two multiplies per point before the array. Lengths are in
half millimetres, because the lidar reports whole millimetres and doubling needs no
multiplier. I compared step sizes on all 69 frames, with 16 fraction bits for the ray slopes:

| Step | Reach | Largest error | Median tilt from rounding |
|---|---|---|---|
| Finding 10's format, points from the Mac | 32 m | 0.89 mm | 2.2° |
| 1 mm | 32.8 m | 1.17 mm | 4.1° |
| **0.5 mm** | 16.4 m | 0.62 mm | 2.1° |
| 0.25 mm | 8.2 m | 0.39 mm | 1.0° |

I chose 0.5 mm. The deepest reading here is 5.8 m, and 8.2 m leaves little room for a
bigger space. On the board, over the same 1M baud link:

| | Finding 10 | From raw depth |
|---|---|---|
| Points that differ from the reference | 0 of 1,324,800 | 0 of 1,324,800 |
| Time per frame | 3.2 s | 1.17 s |
| All 69 frames | 223 s | 81 s |
| Distance to the floating-point room, 99% within | 0.25 mm | 0.13 mm |

It is faster because the Mac sends 2 bytes per point instead of 16, and gets 6 back instead
of 16. A cell with no reading comes back marked as missing. This scan has none, so I tested
that with made-up frames.

**13. Sending only what changed fits the link, but only with a smaller message.** Simulated on
the Mac, not built. I replayed the scan at 10 frames a second, 354 frames. The link carries about
10 KB a frame at that rate and a full frame of points is 115 KB. The room is split into cubes,
and the sender sends a cube until it has been sent in a few frames, then stays quiet about it.

A point costs 6 bytes as coordinates. The smaller message is one bit per pixel saying whether it
was sent, plus its 2-byte depth. The receiver then has to work out those points itself.

| Rule | Points skipped | As coordinates | Bitmap and depth | Room still there |
|---|---|---|---|---|
| 5 cm cubes, 3 frames | 89.6% | 12.0 KB | 6.4 KB | 60.8% |
| 5 cm cubes, 5 frames | 83.0% | 19.6 KB | 8.9 KB | 87.8% |
| 5 cm cubes, 10 frames | 67.6% | 37.3 KB | 14.8 KB | 96.9% |
| 2 cm cubes, 3 frames | 80.9% | 22.0 KB | 9.7 KB | 93.2% |
| Everything, 5 frames a second | | | | 90.2% |

"Still there" is the share of the room built from every point that has a surface within 2 cm. The
best rule that fits as coordinates kept 53%. I picked 2 cm cubes and 3 frames. That room is a
median 1.68 mm from the full one. It needs 2 bits a cube, 3.4 MB for a 6 x 6 x 3 m room, so it has
to go in the board's external memory.

These figures leave out points near edges and points the lidar is unsure of. With those included the
message grows to 11.8 KB, and with the recorded positions instead of the corrected ones to 10.4 KB.
Neither fits.

**14. The room recovers when something moves, once the sender looks through old surfaces.** Also
simulated. Nothing moves in the scan, so I put a made-up 25 cm box in it, with about 5 mm of error,
and moved it from one spot to another after frame 141. Then I did it the other way round. With
finding 13's rule over a third of the old box stays behind, because the sender never mentions a cube
again.

The new rule: when a reading ends at least 10 cm behind a cube marked full, send that reading. After
5 such frames with no surface in the cube, mark it empty. The receiver switches to new readings once 2
in a row disagree with what it has. The bitmap now leaves out groups of 8 pixels with nothing sent.

| Rule | KB a frame | Old box left | New box there | Room there, nothing moving |
|---|---|---|---|---|
| Finding 13 | 8.5 | 38.3% and 37.9% | 81.0% and 94.5% | 92.6% |
| With looking through | 9.1 to 9.2 | 1.1% and 5.8% | 81.1% and 94.5% | 94.1% |

The two box figures are the two directions. Without the packed bitmap the new rule needs 10.3 KB.
At its worst it runs 2.7 s late. Counting the looks takes 3 more bits a cube, so the memory for a
6 x 6 x 3 m room grows from 3.4 to 8.4 MB.

Then I lost messages at random, one row of the image each:

| Lost | Room there, nothing moving | New box there |
|---|---|---|
| Nothing | 94.1% | 81% and 95% |
| 1% of rows | 93.4% | 82% and 86% |
| 5% of rows | 90.6% | 71% and 54% |
| 20% of rows | 80.1% | 41% and 32% |
| Everything for 1 s, three times | 88.7% | 81% and 94% |

Telling the sender what was lost, so it doesn't count those readings, brings the 1 s cuts back to
91.7%. For scattered rows it does little: 5% goes from 90.6% to 90.9%. A cube is counted
if any of its points arrive. Sending the exact lost rows again should fix that. I haven't
tested it.

## What this means for the design

Decided:

- Get the mesh working before adding any obstacle detection.

Where the results point, not final while this is open:

| Decision | Leaning | Evidence | What would change it |
|---|---|---|---|
| Grid size | 160x120, kept as a setting | Finding 4 | The display can't draw about 37,000 triangles fast enough |
| Point format | Half millimetres in 16 bits, instead of Q7.8 or Q5.10 | Findings 5, 10 and 12 | A scene that reaches past 16 m |
| Depth cleanup | None for depth like this scan's. One 3x3 median if the sensor is noisy | Findings 3 and 6 | Noise measured on the sensor I end up using |
| Sensor offset | Measure it and add it back before building the mesh | Finding 11 | The sensor I use has no steady offset |
| Averaging frames | Leave out | It should smear when anything moves, which I have not tested | Surfaces are still too rough with a still sensor |
| Joining frames | Correct the drift, then average into a grid | Finding 9, but see 11 | It is too slow or too big for the display board |
| Joining points | Grid neighbors plus the gap rule | Finding 2 | A sensor that doesn't give a regular grid |
| What to send | Only cubes that changed, as a bitmap and depth. Sender built, receiver simulated | Findings 13 and 14, [stages](../../docs/STAGES.md) | Live drift adds more traffic than the link has left |
| Extra hardware | Depth-to-point step before the array, two multiplies per point. Built | Finding 12 | A lens whose rays are not a grid |

**Estimated cost of one median, not synthesized:** about 1,000 to 1,500 LUTs, no
multipliers, 1 to 2 memory blocks and about one row of delay (roughly 7 µs at 25 MHz).
That is 1 to 2% of an LFE5U-85F's logic.

## Still open

- [ ] How fast can the display board draw each grid size?
- [ ] How noisy is a bare sensor? Finding 6 covers depth that Apple had already processed.
- [ ] Can the mesh find the gaps the lidar blurs over?
- [ ] Where does the 16 mm offset come from? It explains part of why the room is too small
      (finding 11).
- [ ] What causes the rest of the shrinkage?
- [x] Do many frames line up into one room? Yes, after correcting drift (finding 9).
- [ ] Can drift be corrected as frames arrive? Finding 9 uses the whole scan at once.
- [ ] What do the mirror and window do to the mesh?
- [ ] Does a simple hardware median still work with missing readings? Mine skips them.
      Filling each one with the last good reading is cheaper, but untested.
- [ ] What does the median really cost once synthesized?
- [ ] Can the link carry frames live? In simulation 1M baud is enough for 10 frames a second if
      only what changed is sent (findings 13 and 14). The sender is built and its answers fit. It can
      run 2.6 s late, and nothing receives it live yet.
- [ ] Does sending lost rows again bring the room back?
- [ ] What does something that keeps moving do, such as a person? The box in finding 14 jumps once.
- [ ] What does the FPGA use to drop points near edges? The simulation uses the Mac's filter.
- [x] Does the RTL give the same points as the Python reference? Yes, on the board, for one
      real frame (finding 8) and for the whole room (findings 10 and 12).

**I'll close this when** a saved scene shows up on the display as a recognizable mesh and
the FPGA's points match the ones calculated here. The second half is done.

## Log

- **2026-12-13:** Built the clean mesh, added the gap rule, then tested noise, cleanup and
  grid size. Started out leaning to 80x60 and moved to 160x120 after finding 4.
- **2026-12-21:** Moved to a real lidar scan. The ripple on the walls turned out to be the
  number format, so I moved the points to Q5.10. Ran the frame through the array on the board.
- **2026-12-21:** Joined 69 frames into one room. The recorded positions drift, so I added a
  correction and checked it on frames it had not used.
- **2026-12-21:** Raised the serial link to 1M baud and ran all 69 frames through the board.
- **2026-12-21:** Checked the room against the laser scanner. The shape holds, but it is about
  2% too small.
- **2026-12-22:** Moved the depth-to-point step onto the FPGA and ran all 69 frames from raw
  depth. Found that my room comparison was adding most of the gap in finding 10, and fixed it.
- **2026-12-23:** Simulated sending only what changed. It fits the link at 10 frames a second with a
  smaller message. Moving a box showed the first rule leaves old objects behind, so I changed it.
- **2026-12-25:** Built that rule on the FPGA, with the record of the room in external memory. All
  354 frames match the reference.
