include ../sim.mk

TOPLEVEL = array_uart
COCOTB_TEST_MODULES = test_tile
VERILOG_SOURCES = $(addprefix $(RTL_DIR)/,pe.sv systolic_4x4.sv systolic_4x4_top.sv \
                    uart_rx.sv uart_tx.sv byte_fifo.sv tile_host.sv) \
                  $(RTL_DIR)/../boards/ulx3s/array_uart.sv

COMPILE_ARGS += -g2012
# Ten clocks per bit instead of 217. tb/uart covers the real baud rate; here the
# link only has to carry bytes, and at full length a tile takes seconds to run.
COMPILE_ARGS += -Parray_uart.BAUD=2500000 -Parray_uart.TIMEOUT=2000

export PYTHONPATH := $(realpath ../../golden):$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
