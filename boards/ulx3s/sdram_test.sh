#!/usr/bin/env bash
# Builds sdram_test.sv for the ULX3S 85F with the memory clocked at MHZ, 100 at most.
# With --load, also writes it to the FPGA's own SRAM, which is lost at power-off.
# This script never writes the flash.
#
#   bash boards/ulx3s/sdram_test.sh MHZ [--load]

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export PATH="${OSS_CAD_SUITE:-$HOME/oss-cad-suite}/bin:$PATH"

mhz="${1:?usage: sdram_test.sh MHZ [--load]}"
out="synth/build/sdram_test_$mhz"
mkdir -p synth/build

ecppll -i 25 -o "$mhz" --clkin_name clkin --clkout0_name clkout -f "$out.pll.v" > "$out.pll.log"
yosys -q -l "$out.yosys.log" -p "
  read_verilog -sv rtl/uart_rx.sv rtl/uart_tx.sv rtl/sdram.sv rtl/sdram_check.sv
  read_verilog -sv boards/ulx3s/sdram_test.sv $out.pll.v
  chparam -set CLK_MHZ $mhz sdram_test
  synth_ecp5 -top sdram_test -json $out.json"
nextpnr-ecp5 --85k --package CABGA381 --speed 6 -q -l "$out.pnr.log" \
  --json "$out.json" --lpf boards/ulx3s/sdram_test.lpf --textcfg "$out.config"
ecppack --compress "$out.config" "$out.bit"
echo "built $out.bit"
grep "clkout0 frequency" "$out.pll.log"
grep "Max frequency" "$out.pnr.log" | tail -1

if [ "${2:-}" = "--load" ]; then
  openFPGALoader -b ulx3s --write-sram "$out.bit"
fi
