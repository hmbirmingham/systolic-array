#!/usr/bin/env bash
# Builds array_speed.sv for the ULX3S 85F with the array clocked at MHZ. With --load,
# also writes it to the FPGA's SRAM, which is lost at power-off. This script never
# writes the flash.
#
#   bash boards/ulx3s/array_speed.sh MHZ [--load]
#
# It builds even when nextpnr says the clock is too fast. Finding out whether that
# estimate is right is the point.

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export PATH="${OSS_CAD_SUITE:-$HOME/oss-cad-suite}/bin:$PATH"

mhz="${1:?usage: array_speed.sh MHZ [--load]}"
out="synth/build/array_speed_$mhz"
mkdir -p synth/build

ecppll -i 25 -o "$mhz" --clkin_name clkin --clkout0_name clkout -f "$out.pll.v" > "$out.pll.log"
yosys -q -l "$out.yosys.log" -p "
  read_verilog -sv rtl/pe.sv rtl/systolic_4x4.sv rtl/systolic_4x4_top.sv
  read_verilog -sv rtl/uart_rx.sv rtl/uart_tx.sv rtl/array_timer.sv
  read_verilog -sv boards/ulx3s/array_speed.sv $out.pll.v
  synth_ecp5 -top array_speed -json $out.json"
nextpnr-ecp5 --85k --package CABGA381 --speed 6 -q -l "$out.pnr.log" --timing-allow-fail \
  --json "$out.json" --lpf boards/ulx3s/uart_echo.lpf --textcfg "$out.config"
ecppack --compress "$out.config" "$out.bit"
echo "built $out.bit"
grep "clkout0 frequency" "$out.pll.log"
grep "Max frequency" "$out.pnr.log" | tail -2

if [ "${2:-}" = "--load" ]; then
  openFPGALoader -b ulx3s --write-sram "$out.bit"
fi
