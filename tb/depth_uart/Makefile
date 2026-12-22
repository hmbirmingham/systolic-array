include ../sim.mk

TOPLEVEL = depth_uart
COCOTB_TEST_MODULES = test_depth_uart
VERILOG_SOURCES = $(addprefix $(RTL_DIR)/,pe.sv systolic_4x4.sv systolic_4x4_top.sv uart_rx.sv \
                    uart_tx.sv byte_fifo.sv depth_points.sv depth_host.sv) \
                  $(RTL_DIR)/../boards/ulx3s/depth_uart.sv

COMPILE_ARGS += -g2012

export PYTHONPATH := $(realpath ../../golden):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
