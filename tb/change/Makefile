include ../sim.mk

TOPLEVEL = change_host
COCOTB_TEST_MODULES = test_change
VERILOG_SOURCES = $(addprefix $(RTL_DIR)/,pe.sv systolic_4x4.sv systolic_4x4_top.sv depth_points.sv \
                    sdram.sv change_points.sv change_host.sv)

# A small image, and a room of 32 x 16 x 16 cubes so that erasing it is quick and
# far apart cubes share a word often. The board check runs the full sizes.
COMPILE_ARGS += -g2012 -Pchange_host.COLS=16 -Pchange_host.ROWS=12 -Pchange_host.TIMEOUT=500 \
                -Pchange_host.BX=5 -Pchange_host.BY=4 -Pchange_host.BZ=4

export PYTHONPATH := $(realpath ../../golden):$(realpath ..):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
