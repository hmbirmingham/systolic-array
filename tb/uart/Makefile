include ../sim.mk

TOPLEVEL = uart_echo
COCOTB_TEST_MODULES = test_uart
VERILOG_SOURCES = $(RTL_DIR)/uart_rx.sv $(RTL_DIR)/uart_tx.sv \
                  $(RTL_DIR)/../boards/ulx3s/uart_echo.sv

COMPILE_ARGS += -g2012

export PYTHONPATH := $(realpath ../../golden):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
