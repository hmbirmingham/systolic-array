// The SDRAM tester on a ULX3S. See rtl/sdram_check.sv.
//
// `pll` comes from ecppll. sdram_test.sh generates it for the clock I ask for.

module sdram_test #(
    parameter int CLK_MHZ = 50
) (
    input  logic        clk_25mhz,
    input  logic        ftdi_txd,
    output logic        ftdi_rxd,
    // led[0] is on during a run. led[1] is on if the last check found a wrong word.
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

    assign wifi_gpio0 = 1'b1;

    // Hold reset for 16 cycles after the clock settles.
    logic       clk, locked;
    logic [4:0] por = '0;
    pll u_pll (.clkin(clk_25mhz), .clkout(clk), .locked);
    always_ff @(posedge clk) begin
        if (!locked)      por <= '0;
        else if (!por[4]) por <= por + 1'b1;
    end

    logic [15:0] dq_o;
    logic        dq_oe;
    assign sdram_d = dq_oe ? dq_o : 'z;

    // The memory's clock, upside down, so that its rising edge is in the middle of
    // what I send it.
    ODDRX1F u_clk (.D0(1'b0), .D1(1'b1), .SCLK(clk), .RST(1'b0), .Q(sdram_clk));

    sdram_check #(.CLK_MHZ(CLK_MHZ)) u_check (
        .clk, .rst_n(por[4]), .rx(ftdi_txd), .tx(ftdi_rxd),
        .busy_led(led[0]), .wrong_led(led[1]),
        .cke(sdram_cke), .cmd({sdram_csn, sdram_rasn, sdram_casn, sdram_wen}),
        .ba(sdram_ba), .a(sdram_a), .dqm(sdram_dqm),
        .dq_o, .dq_oe, .dq_i(sdram_d)
    );

endmodule
