#!/usr/bin/env bash
# Regenerates every committed report in synth/reports/.
#
# Two stages, because they answer different questions:
#
#   1. Yosys cell counts for systolic_4x4 on iCE40 and ECP5, at DATA_W=8 and 16
#      with ACC_W=32. Synthesis only: not placed, not routed, not timed, and no
#      Fmax. These are the four ice40_*/ecp5_* reports and the figures ADR-0006
#      decided the target on.
#
#   2. synth/pnr.sh, which places, routes and times systolic_4x4_top on an ECP5
#      LFE5U-25F and does produce an Fmax (ADR-0006 amendment, ADR-0007).
#
# The two disagree on cell counts and are meant to. Stage 1 counts cells in the
# bare array; stage 2 reports post-route utilisation of the array plus its
# readout wrapper on a specific part. Neither number replaces the other.
#
#   source env.sh && bash synth/run.sh
#
# SKIP_PNR=1 runs stage 1 only, which takes seconds rather than minutes.

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

mkdir -p synth/build synth/reports

for target in ice40 ecp5; do
  for width in 8 16; do
    name="${target}_dw${width}"
    # -defer so chparam lands before elaboration; the array's default is DATA_W=8.
    yosys -q -l "synth/build/${name}.log" -p "
      read_verilog -sv -defer rtl/pe.sv rtl/systolic_4x4.sv
      chparam -set DATA_W ${width} -set ACC_W 32 systolic_4x4
      synth_${target} -top systolic_4x4
      tee -o synth/reports/${name}.txt stat
    "
    echo "${name}: synth/reports/${name}.txt"
  done
done

if [ "${SKIP_PNR:-0}" = "1" ]; then
  echo "SKIP_PNR=1 set; skipping place-and-route. Fmax reports not regenerated."
else
  echo
  echo "--- place-and-route (synth/pnr.sh) ---"
  bash "$(dirname "${BASH_SOURCE[0]}")/pnr.sh"
fi
