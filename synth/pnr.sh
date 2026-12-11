#!/usr/bin/env bash
# nextpnr place-and-route for systolic_4x4_top on ECP5 LFE5U-25F (ADR-0006).
# Writes one report per width and speed grade into synth/reports/, plus a seed
# sweep that says how much of the headline figure is placement luck (ADR-0007).
#
# This routes `systolic_4x4_top`, not `systolic_4x4`. The bare array exposes all
# sixteen accumulators flat — 644 port bits — and places on nothing. The wrapper
# adds the shift-chain readout that makes the design fit a package (ADR-0005),
# so it is the only thing an Fmax can be quoted for.
#
# Unlike synth/run.sh this is placed, routed and timed, so these numbers are
# real Fmax rather than cell counts.
#
# Timing is reported against synth/ecp5_lfe5u25f.lpf, which constrains the clock
# and nothing else. --lpf-allow-unconstrained lets nextpnr place the 167 pads
# itself; see the comments in that file for why none of them are pinned here.
#
#   source env.sh && bash synth/pnr.sh

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

DEVICE=${DEVICE:---25k}
DEVICE_NAME=${DEVICE_NAME:-LFE5U-25F}
PACKAGE=${PACKAGE:-CABGA381}
LPF=${LPF:-synth/ecp5_lfe5u25f.lpf}
WIDTHS=${WIDTHS:-"8 16"}
SPEEDS=${SPEEDS:-"6 7 8"}
# Seeds for the variance sweep. "default" means no --seed argument at all,
# which is what the per-grade reports use and is measurably NOT the same
# placement as --seed 0. It is first here deliberately: it is the figure the
# README and ADR-0006 quote.
SWEEP_SEEDS=${SWEEP_SEEDS:-"default 0 1 2 3"}
SWEEP_SPEED=${SWEEP_SPEED:-6}

mkdir -p synth/build synth/reports

# Read the achieved Fmax out of a nextpnr --report JSON.
fmax_of() {
  python3 -c "import json,sys;print(f\"{list(json.load(open(sys.argv[1]))['fmax'].values())[0]['achieved']:.2f}\")" "$1"
}

# Place and route one configuration. $1 width, $2 speed, $3 seed, $4 report json.
# A seed of "default" passes no --seed, which is nextpnr's own initial state and
# gives a different placement from --seed 0.
route() {
  local width=$1 speed=$2 seed=$3 out=$4
  local seed_arg=()
  [ "$seed" = "default" ] || seed_arg=(--seed "$seed")
  nextpnr-ecp5 "$DEVICE" --package "$PACKAGE" --speed "$speed" \
    --json "synth/build/top_dw${width}.json" \
    --lpf "$LPF" --lpf-allow-unconstrained \
    "${seed_arg[@]+"${seed_arg[@]}"}" \
    --report "$out" \
    --timing-allow-fail \
    > "synth/build/$(basename "${out%.json}").log" 2>&1
}

for width in $WIDTHS; do
  json="synth/build/top_dw${width}.json"
  # -defer so chparam lands before elaboration; the top's default is DATA_W=8.
  yosys -q -l "synth/build/top_dw${width}_synth.log" -p "
    read_verilog -sv -defer rtl/pe.sv rtl/systolic_4x4.sv rtl/systolic_4x4_top.sv
    chparam -set DATA_W ${width} -set ACC_W 32 systolic_4x4_top
    synth_ecp5 -top systolic_4x4_top -json ${json}
  "

  for speed in $SPEEDS; do
    name="pnr_ecp5_dw${width}_s${speed}"
    route "$width" "$speed" default "synth/reports/${name}.json"

    python3 - "synth/reports/${name}.json" "$width" "$speed" "$DEVICE_NAME" "$PACKAGE" "$LPF" \
      > "synth/reports/${name}.txt" <<'PY'
import json, sys
path, width, speed, device_name, package, lpf = sys.argv[1:7]
d = json.load(open(path))
fmax = list(d["fmax"].values())[0]
u = d["utilization"]
cp = d["critical_paths"][0]["path"]

print("nextpnr-ecp5 place-and-route report")
print("===================================")
print(f"top        systolic_4x4_top")
print(f"DATA_W     {width}   ACC_W 32")
print(f"device     {device_name}  package {package}  speed grade {speed}")
print(f"constraint {fmax['constraint']:.0f} MHz   ({lpf})")
print(f"seed       nextpnr default, no --seed passed")
print(f"           (--seed 0 is a different placement; see pnr_ecp5_seed_sweep.txt)")
print()
print(f"Fmax       {fmax['achieved']:.2f} MHz")
print()
print("Utilisation")
print("-----------")
for k, v in u.items():
    if isinstance(v, dict) and v.get("used"):
        print(f"  {k:<16}{v['used']:>6} / {v['available']:<7}{100*v['used']/v['available']:5.1f}%")
print()
total = sum(s.get("delay", 0) for s in cp)
agg = {}
for s in cp:
    agg[s.get("type", "?")] = agg.get(s.get("type", "?"), 0) + s.get("delay", 0)
print("Critical path")
print("-------------")
print(f"  total {total:.3f} ns over {len(cp)} segments")
for k, v in sorted(agg.items(), key=lambda kv: -kv[1]):
    print(f"  {k:<10}{v:>8.3f} ns{100*v/total:>7.1f}%")
print()
worst = sorted(cp, key=lambda s: -s.get("delay", 0))[:4]
print("  largest segments:")
for s in worst:
    to = s.get("to")
    name = to.get("cell") if isinstance(to, dict) else (to or "")
    print(f"    {s.get('type'):<9}{s.get('delay'):>7.3f} ns  {str(name)[:58]}")
PY
    printf '%-26s %s MHz\n' "$name" "$(fmax_of "synth/reports/${name}.json")"
  done
done

# Seed sweep. The per-grade reports all use nextpnr's default placement; this
# measures how much that choice is worth, which ADR-0006 guessed at and
# ADR-0007 records.
sweep="synth/reports/pnr_ecp5_seed_sweep.txt"
{
  echo "nextpnr-ecp5 placement seed sweep"
  echo "================================="
  echo "top        systolic_4x4_top"
  echo "device     ${DEVICE_NAME}  package ${PACKAGE}  speed grade ${SWEEP_SPEED}"
  echo "constraint 100 MHz   (${LPF})"
  echo
  echo "Fmax by placement seed, MHz"
  echo "---------------------------"
  printf '  %-8s' "seed"
  for width in $WIDTHS; do printf '%12s' "DATA_W=${width}"; done
  echo
} > "$sweep"

for seed in $SWEEP_SEEDS; do
  printf '  %-8s' "$seed" >> "$sweep"
  for width in $WIDTHS; do
    out="synth/build/sweep_dw${width}_s${SWEEP_SPEED}_seed${seed}.json"
    route "$width" "$SWEEP_SPEED" "$seed" "$out"
    printf '%12s' "$(fmax_of "$out")" >> "$sweep"
  done
  echo >> "$sweep"
  echo "seed sweep: seed ${seed} done"
done

{
  echo
  echo "The \"default\" row is what the per-grade reports and the README quote."
  echo "It is not the best of these and it is not an average. Note that it is"
  echo "also not the same as seed 0: passing no --seed and passing --seed 0 are"
  echo "different placements."
  echo
  echo "The spread is placement variance on one netlist and one constraint:"
  echo "same design, same device, same timing target, different placement."
  echo "Nothing here has run on hardware."
} >> "$sweep"

echo "seed sweep: ${sweep}"
