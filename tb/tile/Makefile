include ../sim.mk

TOPLEVEL = array_uart
COCOTB_TEST_MODULES = test_tile
VERILOG_SOURCES = $(addprefix $(RTL_DIR)/,pe.sv systolic_4x4.sv systolic_4x4_top.sv \
                    uart_rx.sv uart_tx.sv byte_fifo.sv tile_host.sv) \
                  $(RTL_DIR)/../boards/ulx3s/array_uart.sv

COMPILE_ARGS += -g2012
# The real baud rate. Only the timeout is shortened, from 100 ms to 80 us.
COMPILE_ARGS += -Parray_uart.TIMEOUT=2000

export PYTHONPATH := $(realpath ../../golden):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
