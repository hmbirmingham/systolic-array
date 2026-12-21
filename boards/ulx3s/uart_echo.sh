#!/usr/bin/env bash
# Builds uart_echo.sv for the ULX3S 85F. With --load, also writes it to the FPGA's
# SRAM, which is lost at power-off. This script never writes the flash.
#
#   bash boards/ulx3s/uart_echo.sh [--load]

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export PATH="${OSS_CAD_SUITE:-$HOME/oss-cad-suite}/bin:$PATH"

out=synth/build/uart_echo
mkdir -p synth/build

yosys -q -l "$out.yosys.log" -p "
  read_verilog -sv rtl/uart_rx.sv rtl/uart_tx.sv boards/ulx3s/uart_echo.sv
  synth_ecp5 -top uart_echo -json $out.json"
nextpnr-ecp5 --85k --package CABGA381 --speed 6 -q -l "$out.pnr.log" \
  --json "$out.json" --lpf boards/ulx3s/uart_echo.lpf --textcfg "$out.config"
ecppack --compress "$out.config" "$out.bit"
echo "built $out.bit"

if [ "${1:-}" = "--load" ]; then
  openFPGALoader -b ulx3s --write-sram "$out.bit"
fi
