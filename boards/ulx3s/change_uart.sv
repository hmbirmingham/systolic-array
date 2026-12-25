// Depth in, the readings worth sending out, on a ULX3S over USB serial. See
// rtl/change_host.sv for the bytes. Same pins as sdram_test, so the same pin file.
//
// `pll` comes from ecppll. change_uart.sh generates it.

module change_uart #(
    parameter int CLK_MHZ = 50,
    parameter int BAUD    = 1_000_000       // change_check.py has the same number
) (
    input  logic        clk_25mhz,
    input  logic        ftdi_txd,
    output logic        ftdi_rxd,
    // led[0] is on while it works on a frame. led[1] latches on any framing error,
    // dropped byte or bad request, until the design is reloaded.
    output logic [1:0]  led,
    output logic        wifi_gpio0,

    output logic        sdram_clk,
    output logic        sdram_cke,
    output logic        sdram_csn,
    output logic        sdram_rasn,
    output logic        sdram_casn,
    output logic        sdram_wen,
    output logic [1:0]  sdram_ba,
    output logic [12:0] sdram_a,
    output logic [1:0]  sdram_dqm,
    inout  wire  [15:0] sdram_d
);

    localparam int CLKS_PER_BIT = CLK_MHZ * 1_000_000 / BAUD;

    assign wifi_gpio0 = 1'b1;

    // Hold reset for 16 cycles after the clock settles.
    logic       clk, locked, rst_n;
    logic [4:0] por = '0;
    assign rst_n = por[4];
    pll u_pll (.clkin(clk_25mhz), .clkout(clk), .locked);
    always_ff @(posedge clk) begin
        if (!locked)      por <= '0;
        else if (!por[4]) por <= por + 1'b1;
    end

    logic [15:0] dq_o;
    logic        dq_oe;
    assign sdram_d = dq_oe ? dq_o : 'z;

    // The memory's clock, upside down, as in sdram_test.
    ODDRX1F u_clk (.D0(1'b0), .D1(1'b1), .SCLK(clk), .RST(1'b0), .Q(sdram_clk));

    logic [7:0] rx_data, req_data, rep_data;
    logic       rx_valid, frame_err, overrun, bad_request, busy;
    logic       req_valid, req_ready, rep_valid, rep_ready;

    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_rx (
        .clk, .rst_n, .rx(ftdi_txd), .data(rx_data), .valid(rx_valid), .frame_err
    );

    // Holds what arrives while a one-byte answer goes out.
    byte_fifo #(.DEPTH(512)) u_fifo (
        .clk, .rst_n, .wr_data(rx_data), .wr_valid(rx_valid), .overrun,
        .rd_data(req_data), .rd_valid(req_valid), .rd_ready(req_ready)
    );

    change_host #(.CLK_MHZ(CLK_MHZ)) u_host (
        .clk, .rst_n,
        .in_data(req_data), .in_valid(req_valid), .in_ready(req_ready),
        .out_data(rep_data), .out_valid(rep_valid), .out_ready(rep_ready),
        .busy, .bad_request,
        .cke(sdram_cke), .cmd({sdram_csn, sdram_rasn, sdram_casn, sdram_wen}),
        .ba(sdram_ba), .a(sdram_a), .dqm(sdram_dqm),
        .dq_o, .dq_oe, .dq_i(sdram_d)
    );

    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_tx (
        .clk, .rst_n, .data(rep_data), .valid(rep_valid), .ready(rep_ready), .tx(ftdi_rxd)
    );

    assign led[0] = busy;
    always_ff @(posedge clk) begin
        if (!rst_n)                                   led[1] <= 1'b0;
        else if (frame_err || overrun || bad_request) led[1] <= 1'b1;
    end

endmodule
