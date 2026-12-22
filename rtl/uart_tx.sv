// UART transmitter, 8N1. Takes a byte when `valid` and `ready` are both high.

module uart_tx #(
    parameter int CLKS_PER_BIT = 217
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic [7:0] data,
    input  logic       valid,
    output logic       ready,
    output logic       tx
);

    localparam int CNT_W = $clog2(CLKS_PER_BIT);

    // {stop, data, start}, shifted out from bit 0. Ones shift in behind it, so
    // the line idles high without a separate case.
    logic [9:0]       shift;
    logic [3:0]       bits_left;
    logic [CNT_W-1:0] cnt;

    // Also ready in the last cycle of the stop bit, so queued bytes go out with
    // no gap. One idle clock per byte would fall behind a sender at full rate.
    logic bit_done;
    assign bit_done = (cnt == CNT_W'(CLKS_PER_BIT - 1));
    assign ready    = (bits_left == '0) || (bits_left == 4'd1 && bit_done);
    assign tx       = shift[0];

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            shift     <= '1;
            bits_left <= '0;
            cnt       <= '0;
        end else if (ready && valid) begin
            shift     <= {1'b1, data, 1'b0};
            bits_left <= 4'd10;
            cnt       <= '0;
        end else if (bits_left == '0) begin
            cnt <= '0;
        end else if (bit_done) begin
            cnt       <= '0;
            shift     <= {1'b1, shift[9:1]};
            bits_left <= bits_left - 1'b1;
        end else begin
            cnt <= cnt + 1'b1;
        end
    end

endmodule
