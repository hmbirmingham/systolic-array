// First light on the ULX3S: led[0] on for one second, off for one second.
//
// CLK_HZ is the only number that matters. If the clock pin or its frequency is
// wrong the LED still blinks, but at the wrong rate. To check it, time 30 full
// blinks: they should take 60 seconds.

module blink #(
    parameter int CLK_HZ = 25_000_000
) (
    input  logic clk_25mhz,
    output logic led,
    // Shared with the ESP32's boot-mode pin. Held high so the ESP32 boots
    // normally and leaves the FPGA alone.
    output logic wifi_gpio0
);

    localparam int CNT_W = $clog2(CLK_HZ);

    // No reset: the ECP5 loads these initial values with the bitstream.
    logic [CNT_W-1:0] count   = '0;
    logic             led_q   = 1'b0;

    always_ff @(posedge clk_25mhz) begin
        if (count == CNT_W'(CLK_HZ - 1)) begin
            count <= '0;
            led_q <= ~led_q;
        end else begin
            count <= count + 1'b1;
        end
    end

    assign led        = led_q;
    assign wifi_gpio0 = 1'b1;

endmodule
