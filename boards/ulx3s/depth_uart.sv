// Depth in, points out, on a ULX3S over USB serial. See rtl/depth_host.sv for the
// bytes. Same ports as uart_echo, so it uses the same pin file.

module depth_uart #(
    parameter int CLK_HZ  = 25_000_000,
    // Exactly 25 clocks per bit. 2M and 3M baud do not divide 25 MHz evenly.
    // The script on the Mac has the same number.
    parameter int BAUD    = 1_000_000,
    parameter int TIMEOUT = CLK_HZ / 10
) (
    input  logic       clk_25mhz,
    input  logic       ftdi_txd,
    output logic       ftdi_rxd,
    // led[0] flips on every finished row. led[1] latches on any framing error,
    // dropped byte or bad request, until the design is reloaded.
    output logic [1:0] led,
    output logic       wifi_gpio0
);

    localparam int CLKS_PER_BIT = (CLK_HZ + BAUD / 2) / BAUD;

    assign wifi_gpio0 = 1'b1;

    // Reset for the first 16 cycles after configuration.
    logic [4:0] por = '0;
    logic       rst_n;
    assign rst_n = por[4];
    always_ff @(posedge clk_25mhz) if (!rst_n) por <= por + 1'b1;

    logic [7:0] rx_data, req_data, rep_data;
    logic       rx_valid, frame_err, overrun;
    logic       req_valid, req_ready, rep_valid, rep_ready;
    logic       row_done, bad_request;

    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_rx (
        .clk(clk_25mhz), .rst_n, .rx(ftdi_txd),
        .data(rx_data), .valid(rx_valid), .frame_err
    );

    // The next row queues here while a reply goes out. A row is 323 bytes, and its
    // reply is 963, so the Mac can have two rows in flight and no more.
    byte_fifo #(.DEPTH(512)) u_fifo (
        .clk(clk_25mhz), .rst_n,
        .wr_data(rx_data), .wr_valid(rx_valid), .overrun,
        .rd_data(req_data), .rd_valid(req_valid), .rd_ready(req_ready)
    );

    depth_host #(.TIMEOUT(TIMEOUT)) u_host (
        .clk(clk_25mhz), .rst_n,
        .in_data(req_data), .in_valid(req_valid), .in_ready(req_ready),
        .out_data(rep_data), .out_valid(rep_valid), .out_ready(rep_ready),
        .row_done, .bad_request
    );

    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_tx (
        .clk(clk_25mhz), .rst_n,
        .data(rep_data), .valid(rep_valid), .ready(rep_ready), .tx(ftdi_rxd)
    );

    always_ff @(posedge clk_25mhz) begin
        if (!rst_n) led <= '0;
        else begin
            if (row_done)                            led[0] <= ~led[0];
            if (frame_err || overrun || bad_request) led[1] <= 1'b1;
        end
    end

endmodule
