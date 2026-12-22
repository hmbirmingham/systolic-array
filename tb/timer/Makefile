include ../sim.mk

TOPLEVEL = array_timer
COCOTB_TEST_MODULES = test_timer
VERILOG_SOURCES = $(addprefix $(RTL_DIR)/,pe.sv systolic_4x4.sv systolic_4x4_top.sv \
                    uart_rx.sv uart_tx.sv array_timer.sv)

COMPILE_ARGS += -g2012
# Four stored tiles instead of 64, so that a load is quick to simulate.
COMPILE_ARGS += -Parray_timer.TILES=4 -Parray_timer.TIMEOUT=2000

export PYTHONPATH := $(realpath ../../golden):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
