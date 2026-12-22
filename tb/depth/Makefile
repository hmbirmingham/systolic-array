include ../sim.mk

TOPLEVEL = depth_host
COCOTB_TEST_MODULES = test_depth
VERILOG_SOURCES = $(addprefix $(RTL_DIR)/,pe.sv systolic_4x4.sv systolic_4x4_top.sv \
                    depth_points.sv depth_host.sv)

COMPILE_ARGS += -g2012
# A small image, so that many poses are quick. tb/depth_uart runs the real size.
COMPILE_ARGS += -Pdepth_host.COLS=8 -Pdepth_host.ROWS=6 -Pdepth_host.TIMEOUT=500

export PYTHONPATH := $(realpath ../../golden):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
