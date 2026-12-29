include ../sim.mk

TOPLEVEL = sdram_check
COCOTB_TEST_MODULES = test_sdram
VERILOG_SOURCES = $(addprefix $(RTL_DIR)/,uart_rx.sv uart_tx.sv sdram.sv sdram_check.sv)

# `make CLK_MHZ=100` checks the waits at another clock.
export CLK_MHZ ?= 50
COMPILE_ARGS += -g2012 -Psdram_check.CLK_MHZ=$(CLK_MHZ) -Psdram_check.TIMEOUT=2000

export PYTHONPATH := $(realpath ../../golden):$(realpath ..):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
