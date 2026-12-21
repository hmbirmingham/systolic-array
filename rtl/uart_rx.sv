// UART receiver, 8N1: one start bit, eight data bits LSB first, one stop bit.
//
// The sender has its own clock, so nothing here can assume an edge lands on
// mine. I find the falling edge of the start bit, wait half a bit, and sample
// from there in whole-bit steps. That puts each sample near the middle of its
// bit, which leaves about half a bit of drift to spend across the frame.

module uart_rx #(
    parameter int CLKS_PER_BIT = 217
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       rx,
    output logic [7:0] data,
    // High for one cycle with a good byte on `data`.
    output logic       valid,
    // High for one cycle when the stop bit was low. The byte is dropped.
    output logic       frame_err
);

    localparam int CNT_W = $clog2(CLKS_PER_BIT);
    localparam logic [CNT_W-1:0] FULL = CNT_W'(CLKS_PER_BIT - 1);
    localparam logic [CNT_W-1:0] HALF = CNT_W'(CLKS_PER_BIT / 2 - 1);

    // `rx` is asynchronous to clk. Two flops before any logic looks at it.
    logic rx_meta, rx_s;
    always_ff @(posedge clk) begin
        if (!rst_n) {rx_s, rx_meta} <= 2'b11;
        else        {rx_s, rx_meta} <= {rx_meta, rx};
    end

    typedef enum logic [2:0] {IDLE, START, DATA, STOP, RECOVER} state_t;
    state_t           state;
    logic [CNT_W-1:0] cnt;
    logic [2:0]       bit_idx;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state     <= IDLE;
            cnt       <= '0;
            bit_idx   <= '0;
            data      <= '0;
            valid     <= 1'b0;
            frame_err <= 1'b0;
        end else begin
            valid     <= 1'b0;
            frame_err <= 1'b0;
            case (state)
                IDLE: begin
                    cnt     <= '0;
                    bit_idx <= '0;
                    if (!rx_s) state <= START;
                end
                // Still low half a bit later, or it was a glitch.
                START: if (cnt == HALF) begin
                    cnt <= '0;
                    if (rx_s) state <= IDLE;
                    else      state <= DATA;
                end else cnt <= cnt + 1'b1;
                DATA: if (cnt == FULL) begin
                    cnt     <= '0;
                    data    <= {rx_s, data[7:1]};
                    bit_idx <= bit_idx + 1'b1;
                    if (bit_idx == 3'd7) state <= STOP;
                end else cnt <= cnt + 1'b1;
                STOP: if (cnt == FULL) begin
                    cnt       <= '0;
                    valid     <= rx_s;
                    frame_err <= !rx_s;
                    if (rx_s) state <= IDLE;
                    else      state <= RECOVER;
                end else cnt <= cnt + 1'b1;
                // A line stuck low is not a stream of start bits.
                RECOVER: if (rx_s) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end

endmodule
