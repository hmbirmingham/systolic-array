// Sends back every byte it receives, over the ULX3S's USB serial port.
//
// The array will take its operands and return its results over this same link,
// so I want it proven on its own first.
//
// The port names are the FTDI chip's point of view: ftdi_txd is what it
// transmits and I receive.

module uart_echo #(
    parameter int CLK_HZ = 25_000_000,
    parameter int BAUD   = 115_200,
    parameter int DEPTH  = 16
) (
    input  logic       clk_25mhz,
    input  logic       ftdi_txd,
    output logic       ftdi_rxd,
    // led[0] flips on every good byte. led[1] latches on a framing error or a
    // dropped byte, and stays on until the design is reloaded.
    output logic [1:0] led,
    output logic       wifi_gpio0
);

    localparam int CLKS_PER_BIT = (CLK_HZ + BAUD / 2) / BAUD;
    localparam int PTR_W        = $clog2(DEPTH);

    assign wifi_gpio0 = 1'b1;

    // Reset for the first 16 cycles. The initial value arrives with the
    // bitstream, so this needs no button.
    logic [4:0] por = '0;
    logic       rst_n;
    assign rst_n = por[4];
    always_ff @(posedge clk_25mhz) if (!rst_n) por <= por + 1'b1;

    logic [7:0] rx_data;
    logic       rx_valid, frame_err;
    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_rx (
        .clk(clk_25mhz), .rst_n, .rx(ftdi_txd),
        .data(rx_data), .valid(rx_valid), .frame_err
    );

    // The sender's clock can run slightly faster than mine, so in a long burst
    // a byte can arrive before the last one has gone. The FIFO absorbs that.
    logic [7:0]     fifo [DEPTH];
    logic [PTR_W:0] wr_ptr, rd_ptr;
    logic           empty, full, tx_ready;
    assign empty = (wr_ptr == rd_ptr);
    assign full  = (wr_ptr == {~rd_ptr[PTR_W], rd_ptr[PTR_W-1:0]});

    always_ff @(posedge clk_25mhz) begin
        if (rx_valid && !full) fifo[wr_ptr[PTR_W-1:0]] <= rx_data;
    end

    always_ff @(posedge clk_25mhz) begin
        if (!rst_n) begin
            wr_ptr <= '0;
            rd_ptr <= '0;
            led    <= '0;
        end else begin
            if (rx_valid && !full)  wr_ptr <= wr_ptr + 1'b1;
            if (tx_ready && !empty) rd_ptr <= rd_ptr + 1'b1;
            if (rx_valid)                        led[0] <= ~led[0];
            if (frame_err || (rx_valid && full)) led[1] <= 1'b1;
        end
    end

    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_tx (
        .clk(clk_25mhz), .rst_n, .data(fifo[rd_ptr[PTR_W-1:0]]),
        .valid(!empty), .ready(tx_ready), .tx(ftdi_rxd)
    );

endmodule
