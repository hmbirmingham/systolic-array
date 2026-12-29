#!/usr/bin/env bash
# Builds change_uart.sv for the ULX3S 85F at 50 MHz.
# With --load, also writes it to the FPGA's own SRAM, which is lost at power-off.
# This script never writes the flash.
#
#   bash boards/ulx3s/change_uart.sh [--load]

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export PATH="${OSS_CAD_SUITE:-$HOME/oss-cad-suite}/bin:$PATH"

out="synth/build/change_uart"
mkdir -p synth/build

ecppll -i 25 -o 50 --clkin_name clkin --clkout0_name clkout -f "$out.pll.v" > "$out.pll.log"
yosys -q -l "$out.yosys.log" -p "
  read_verilog -sv rtl/pe.sv rtl/systolic_4x4.sv rtl/systolic_4x4_top.sv rtl/depth_points.sv
  read_verilog -sv rtl/uart_rx.sv rtl/uart_tx.sv rtl/byte_fifo.sv rtl/sdram.sv
  read_verilog -sv rtl/change_points.sv rtl/change_host.sv boards/ulx3s/change_uart.sv $out.pll.v
  synth_ecp5 -top change_uart -json $out.json"
nextpnr-ecp5 --85k --package CABGA381 --speed 6 -q -l "$out.pnr.log" \
  --json "$out.json" --lpf boards/ulx3s/sdram_test.lpf --textcfg "$out.config"
ecppack --compress "$out.config" "$out.bit"
echo "built $out.bit"
grep "Max frequency" "$out.pnr.log" | tail -1
grep -E "^Info:\s+(DP16KD|MULT18X18D|TRELLIS_COMB|TRELLIS_FF|TRELLIS_RAMW):" "$out.pnr.log"

if [ "${1:-}" = "--load" ]; then
  openFPGALoader -b ulx3s --write-sram "$out.bit"
fi
