// The array on a ULX3S with its own clock, to find out how fast it really runs.
// See rtl/array_timer.sv. Same ports as uart_echo, so it uses the same pin file.
//
// `pll` comes from ecppll. array_speed.sh generates it for the clock I ask for.

module array_speed (
    input  logic       clk_25mhz,
    input  logic       ftdi_txd,
    output logic       ftdi_rxd,
    // led[0] is on during a run. led[1] is on if the last run had a wrong word.
    output logic [1:0] led,
    output logic       wifi_gpio0
);

    assign wifi_gpio0 = 1'b1;

    // Reset for the first 16 cycles after configuration.
    logic [4:0] por = '0;
    always_ff @(posedge clk_25mhz) if (!por[4]) por <= por + 1'b1;

    // The array side also waits for its clock to settle.
    logic       fclk, locked;
    logic [2:0] frst_s = '0;
    pll u_pll (.clkin(clk_25mhz), .clkout(fclk), .locked);
    always_ff @(posedge fclk) frst_s <= {frst_s[1:0], locked && por[4]};

    array_timer #(.CLKS_PER_BIT(25)) u_timer (
        .clk(clk_25mhz), .rst_n(por[4]), .rx(ftdi_txd), .tx(ftdi_rxd),
        .busy_led(led[0]), .wrong_led(led[1]),
        .fclk, .frst_n(frst_s[2])
    );

endmodule
