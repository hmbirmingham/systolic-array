# Build log

One entry per PR: what I built, what broke, what I had to decide.

---

## 2026-10-29 — Day 1: toolchain

No RTL. Installed and verified the toolchain first.

### Versions

| Tool | Version | Source |
|---|---|---|
| Yosys | 0.70+277 (`77dddbd66`) | OSS CAD Suite `20261029` |
| nextpnr-ice40 / ecp5 | 0.11.1-83-g9691ce8c | same |
| Verilator | 5.053 devel | same |
| Icarus Verilog | 14.0 devel (s20260301-776-g699144553) | same |
| GTKWave | 4.0.0-prealpha | same |
| Python | 3.13.18 | Homebrew `python@3.13` |
| cocotb | 2.1.0 | venv wheel, `cp313` |
| NumPy | 2.5.4 | venv |

Tarball, pinned: `oss-cad-suite-darwin-arm64-20261029.tgz`, 525,007,575 bytes,
sha256 `5a431a6578c93bcf7cd05451cd556f549232f335051adc7cc85b802a5c51fb94`.
Installed to `~/oss-cad-suite`, outside the repo — it's a shared toolchain, not
a project dependency. Host: MacBook Air M4, macOS 26.6.2, arm64.

### Three things that had to be sorted before any RTL

**Anaconda's Python can't be used.** My default `python3` is Anaconda's 3.14.6.
cocotb embeds libpython into the simulator process and Anaconda's build fails
that with `Failed to import encodings module`. `PYTHONHOME` doesn't fix it. The
venv is built from Homebrew's `python@3.13`, a framework build, which embeds
cleanly. I'd checked that cocotb ships a `cp314` wheel and wrongly concluded 3.14
was fine; *which* Python matters for embedding, not which version.

**`~/oss-cad-suite/bin/*` are wrapper scripts, not binaries.** `bin/vvp` is bash
and exports `PYTHONEXECUTABLE` and `PYTHONHOME` at the suite, forcing cocotb
onto the suite's bundled Python 3.11. That interpreter has no numpy, and every
assertion I write compares against a NumPy model, so the oracle would have been
unreachable. `ICARUS_BIN_DIR` points at `libexec/` instead. (Revised on day 5 —
this is right on macOS only.)

**cocotb 2.x is not 1.x.** `COCOTB_TEST_MODULES`, not `MODULE`.
`Timer(1, unit="ns")`, not `units`. Most tutorials online are 1.x and won't run.

Encoded in [`../env.sh`](../env.sh) and [`../tb/sim.mk`](../tb/sim.mk).

### Smoke test

Version output isn't evidence the chain works, so I proved it on a throwaway
8-bit adder: SystemVerilog → Icarus → cocotb → NumPy comparison over 20 random
vectors. That's the pattern every benchmark here depends on.

### Open

Surfer is not bundled in OSS CAD Suite; only GTKWave ships. Using GTKWave for
now. cocotb's `libpython` resolves into the Homebrew Cellar path, so a
`brew upgrade python@3.13` breaks `.venv` until it's rebuilt.

---

## 2026-10-31 — Day 2: PR 1, repo scaffold

Layout, README stub, MIT license, `.gitignore`, this log.

### The branch sequence in my scope doc doesn't work

```bash
git init -b main
git checkout -b dev
git checkout -b test
git checkout dev      # error: pathspec 'dev' did not match any file(s)
```

Before the first commit exists, `git checkout -b` doesn't create a branch, it
repoints unborn `HEAD`, so each call overwrites the last. Those four lines leave
one unborn branch called `test`, no `main`, and no commits. Confirmed in a
throwaway repo.

`main` is now an empty root commit, `dev` branched from it, `test` from `dev`.
`main` only ever receives code already promoted through `test`, and the scaffold
arrived on `dev` via PR 1 like any other feature.

### Layout

```
rtl/      pe.sv, systolic_4x4.sv
tb/       sim.mk, per-block cocotb tests
golden/   NumPy reference models
synth/    yosys/nextpnr scripts, reports/
docs/     this log, decisions/
```

This repo is public, so this log is public. `CLAUDE.md` and a private log for
context belonging to my other projects are gitignored. Everything needed to
build and verify the array is in the repo.

---

## 2026-11-07 — PR 2: the PE, and a latent bug in sim.mk

`rtl/pe.sv` plus its cocotb suite and NumPy golden model. Every assertion
compares the RTL against `golden/pe_model.py` rather than a number typed into
the testbench: a MAC has an exact definition, so there was no reason to accept a
weaker oracle than the real one.

**`tb/sim.mk` had a bug that would have bitten the first testbench either way.**

```make
RTL_DIR ?= $(realpath $(dir $(lastword $(MAKEFILE_LIST)))/../rtl)
```

`?=` defines a *recursive* variable, so `MAKEFILE_LIST` is read when `RTL_DIR`
is first used — not where it is written. By then cocotb's `Makefile.sim` and its
own includes have been pulled in, `lastword` points at a makefile inside
`site-packages`, there is no `../rtl` beside it, `realpath` returns empty, and
the build dies with ``No rule to make target `/pe.sv'``. The message names a
path that appears nowhere in the repo, which is what makes it slow to find.

Fixed by pinning the directory at parse time with `:=` and leaving `RTL_DIR`
itself overridable:

```make
SIM_MK_DIR := $(dir $(lastword $(MAKEFILE_LIST)))
RTL_DIR ?= $(realpath $(SIM_MK_DIR)/../rtl)
```

**The suite was mutation-tested rather than trusted for being green.** Four
deliberate breaks in `pe.sv`, all caught: truncating the product to
`2*DATA_W-1` bits (1 failure, the `-128 * -128` corner), letting `en` outrank
`clear` (1), forwarding operands while stalled (2), and overwriting the
accumulator instead of adding to it (4). Six tests passing says nothing about
whether they can fail; killing four mutants says they can.

**Synthesis, as a smoke check only** — the real synthesis work is still PR 7.
`synth_ice40` on the PE alone gives 238 LUT4, 48 DFFESR, 41 SB_CARRY, with no
`SB_MAC16` inferred: the 8x8 multiply became LUT logic. Sixteen PEs is ~3,800
LUTs, which is comfortable on an HX8K at 8 bits and likely does not fit at
`DATA_W=16`. The 3D-transform benchmark wants 16, so this is a constraint on the
array, noted in ADR-0001.

---

## 2026-11-11 — PR 3: continuous integration

Every PR into `dev`, `test` and `main` now runs the cocotb suite.

CI installs the same dated OSS CAD Suite release I run locally, cached between
runs, and sources the same `env.sh`. Ubuntu's packages would have been three
lines of YAML, but they lag: noble ships nextpnr 0.6 against my 0.11.1, with a
correspondingly old iverilog. A check running a different simulator than my
results tables answers a different question than a reader would assume.
[ADR-0003](decisions/ADR-0003-ci-toolchain.md) has the comparison, including why
I rejected a self-hosted runner: on a public repo it lets a fork's pull request
execute code on my laptop.

Synthesis is not a CI product. Resource and Fmax numbers are generated locally
and committed to `synth/reports/`, so the runner needs Icarus and nothing else.
That's what makes the 712 MB tarball affordable.

**The gate parses `results.xml` rather than checking `make`'s exit status.** A
suite that silently ran zero tests would pass an exit-status check. It fails on
any failure or on an empty run. Tested against three inputs before I trusted it:
a passing run, a run with an injected failure, and a file with no tests. My
first test appeared to fail on a passing suite — the `results.xml` on disk was
stale, left from a mutation run that had deliberately failed.

One thing I left unverified on purpose: whether the Linux `bin/` wrappers pin
`PYTHONHOME` like the macOS ones. The workflow prints the resolved interpreter
and `ICARUS_BIN_DIR` on every run so the first run would answer it.

---

## 2026-11-13 — PR 3 fix: the Linux loader

The first CI run failed. The question I'd left open came back clean:

```
PYTHONHOME=(unset)
cocotb-config -> .../systolic-array/.venv/bin/cocotb-config
numpy 2.5.4
```

It failed on something else:

```
libexec/vvp: error while loading shared libraries:
libvvp.so.1: cannot open shared object file
```

I'd taken a macOS fact and used it cross-platform. On macOS `libexec/vvp` names
its library as `@executable_path/../lib/libvvp.1.14.0.dylib`, resolving relative
to itself, which is why `ICARUS_BIN_DIR=libexec` works there. The Linux build
ships its own glibc and runs `libexec` binaries through its own dynamic loader:

```bash
exec .../lib/ld-linux-x86-64.so.2 --inhibit-cache --inhibit-rpath "" \
     --library-path .../lib .../libexec/vvp "$@"
```

Read off the Linux tarball by streaming the archive and stopping at the first
match, rather than downloading all 712 MB to inspect one 485-byte file.

So the wrappers do two jobs: the loader invocation, which I need, and the
`PYTHONHOME` export, which hides numpy. Bypassing `bin/` on day 1 escaped the
second and silently dropped the first, which costs nothing on macOS.

`LD_LIBRARY_PATH` was my first instinct and would have been wrong: it pairs the
system loader with the suite's bundled libc, which is what
`--inhibit-cache --inhibit-rpath` exists to prevent, and it might not have
failed loudly.

[`../tb/toolshim-linux/`](../tb/toolshim-linux/) is the suite's own invocation
with the `PYTHONHOME` export removed. `env.sh` selects per platform. Linux
`bin/iverilog` sets no `PYTHONHOME` at all, so only `vvp` needed the treatment;
CI compiled through raw `libexec/iverilog` by luck and the shim covers both.

Cold cache is ~20s on a runner, not the 2-4 minutes I estimated in ADR-0003.

---

## 2026-11-13 — PR 6: the 4x4 array

`rtl/systolic_4x4.sv`, a synthesizable wrapper, and the synthesis number that
decides the target part.

### Tile control

The array's cells work on different windows: PE(i,j) has real operands only for
t = i+j .. K-1+i+j, offsets running 0 to 6. A broadcast `clear` at t=0 would
zero PE(3,3) six cycles before its first product arrives.

Solved by zero-padding the feed instead of adding control: out-of-window
operands are zero, the product is zero, the accumulator is unchanged, so every
cell can run with `en` high for the whole tile. The array is sixteen cells and
wires, no counters, no per-cell start. [ADR-0004](decisions/ADR-0004-tile-control.md).

`clear` outranking `en` — chosen in PR 2 for tile boundaries — is what makes
t=0 correct: PE(0,0) already has its real first product then, and
`acc <= en ? prod : 0` with both asserted gives the product rather than zero.

A tile is K + 2*(N-1) cycles, so K+6. Fill and drain are in that number and
have to stay in it.

### The stall test was wrong, not the RTL

Wrote a stall test that held `clear` through the stall and watched an
accumulator go from -5590 to 0. `clear` is deliberately not gated by `en`, so
holding it zeroes the array — which makes `clear` a single-cycle pulse rather
than a mode. That is now a documented contract in ADR-0004 and in the wrapper
header, and the stall test checks it is survivable.

### Readout

Sixteen accumulators at ACC_W=32 is 512 bits, which places on nothing. But
readout logic inside the array sits in the middle of the module whose arithmetic
is being verified.

Split: `systolic_4x4` exposes the flat vector and `systolic_4x4_top` wraps it
with a shift-chain readout, one word per cycle, row-major.
[ADR-0005](decisions/ADR-0005-readout.md). The top is ~101 I/O at DATA_W=8 and
~165 at 16, inside an HX8K's ~206. `read_start` snapshots all sixteen on one
edge, so the array can stream the next tile while the previous result shifts
out.

### Synthesis, measured before the benchmarks

ADR-0001 left the 16-bit question to whichever ADR settled the target. Measured
it now rather than in PR 7, because a target that cannot hold the array is a
constraint on the benchmarks:

| Target | DATA_W=8 | DATA_W=16 | Hard multipliers |
|---|---|---|---|
| iCE40 | 3,782 LUT4 | 13,028 LUT4 | none inferred |
| ECP5 | 514 LUT4 | 515 LUT4 | 16 MULT18X18D |

iCE40 at 16 bits is 170% of an HX8K's 7,680 LUTs. ECP5 infers one MULT18X18D
per PE and 16-bit costs the same as 8-bit. Target is ECP5
([ADR-0006](decisions/ADR-0006-synthesis-target.md)).

The extrapolation in ADR-0001 held: 238 x 16 predicted 3,808 against 3,782
measured.

`nextpnr-ecp5` still has not run. Fmax is unmeasured, and sixteen DSP blocks
feeding a 32-bit accumulator is where the critical path will be.

### Verification

16 tests across three suites: 6 PE, 7 array, 3 wrapper.

The array has two oracles. `matmul_reference` is the maths; `ArrayModel` is a
cycle-accurate mesh composed from the already-verified `PEModel`, so a mismatch
against one and not the other says whether the fault is arithmetic or wiring.
`test_cycle_accurate_against_model` compares all sixteen accumulators on every
edge, because an end-of-tile check can pass while the wavefront is wrong in a
way that cancels.

Mutation-tested, six breaks, all caught: transposing the accumulator index,
swapping the west and north edges, removing the horizontal skew, removing the
vertical skew, pinning the north edge to column 0, and leaving the eastward
operand unconnected.

### CI

It was running `tb/pe` only, so the two new suites would not have been checked.
It now loops every directory under `tb/` with a Makefile and requires a
`results.xml` from each — a suite that never ran was otherwise
indistinguishable from one that passed. Tested against a passing set, a missing
suite, and an injected failure.

Also added `main` to the push triggers. It was absent, so a direct push to
`main` would have had no CI at all, which contradicted ADR-0003.

---

## 2026-11-13 — PR 7: the transform benchmark

The workload the array exists for. A 4x4 homogeneous transform over a point
cloud, four points per tile.

### Fixed point, measured rather than chosen

Three quantities with different ranges share one 16-bit word: rotation entries
(all <= 1), translation (metres), and coordinates (metres). One format for all
three costs 39 mm of error at an 8 m extent where two formats cost 0.66 mm, a
factor of 59, because a shared format spends its fraction on range the rotation
matrix never uses.

Matrix in Q1.14, points in Q7.8, translation carried through a power-of-two
scale on the homogeneous component: with `P[3] = w` and `M[:,3] = t/w`, the
product recovers `t` at the matrix's own resolution.
[ADR-0002](decisions/ADR-0002-fixed-point.md).

| Matrix / point | +/-8 m | +/-64 m |
|---|---|---|
| Q7.8 / Q7.8 | 39.0 mm | 310.7 mm |
| Q1.14 / Q7.8 | 3.1 mm | 4.9 mm |
| Q1.14 / Q4.11 | 0.66 mm | saturates |

### ACC_W=32 is not enough in general

Four full-scale 16-bit products sum to 2^32 — `-32768 * -32768` is 2^30 and
there are four terms — which does not fit a signed 32-bit accumulator. Inside
the transform's envelope the measured headroom is 29 bits of 31, so it is
sufficient *there*. That makes the envelope a constraint rather than a
recommendation:

    K * max|m_q| * max|p_q| < 2^31

I found this by writing the corner test and watching it fail against an
unbounded Python reference. The RTL was wrapping correctly; the reference was
not wrapping at all.

### Results

- Bit-exact against the integer reference over 64 points. No tolerance on that
  comparison: the RTL must equal the fixed-point answer exactly.
- Quantization error 4.54 mm max, 1.50 mm rms against a derived bound of
  28.2 mm, so the bound is conservative by about 6x. The bound is what gets
  quoted, because a measurement over one cloud is not a guarantee.
- 10 cycles per 4-point tile, **2.50 cycles/point**, fill and drain included,
  readout excluded.

### Mutation testing found a real gap

The benchmark's own data never reaches the signed corner: rotation entries
quantize to at most 2^14 and coordinates similarly, so `-32768 * -32768` never
occurs naturally. Truncating the product by one bit survived every realistic
test.

Driving the corner directly took working out. Four corner terms do **not**
discriminate: a 2*DATA_W-1 product wraps 2^30 to -2^30, four of those sum to
-2^32, and the accumulator wraps that back to 0 — the same answer the correct
version gives. The product wrap and the accumulator wrap cancel. One
contributing term leaves the sum at 2^30, which fits, so the truncation shows.
Only `-32768 * -32768` reaches 2^30 at all; `32767 * 32767` is 1073676289 and
stays inside a 31-bit product.

One mutation still survives and is provably a no-op here: at `DATA_W=16`,
`2*DATA_W` equals `ACC_W`, so `ACC_W'(prod)` leaves the bits untouched and the
product's signedness cannot matter. Sign extension exists only at narrower
widths, and `tb/pe` at `DATA_W=8` does catch it.

### Still outstanding

- The **working volume** is unconfirmed. Q7.8 is the conservative default. If
  the real volume is a room, Q4.11 is a 7x accuracy improvement for a one-line
  change.
- The **MCU baseline** is unmeasured. It needs the same transform in C on a
  Cortex-M4 (STM32F411RE) and a board to run it on. Cycles per point is the
  comparison that means something architecturally; wall-clock waits on Fmax.
- `nextpnr` still has not run, so Fmax is unmeasured.

---

## 2026-11-16: consolidation, v0.1

No RTL, no testbench changes, no new measurements. This entry is about getting
what already existed onto `main`, and making every number in the README trace
to something in the repo.

### Where the branches were

`dev` was 4 commits ahead of `main` and 2 behind, and `test` was 1 behind.

The 4 ahead were PRs 6 and 7, the array and the transform benchmark. They had
merged into `dev` and never been promoted. The 2 behind were the merge commits
from PRs 4 and 5. Those exist only on `test` and `main` because I promote with
merge commits, and they carry no content: diffing the branches showed nothing
on `main` that `dev` lacked.

So there was nothing to reconcile by hand. Being behind by merge commits is
what this flow looks like. It is not drift.

### A commit that missed its PR

`28ab73b`, the Cortex-M4 baseline correction, was pushed to
`feat/bench-transform` after PR 7 had already merged, so `dev` never received
it. PR 8 landed it.

I found it by listing what each feature branch had that `dev` did not. That is
now the first thing I check before a promotion.

### The synthesis numbers had no source in the repo

The README said `synth/` held scripts and committed reports. It held a
`.gitkeep`. The LUT and multiplier counts in the README, this log and ADR-0006
were figures I had typed in after running Yosys by hand.

PR 9 added `synth/run.sh` and the four `stat` reports it writes. Re-run on
Yosys 0.70+277, every figure matched what I had written down.

The README also said the design was synthesized with nextpnr. It has not been.
Fixed in the same PR.

### Where each README number comes from

| Number | Source |
|---|---|
| 2.50 cycles/point | `tb/transform`, `test_throughput`: 1024 points, 256 tiles x 10 cycles |
| 4.54 mm max, 1.50 mm rms | `tb/transform`, `test_quantization_error_is_inside_the_derived_bound`: 256 points, prints 4.541 and 1.498 |
| Bit-exact | `tb/transform`, `test_rtl_matches_fixed_point_reference_bit_for_bit`: 64 points, exact equality, no tolerance |
| iCE40 3,782 / 13,028 LUT4 | `synth/reports/ice40_dw8.txt`, `synth/reports/ice40_dw16.txt` |
| ECP5 514 / 515 LUT4, 16 MULT18X18D | `synth/reports/ecp5_dw8.txt`, `synth/reports/ecp5_dw16.txt` |

The cycle count is the feed schedule, 10 clock edges per tile, times the 256
tiles the test drives through the RTL. It is not read from a counter in the
design. `test_cycle_accurate_against_model` in `tb/array` is what checks that
the hardware follows that schedule edge by edge.

The error figures are one synthetic cloud at a +/-64 m extent. The number the
format guarantees is the 28.2 mm bound, not the 4.54 mm measurement.

21 tests across four suites, green in CI on every PR in this promotion.

### Still not measured

- The linear filter benchmark.
- The Cortex-M4 baseline.
- Fmax. `nextpnr` has not run.

None of these were measured for v0.1, and the README says "not yet measured" in
each place.

### v0.1

`v0.1` is the `main` commit this promotion produces: the PE, the 4x4 array, the
readout wrapper, the transform benchmark, the synthesis reports, and CI on the
cocotb suite. Simulation only.

---

## 2026-11-25 — the Cortex-M4 baseline

The comparison the README had been promising. Same fixed-point transform in C on
an STM32F411RE, measured with `DWT->CYCCNT`.

| | Cycles/point | Cycles/MAC |
|---|---|---|
| Naive C, rolled `k` | 202.0 | 12.63 |
| Optimised C, unrolled | 90.0 | 5.63 |
| Array, compute only | 2.50 | |
| Array, readout-bound steady state | 4.0 | |

36x against optimised C, 22x once readout is counted. Readout is 16 cycles
against a 10-cycle tile, so a pipelined array is readout-bound rather than
compute-bound — which makes 2.50 the wrong number to quote for end-to-end
throughput even though it is the right one for the arithmetic.

### Two measurements I threw away

The first run reported 220.8 cycles/point. The timed region was also building
the input tiles, with a multiply and a modulo per element, and a modulo on this
core is a division. 13.8 cycles per multiply-accumulate on a core whose `SMLABB`
is one cycle was the tell. Inputs are now built before timing, and a pass over
the same tiles with no transform is timed separately and subtracted.

That got it to 202.0, which is still 12.63 cycles per MAC. Disassembling showed
why, and it was not a bad compile: gcc does emit `SMLABB`, but the rolled `k`
loop makes each MAC pay two loads, a compare and a taken branch, and the M4 has
no branch predictor. Unrolling `k` and hoisting the point's components into
locals gives 90.0.

Both figures are in the report. Quoting only the naive one would have inflated
the array's advantage by 2.24x.

### The C is also a second implementation

Both variants agree with `golden/transform_ref.py` bit for bit over 32 tiles:
realistic data, the full-scale signed corners, the single-term 2^30 corner, and
random full-range tiles. `bench/mcu/crosscheck.py` runs it.

The Python model was trusted because it is short. Nothing checked it until now.

### Provenance

Not a CI figure — there is no board on the runner, so this is the one number in
the README that a workflow cannot regenerate.
[`bench/mcu/reports/f411re_hsi16.txt`](../bench/mcu/reports/f411re_hsi16.txt)
holds the raw results block, the part, the probe, the clock, the compiler
version and the flags. `cd bench/mcu && make flash read` reproduces it.

### Independence

`bench/mcu/` carries its own startup, linker script and Makefile. Nothing comes
from my STM32 project; using an STM32 as a measurement platform is not a
dependency on that repo.

### One thing that cost a flash attempt

`.results` needs `(NOLOAD)` in the linker script. Without it the section gets a
load address up in SRAM and `objcopy` pads the flat binary from `0x08000000` to
`0x2001F018` — a 402 MB `.bin`. Nothing initialises the section now, so `main`
clears the guard word before measuring.

---

## 2026-11-25 — nextpnr, and an Fmax

The last unmeasured number in the README. `systolic_4x4_top` placed and routed
on an LFE5U-25F, CABGA381.

| Speed grade | DATA_W=8 | DATA_W=16 |
|---|---|---|
| 6 | 87.56 MHz | 83.68 MHz |
| 7 | 96.00 MHz | 89.29 MHz |
| 8 | 112.99 MHz | 107.26 MHz |

`synth/pnr.sh` regenerates all six reports. It routes the wrapper, not the bare
array: 644 port bits places on nothing, so Fmax has only ever been a property of
the design with its readout.

### 16 bits costs 4.4%

Against 170% of an HX8K's LUTs on iCE40. The DSP block absorbs the width, which
is what ADR-0006 predicted when it picked ECP5 on cell counts alone.

### Pin-bound, not logic-bound

At DATA_W=16: 6.7% of the logic, 5.8% of the registers, 57% of the
multipliers — and **84.8% of the I/O**, 167 of 197. The fabric is nearly empty
and the package is nearly full.

That inverts what I expected to worry about. Fitting a larger array on this part
is not the constraint; getting data in and out of it is. ADR-0005's shift-chain
readout is the only reason this fits a package at all, and it was chosen for
verification reasons rather than this one.

### The critical path, and what I got wrong

11.951 ns, from a PE's accumulator through its `MULT18X18D` and back.

    logic      5.976 ns   50.0%
    routing    5.450 ns   45.6%
    clk-to-q   0.525 ns    4.4%

I had written that the carry chain into a 32-bit accumulator would be where the
path went. The multiplier is indeed the largest single term at 3.927 ns, but the
carry chain is only 0.923 ns over 13 steps, and routing is 45.6% — nearly all of
logic. Routing that heavy is a placement artifact rather than a property of the
design, so a floorplan or another seed may move it.

If Fmax ever needs to be higher: the product is combinational into the
accumulator, so registering it pipelines the term that dominates. That costs a
cycle of latency per PE and changes the skew the dataflow relies on, so it is
not free, and at 83.68 MHz it is not needed.

### Wall-clock, finally

Array at DATA_W=16, speed grade 6, against the M4 at the F411RE's maximum:

    Cortex-M4, 90 cycles/point @ 100 MHz     1.11 Mpoint/s
    array, readout-bound, 4.0 @ 83.68 MHz   20.9 Mpoint/s   18.8x
    array, compute only,  2.50 @ 83.68 MHz  33.5 Mpoint/s   30.1x

The array is clocked **slower** than the MCU, 83.68 against 100 MHz. The whole
advantage is work per cycle.

Two things that make 18.8x the honest figure rather than a floor. The MCU number
scales a cycle count measured at 16 MHz and zero flash wait states up to
100 MHz, where the F411 needs three and would lean on the ART accelerator to
hold 90 cycles/point — generous to the MCU. And nothing here has run on an
FPGA; these are post-route estimates.

---

## 2026-12-11: a constraint file, and how much of the Fmax is luck

Two loose ends from the nextpnr entry above, both now measured. ADR-0007.

### There was no constraint file

`synth/pnr.sh` passed no `--lpf` and no `--freq`, so nextpnr used its 12 MHz
default and the reports said so. The achieved figure was always a real
post-route result, but "constraint 12 MHz" beside an 83.68 MHz Fmax reads like
a router that stopped trying.

It did not. Same netlist, same default placement, DATA_W=16, speed grade 6:

    constraint  12 MHz    achieved 83.68 MHz
    constraint 100 MHz    achieved 83.68 MHz
    constraint 150 MHz    achieved 83.68 MHz

Identical to the hundredth of a MHz. So every number in the entry above stands
unchanged, and the question is answered rather than merely unasked.

`synth/ecp5_lfe5u25f.lpf` now constrains the clock to 100 MHz, which this
design misses at all three speed grades, so nothing is printed as meeting a
target that was not timed. It locates no pins. 167 pads and no board means
every `LOCATE` would be a ball name I made up, so nextpnr places them and
`--lpf-allow-unconstrained` is what lets it. Pad placement is therefore not
reproducible from the file, which is the honest cost of not owning a board.

### I was right that the placement was an artifact, and wrong about the default

I wrote above that heavy routing "is a placement artifact rather than a property
of the design, so a floorplan or another seed may move it." It does. Speed grade
6, 100 MHz constraint, varying only the seed:

    seed       DATA_W=8   DATA_W=16
    default       87.56       83.68
    0             92.14       89.89
    1             89.02       90.04
    2             81.49       90.00
    3             91.68       90.79

At DATA_W=16 the figure I have been quoting is the **lowest of the five**, with
the other four between 89.89 and 90.79, about 7 to 8% higher. The design places
around 84 to 91 MHz at this grade and the README quotes the bottom of it.

Two things I did not expect. The 8-bit configuration is far more
placement-sensitive than the 16-bit one, 81.49 to 92.14 against a 0.9 MHz
cluster, even though synthesis separates the two by a single LUT4. And passing
no `--seed` is not the same as passing `--seed 0`: 83.68 against 89.89. I had
assumed it was, so the reports now state which one they used.

I am keeping the default-placement figure. It is what the README, ADR-0006 and
the entry above already quote, it is what the script reproduces with no
arguments, and it is the conservative end. Quoting 90.79 because it was the best
of five seeds would be picking a number for being flattering.

The useful consequence is a noise floor: any later change that claims to improve
Fmax has to beat a 7 to 8% placement spread before the claim means anything.

### One invocation

`synth/run.sh` now runs both stages, synthesis cell counts and place and route,
and its header no longer says nextpnr has not run. `SKIP_PNR=1` gets the fast
path back. The two stages disagree on cell counts by design: 515 LUT4 plus 256
CCU2C of bare array against 1,622 TRELLIS_COMB of packed wrapper on a part.
ADR-0007 has the table and the three reasons.

Still nothing on hardware.

## 2026-12-13: does one depth frame make a mesh

`explore/mesh` is an open experiment, three Python scripts and a log. It asks
whether the Q1.14 / Q7.8 format from ADR-0002 is accurate enough to build a
triangle mesh from one depth frame, and what hardware the array would need
around it. The scene is a made-up room, so the true depth is known. No RTL
changed.

### The format is accurate enough

Worst coordinate error is 2.54 mm at 160x120, against a derived bound of
5.63 mm. The accumulator uses 25 of its 31 magnitude bits.

### What broke

Joining every neighboring point smeared the table, chair and ball into the wall
behind them. The mesh now skips a square whose depth jumps by more than 10% or
6 cm, whichever is larger. At 80x60 that dropped none of the 4,287 squares that
sit on one surface.

Noise broke the small objects. At 80x60 with 2% noise, 16.6% of good surface
turned into holes. A 3x3 median brought that to 3.5%, and raised the share of
real gaps wrongly joined from 6.0% to 25.1%.

### What I had to decide

The mesh comes before obstacle detection. Without a picture, a wrong obstacle
could be bad depth, bad points or a bad rule, and I could not tell which.

I started out leaning to 80x60 because it is a quarter of the drawing work. With
the median on and 2% noise, 47% of the table top survived at 80x60 and 88% at
160x120, so I now lean to 160x120. That stays a leaning until I know how fast the
display can draw about 37,000 triangles.

Averaging four frames also cut the noise. I left it out because it should smear
when anything moves, which I have not tested.

### Not covered

The noise levels are my assumptions, not sensor measurements. The points come
from `golden/transform_ref.py`, not the RTL. The median's hardware cost is an
estimate, not a synthesis result. Nothing here has run on an FPGA.

## 2026-12-21: the board arrives, and an LED blinks

A ULX3S v3.0.8 with an LFE5U-85F. This is the first time anything from this repo
has run on an FPGA. It is a blink, not the array.

### What I measured

`openFPGALoader -b ulx3s --detect` returns IDCODE `0x41113043`, model LFE5U-85.
I ran that before building anything, so a later failure would not leave me
guessing about the cable or the chip.

`boards/ulx3s/blink.sv` divides the 25 MHz clock to turn one LED on for a second
and off for a second. It built, loaded into SRAM without an error, and the LED
blinks. I checked that by eye and have not timed it.

    TRELLIS_FF       26 / 83640
    TRELLIS_COMB     51 / 83640
    Fmax estimate    225.17 MHz, against a 25 MHz clock

Tools are the pinned OSS CAD Suite: Yosys 0.70+277, nextpnr-0.11.1-83, ecppack
1.4-86, openFPGALoader 1.2.0.

### What I had to decide

The pins come from `ulx3s_v20.lpf` in the board maker's repo, which covers
v3.0.x. The blink has its own constraint file. `synth/ecp5_lfe5u25f.lpf` still
targets the 25F and still locates no pins, because the published Fmax was
measured against it.

`blink.sh --load` writes SRAM only, so a power cycle undoes whatever I load. The
flash still holds what the board shipped with.

`wifi_gpio0` is driven high. It is shared with the ESP32's boot-mode pin, and I
did not want the ESP32 in its bootloader while I am testing the FPGA.

### Not covered

The clock rate is unmeasured. A wrong clock would still blink, only faster or
slower. The Fmax is a nextpnr estimate at speed grade 6, which I assumed and did
not read off the chip. A throwaway simulation with a 10-cycle second gave 20 LED
edges, all 10 cycles apart; that testbench is not in the repo. The array has not
run on this board.

## 2026-12-21: bytes in and out of the board

The ULX3S now echoes serial bytes back to my Mac at 115,200 baud. The array will
take its operands and return its results over this link, so I tested it alone
first. The array is still not on the board.

`rtl/uart_rx.sv` and `rtl/uart_tx.sv` are the two halves.
`boards/ulx3s/uart_echo.sv` joins them with a 16-byte FIFO.

### What I measured

`boards/ulx3s/uart_echo_check.py` sends bytes from the Mac and compares what
comes back.

    before loading the design       0 of 256 back
    all 256 byte values, 3 runs     all correct
    8,000 random bytes, 3 runs      all correct, 0.70 s each
    60,000 random bytes             59,949 back, first error at byte 14,222

The clock is 25.000 MHz, which the blink entry left open. In a long burst the
board transmits without gaps, so the reply rate gives the clock: 11,520.8 bytes
per second, times 10 bits, times 217 clocks per bit. Three runs agreed. The
reference is the Mac's own clock.

The design uses 70 flip-flops and 241 TRELLIS_COMB of the 83,640 each on the
part. nextpnr estimates 206.83 MHz against the 25 MHz it needs.

### What broke

The transmitter wasted one clock between bytes. That is 1 in 2,171, too small to
fail a short test and enough to fall behind in a long one. It now accepts the
next byte in the last cycle of the stop bit.

One planted bug got through. I broke the design 14 ways to check the suite, and
nothing noticed when a full FIFO overwrote bytes that were already waiting. The
overrun test now checks that what comes back is in order. My first version of
that test failed on the correct design too, which I only saw because I ran the
unmodified design next to the broken ones. All 14 are now caught.

### What I had to decide

Long bursts lose bytes and I left that alone. The Mac's side runs about 0.1%
faster than the board's reply, so the FIFO fills in the end. A deeper FIFO only
moves the point where it happens. The array works in tiles, so the host can send
a tile, wait for the result and send the next.

A dropped byte or a bad stop bit turns on a second LED and leaves it on, so a
lost byte is not silent.

The receiver tolerates a sender 2% off in either direction. That is what the
suite tests, not the limit.

### Not covered

One board, one cable, one baud rate. There is no checksum, so a corrupted bit
would reach the design as a valid byte. The board check has to be run by hand,
because CI has no board. The script that measured the clock is not in the repo.

## 2026-12-21: the array runs on the board

The 4x4 array is on the ULX3S. My Mac sends a matrix and four points over the
serial link, the FPGA multiplies them, and every result matched the golden model
bit for bit.

`rtl/tile_host.sv` runs one tile at a time: collect the operands, feed them in
skewed, wait for the accumulators, read out sixteen words, send them back.
`boards/ulx3s/array_uart.sv` connects it to the UART from the last entry.

### What I measured

`boards/ulx3s/array_check.py` runs tiles on the board and compares each one with
`golden/array_model.py`.

    before loading the design       fails, the echo design was still loaded
    1,000 random tiles              all bit-exact, 83 tiles/s
    300 tiles, sent 3 at a time     all bit-exact, 125 tiles/s
    256 points, rotated and moved   bit-exact, worst error 2.65 mm
    a request with one bit flipped  refused

The random operands cover the whole int16 range. The 2.65 mm is quantization
error against floating point, for points within 8 m. The derived bound for that
pose is 9.37 mm.

    MULT18X18D       16 / 156
    DP16KD            1 / 208
    TRELLIS_FF     2058 / 83640
    TRELLIS_COMB   2895 / 83640
    Fmax estimate  55.79 MHz, against a 25 MHz clock

### What broke

Nothing failed on the board. The gap was in a test. The wrapper has no guard on
`read_start`, so a tile that starts during a readout can corrupt it. My test sent
six requests back to back to prove that could not happen, and it passed. Then I
planted a bug that abandons a readout when another request is waiting, and it
still passed: at equal baud rates no request was ever waiting at that moment. The
test now sends eight requests from a sender 3% fast and counts the overlaps.

I planted 22 bugs in all. The suite catches 20. The other two restart a readout
in a way that still ends with the right sixteen words, so there is nothing for it
to catch.

The wrapper had only ever been tested at 8 bits, and the board uses 16. `tb/top16`
runs the same test file at 16.

### What I had to decide

One state machine does everything in turn, so the next tile cannot start until
the last reply has been sent. That gives up the overlap the wrapper allows
(ADR-0005). The serial link takes milliseconds per tile, so the overlap would
gain nothing here.

Each request and reply carries a one-byte sum. The echo had no check at all. A
sum catches any single flipped bit but not every pair of them.

If a request stops partway, the board drops it after 100 ms without a byte.
Otherwise one lost byte would shift every request after it.

### Not covered

The speed of the array on the board. 83 and 125 tiles/s measure the serial link.
The 10 cycles per tile is still a simulation figure. The Fmax is a nextpnr
estimate, and I have only run the design at 25 MHz. One board, one session, and
CI has no board, so the check is run by hand.

## 2026-12-21: a real lidar frame through the FPGA

I sent one real lidar frame through the array on the ULX3S and built a mesh from
what came back. All 19,200 points matched the reference bit for bit.

The frame is a bathroom from Apple's ARKitScenes, recorded with an iPad Pro's
lidar and cut down from 256x192 to 160x120. The Mac turns depth into points, the
board does the 4x4 transform, and the Mac draws the mesh. The code and pictures
are in [`explore/mesh`](../explore/mesh/README.md).

### What I measured

    points that differ from the reference    0 of 19,200
    largest rounding error, Q5.10            0.73 mm
    triangles in the mesh                    36,750
    time for the frame                       38.5 s

Before using the board I compared the lidar with a laser scanner over 115 frames.
The median error is 17 mm and 90% of readings are within 34 mm.

### What broke

The walls came out rippled. I expected sensor noise, and it was my number format.
Q7.8 stores a point in 3.9 mm steps, which tilts the triangles by a median of 8.0
degrees at this grid size. Q5.10 brings that to 1.8. The made-up room did not show
me this, because I was looking at position error, and 2.75 mm looked fine.

My first count of missed edges was wrong. It said the lidar mesh joined 78.5% of
the gaps the laser scanner sees, but it counted an edge one cell out of place as
missed. Allowing one cell gives 57.8% at 256x192 and 47.5% at 160x120.

### What I had to decide

Points move to Q5.10 for room-sized scenes. They reach 32 m instead of 128 m, and
the RTL does not change. ADR-0002 and the published benchmark stay at Q7.8, where
the cloud extends to 64 m.

The scan is not in the repo. It is Apple's data, so git ignores it and the README
says where to get it.

### Not covered

One frame of one room. Apple processes this depth before saving it, so a bare
sensor may be noisier. The lidar reads about 16 mm short and I do not know why.
The 38.5 s is the serial link, not the array, whose speed on the board is still
unmeasured.

## 2026-12-21: many lidar frames into one room

I joined 69 frames of the same scan into one mesh of the bathroom, on my Mac. The
FPGA was not involved. The script is `explore/mesh/lidar_room.py`.

### What I measured

The distance between the same surface seen in two frames more than 5 s apart, on
frames the fit never used. Medians:

    nearest recorded position      14.8 mm
    blended to the frame's time    12.5 mm
    drift corrected                 5.3 mm

The fit is not told which way is up, so I checked that separately. The floor went
from 1.6 degrees off level to 0.2, and the two walls I measured from 0.7 and 0.8
degrees off upright to 0.0 and 0.3. That check is not in the repo.

### What broke

The recorded positions drift. When the sensor came back to a wall, the wall
appeared a second time.

My first mesh had false surfaces wherever measured space met unmeasured space. Only
58% of its area faced the sensor, which gave it away. A triangle now needs every
corner of its grid cell to have been measured, and the figure is 95%.

I first held frame one still while correcting the rest. That tipped the whole room,
and the walls went from under 1 degree off upright to 1.4. I now shift the result back
to the average recorded position.

Two of the 71 frames had no trusted depth, one of them from the sensor starting up.
The first one crashed the script. It now skips frames like that.

### What I had to decide

I fitted on every other frame and measured on the rest. Checking the fit on its own
frames would have told me little.

Averaging into a 2 cm grid smooths out noise and also anything smaller than the grid.

### Not covered

One small room. The correction uses the whole scan at once, so it does not work yet on
frames as they arrive. I have not compared the finished room with the laser scanner, or
checked what the mirror and window do to it. There are holes where the lidar never saw,
and where I dropped uncertain readings. Sending all 69 frames through the board would
take about 45 minutes at the speed of the current serial link.

## 2026-12-21: a faster serial link, and the whole room through the FPGA

The link to the board runs at 1M baud instead of 115,200. A lidar frame takes 3.2 s
instead of 38.5. That made it practical to send all 69 frames of the room, and every
point came back right.

### What I measured

Tiles per second on the board, every result bit-exact:

                               115,200 baud    1M baud
    one at a time                        83        499
    3 at once, then wait                125          -
    always 3 in flight                  174      1,480
    always 4 in flight                    -      1,511

A reply is 66 bytes, so the most the wire can carry is 175 tiles/s at 115,200 and 1,515
at 1M. Both are now nearly full.

The room, through `explore/mesh/lidar_room_fpga.py`:

    points that differ from the reference    0 of 1,324,800
    largest rounding error, Q5.10            0.89 mm
    time on the link                         223 s for 69 frames
    triangles, Mac against FPGA              73,646 and 73,610
    distance between the two surfaces        0.06 mm median, 99% within 1.12 mm
                                             (mostly my comparison, see 2026-12-22)

### What broke

Nothing on the board. Two things were worse than they needed to be.

My script sent three tiles, then waited for all three replies before sending more. The
wire sat idle for part of every round. Keeping three in flight gave 174 tiles/s instead
of 125 with no change to the FPGA.

The tile tests ran at 2.5M baud, because simulating 115,200 took too long. So they never
tested the rate I loaded. At 1M they are quick enough to run at the real rate, and now do.

### What I had to decide

1M baud, because it is exactly 25 clocks per bit at 25 MHz. The USB chip goes up to 3M,
but 2M and 3M come to 12.5 and 8.33 clocks. Rounding those puts the bit time about 4%
off, so they need a different clock first.

Four tiles in flight. The board answers one while up to three wait, which is 198 of the
256 bytes it can queue. More would risk dropping bytes.

The board only does the 4x4 transform. The Mac corrects the drift and builds the mesh.

### Not covered

The speed of the array, which the link still hides. Live use: the lidar recorded 60
frames a second and one takes 3.2 s to send. The scripts set 1M baud in a way that only
works on macOS. This is the same one room, at 160x120 and not the full 256x192.

## 2026-12-21: checking the room against the laser scanner

I had only shown that the lidar frames agree with each other. Against a laser scanner the
room has the right shape and is about 2% too small. This ran on my Mac, in
`explore/mesh/lidar_room_check.py`.

### What I measured

The laser saw the basin end and the shower end. I laid my room on each as one rigid piece.
Median distance to the laser surface, and best-fit size:

                                    basin end          shower end
    recorded positions              4.2 mm  -1.4%      7.1 mm  -1.3%
    drift corrected                 4.7 mm  -1.8%      7.9 mm  -1.6%
    and the lidar offset removed    3.2 mm  -0.5%      6.8 mm  -1.1%

Correcting the drift made the frames agree and the match to the laser slightly worse. The
lidar reads 15 mm short at one end and 21 mm at the other, which pulls the walls in. The
last row corrects each end with the offset measured at the other.

### What broke

My first version compared the room with one corner of it. I had kept only the largest
connected piece of the laser surface, so just 19% of my room had anything to compare with.
That low share is what gave it away.

Then I tried to tie the two ends together through small overlaps. The answers ranged from
11 to 230 mm depending on which overlaps I used, because nearly all of them are flat floor.
I dropped that and treat the ends separately. That trial is not in the repo.

### Not covered

The overall length and width, because nothing ties the two ends together. Most of the
surface: the laser covers 16% of my room at one end and 21% at the other. The rest of the
shrinkage, which I can't explain yet. The room in the repo does not have the offset removed.

## 2026-12-21: the array's real speed

At 83.33 MHz the array transforms 20.8 million points per second on the board, with
every result checked and none wrong. Until now that figure came from simulated cycle
counts and nextpnr's clock estimate. The serial link was far too slow to show it.

`rtl/array_timer.sv` keeps 64 tiles and their correct products in block RAM and runs
them in a loop. It checks what comes out and counts clocks. The Mac sends the tiles
once and reads four counts back.

### What I measured

    clocks per tile, every tile read out      16.00
    clocks per tile, compute only             10.00
    points per second at 83.33 MHz            20.8 million, 33.3 million compute only
    25 to 168.75 MHz, 12 clocks               0 wrong, 106.7 million words at each
    175 MHz                                   2,033 wrong

nextpnr estimates 83.50 MHz for every one of these builds, and the slowest path is
inside the array. So this chip ran at about twice the estimate.

The array clock is measured against the board's 25 MHz crystal. I also timed one long
run on the Mac at each clock that passed, and that agreed to about 0.1%. With one wrong answer planted
in the stored products, 1,000 passes reported it exactly 1,000 times.

    MULT18X18D       16 / 156
    DP16KD            6 / 208
    TRELLIS_FF     2400 / 83640
    TRELLIS_COMB   2358 / 83640

### What broke

My first compute-only mode checked every other tile and swapped which ones on each
pass. At one of those swaps two checked tiles sat next to each other, 10 clocks apart,
and a readout takes 16. The second cut the first one short. Simulation showed 90 words
where I expected 96. It now checks every third tile, which leaves 30 clocks and still
covers all 64 in three passes.

I planted 14 bugs in the timer. The first version of the suite missed one, a reference
count that was not reset between runs. It now catches all 14.

### What I had to decide

The FPGA checks the results, not the Mac. Sending them back would put the link in the
way again.

The published clock stays at nextpnr's estimate. 168.75 MHz is what one chip managed on
a desk, and the estimate has to cover heat, low voltage and slower parts.

The array has its own clock and the link stays at 25 MHz. A fast array clock then cannot
break the link, so when results go wrong I still get to read the count.

### Not covered

Heat, voltage, long runs and other boards: each clock ran for a few seconds. The
stored tiles are random, so a rarer pattern could fail at a lower clock than 175 MHz.
The tiles come from block RAM, so this is the array's own rate and not that of a system
that has to bring points in from a sensor.

## 2026-12-22: the FPGA starts from raw depth

The board now turns lidar distances into points in the room. Before, the Mac worked out
each point and the board only moved it into place. All 1,324,800 points of the 69 frames
match the reference bit for bit, and a frame takes 1.17 s instead of 3.2 s.

`rtl/depth_points.sv` does the arithmetic: two multiplies per point, then the array.
`rtl/depth_host.sv` handles the messages. The Mac sends the lens slopes and the pose once
per frame, then one row of distances at a time.

### What I measured

    points on the board                      1,324,800, all bit-exact
    time on the link                         81 s for 69 frames, 1.17 s each
    largest error against floating point     0.62 mm
    room against the floating-point one      0.02 mm median, 99% within 0.13 mm
    random frames with missing readings      96,000 points, all bit-exact, 10,477 marked

    MULT18X18D       14 / 156
    DP16KD            3 / 208
    TRELLIS_FF     1884 / 83640
    TRELLIS_COMB   2959 / 83640
    Fmax           59.7 MHz estimated, running at 25

In simulation four points take 60 clocks, and 24 of those are sending bytes. That puts a
frame at about 12 ms without the link. I have not measured that on the board.

### What broke

The room comparison. Points with a smaller error gave a room that looked further from the
floating-point one, 2.13 mm against 1.12. Each room's grid starts at a corner worked out
from its own points, so the two grids sat a fraction of a millimetre apart. Moving the
grid 0.25 mm with identical points gave 2.47 mm. With one grid for both rooms the new
format gives 0.13 mm and the old one 0.25 mm. So the 1.12 mm in my 2026-12-21 entry was
mostly the comparison, and it made the FPGA look worse than it is.

The tests passed first time, so I planted 25 bugs. They missed two. Both were limits off
by one, because no test reached exactly 32,768. I added tests at those values and four
similar bugs, and all 29 are now caught.

### What I had to decide

Half-millimetre steps. The lidar reports whole millimetres, so a shift is enough. The
reach is 16.4 m. Quarter steps are more accurate but stop at 8.2 m.

A missing reading comes back as -32768 in all three coordinates. The sensor sends a zero,
and without a marker that becomes a point at the sensor's own position.

One row at a time. A reply is three times the size of its request, so a whole frame sent
at once would overflow the board's queue.

A new lens or pose makes the old one unusable until its checksum passes. Half of a new
pose would give points that look plausible and are wrong.

### Not covered

A real sensor. The distances come from a file, already processed by Apple, and this scan
has no missing readings. The link is still far from live. The poses are worked out on the
Mac from the whole scan.

## 2026-12-23: sending only what changed

No RTL. The link is what keeps the room from being live: a frame of points is 115 KB, and at 10
frames a second there is room for 10. I simulated an FPGA that remembers what it has
sent and stays quiet about it, on 354 frames of the real scan. It fits, at 9.1 KB a frame. The
tables are findings 13 and 14 in [`explore/mesh`](../explore/mesh/README.md).

### What I measured

All simulated on the Mac.

    everything, bitmap and depth             34.0 KB a frame
    first rule                                9.7 KB, 93.2% of the room there
    final rule, nothing moving                9.1 KB, 94.1% of the room there
    old box left after it moves               1.1% and 5.8%, was 38.3% and 37.9%
    new box there                            81.1% and 94.5%
    latest the link runs                      2.7 s

### What broke

Skipping points was not enough. I built the room for six rules that fitted as coordinates, and the
best kept 53%. Sending 2 bytes of depth instead of 6 of coordinates is what made it fit.

I expected counting points per cube to beat counting frames, because a cube at the edge of the view
uses up a frame on a few points. It was worse at the same traffic. At 9.2 to 9.3 KB it kept about 82%
of the room, against 88% at 8.9 KB for counting frames. I dropped it, so it is not in the script.

My first moving-box rule failed twice. The sender stopped looking through a cube before the
receiver was convinced, so up to a third of the old box stayed. Then the receiver threw away a
reading while making up its mind, and was left with two where it needs three. In one direction only
10.4% of the new box showed up. Now it holds those readings and keeps them.

### What I had to decide

2 cm cubes, sent in 3 frames. 5 cm cubes with 5 frames need less traffic, and their 324 KB is less
than the chip's 468 KB of block RAM, but they keep 88% of the room instead of 93%.

The receiver does some of the point arithmetic again. The FPGA still has to work out every point to
know which cube it is in.

### Not covered

The FPGA: the cube memory needs the board's external memory, which I have not used yet. Live drift,
which adds traffic. Something that keeps moving. Sending lost rows again. The 2.7 s is too late
for warning about an obstacle, so that would have to be decided on the FPGA and sent first.

## 2026-12-25: external memory, and only what changed on the FPGA

The board's 32 MB memory works at 50 MHz, and the change-only rule now runs on the FPGA with
its record of the room in there. Over 354 real frames all 6,796,800 decisions match the
reference. An answer is 9.1 KB a frame, and the FPGA needs 34 ms for a frame, 49 at worst.

This is one entry for both. The figures, what broke and the flags for the next stages are in
[`STAGES.md`](STAGES.md), next to the earlier designs.
