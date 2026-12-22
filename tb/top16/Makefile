# The wrapper suite from tb/top, at the width the transform uses. Same test
# file, so the two widths cannot drift apart.
include ../sim.mk

TOPLEVEL = systolic_4x4_top
COCOTB_TEST_MODULES = test_top
VERILOG_SOURCES = $(RTL_DIR)/pe.sv $(RTL_DIR)/systolic_4x4.sv $(RTL_DIR)/systolic_4x4_top.sv

COMPILE_ARGS += -g2012
COMPILE_ARGS += -Psystolic_4x4_top.DATA_W=16

export PYTHONPATH := $(realpath ../top):$(realpath ../../golden):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
