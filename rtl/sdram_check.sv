// Tests the SDRAM at full speed, with the Mac only choosing what to test.
//
// A run visits `count` addresses: start, start + step, start + 2*step and so on.
// It either writes a pattern to each one or reads it back and compares. The
// pattern depends on the whole address and on `seed`, so a word that landed in
// the wrong place shows up as wrong.
//
//   run    4D, op, late, start, step, count, seed (uint32)      19 bytes
//   reply  5A, clocks, words, wrong, first, bits (uint32), sum  22 bytes
//
// op 0 writes and op 1 checks. `first` is the address of the first wrong word.
// `bits` has a one for every data line that was ever wrong.
// golden/sdram_protocol.py is the same in Python.

module sdram_check #(
    parameter int CLK_MHZ = 50,             // the link runs at 1M baud
    parameter int INIT_US = 200,
    parameter int TIMEOUT = 100_000 * CLK_MHZ
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        rx,
    output logic        tx,
    output logic        busy_led,
    output logic        wrong_led,          // the last check found a wrong word

    output logic        cke,
    output logic [3:0]  cmd,
    output logic [1:0]  ba,
    output logic [12:0] a,
    output logic [1:0]  dqm,
    output logic [15:0] dq_o,
    output logic        dq_oe,
    input  logic [15:0] dq_i
);

    logic [7:0] rx_data, tx_data;
    logic       rx_valid, tx_valid, tx_ready;
    uart_rx #(.CLKS_PER_BIT(CLK_MHZ)) u_rx (
        .clk, .rst_n, .rx, .data(rx_data), .valid(rx_valid), .frame_err()
    );
    uart_tx #(.CLKS_PER_BIT(CLK_MHZ)) u_tx (
        .clk, .rst_n, .data(tx_data), .valid(tx_valid), .ready(tx_ready), .tx
    );

    typedef enum logic [2:0] {IDLE, ARGS, SETUP, RUN, HEAD, SEND, SUM} state_t;
    state_t                     state;
    logic [143:0]               args;       // the 18 bytes after 4D
    logic [4:0]                 idx;
    logic [$clog2(TIMEOUT)-1:0] quiet;
    logic [159:0]               reply;
    logic [7:0]                 sum;

    logic        op;
    logic [1:0]  late;
    logic [31:0] start, step, count, seed;
    assign op    = args[0];
    assign late  = args[9:8];
    assign start = args[47:16];
    assign step  = args[79:48];
    assign count = args[111:80];
    assign seed  = args[143:112];

    // Requests go out from `to_ask`, answers come back in order for `to_check`.
    logic        valid, ready, rvalid;
    logic [15:0] rdata;
    logic [24:0] to_ask, to_check;
    logic [31:0] asked_left, done_left, clocks, words, wrong, first;
    logic [15:0] bits;
    assign valid = (state == RUN) && (asked_left != '0);

    // Two registers each. The next word is at least four clocks away.
    logic [31:0] ask_mix, check_mix;
    logic [15:0] ask_data, check_data;
    always_ff @(posedge clk) begin
        ask_mix    <= ({7'b0, to_ask}   ^ seed) * 32'h9E37_79B1;
        check_mix  <= ({7'b0, to_check} ^ seed) * 32'h9E37_79B1;
        ask_data   <= ask_mix[31:16];
        check_data <= check_mix[31:16];
    end

    sdram #(.CLK_MHZ(CLK_MHZ), .INIT_US(INIT_US)) u_sdram (
        .clk, .rst_n, .late, .valid, .ready, .write(!op), .addr(to_ask), .wdata(ask_data),
        .rvalid, .rdata, .cke, .cmd, .ba, .a, .dqm, .dq_o, .dq_oe, .dq_i
    );

    logic        got;
    logic [15:0] differs;
    logic [24:0] got_addr;
    always_ff @(posedge clk) begin
        got      <= rvalid && (state == RUN);
        differs  <= rdata ^ check_data;
        got_addr <= to_check;
    end

    assign tx_valid = (state == HEAD) || (state == SEND) || (state == SUM);
    always_comb begin
        case (state)
            HEAD:    tx_data = 8'h5A;
            SEND:    tx_data = reply[7:0];
            default: tx_data = sum;
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state      <= IDLE;
            args       <= '0;
            idx        <= '0;
            quiet      <= '0;
            reply      <= '0;
            sum        <= '0;
            to_ask     <= '0;
            to_check   <= '0;
            asked_left <= '0;
            done_left  <= '0;
            clocks     <= '0;
            words      <= '0;
            wrong      <= '0;
            first      <= '0;
            bits       <= '0;
        end else begin
            quiet <= rx_valid ? '0 : quiet + 1'b1;
            case (state)
                IDLE: begin
                    idx   <= '0;
                    sum   <= '0;
                    quiet <= '0;
                    if (rx_valid && rx_data == 8'h4D) state <= ARGS;
                end
                ARGS: if (rx_valid) begin
                    args <= {rx_data, args[143:8]};
                    idx  <= idx + 1'b1;
                    if (idx == 5'd17) begin
                        idx   <= '0;
                        state <= SETUP;
                    end
                end else if (int'(quiet) == TIMEOUT - 1) state <= IDLE;
                SETUP: begin
                    to_ask     <= start[24:0];
                    to_check   <= start[24:0];
                    asked_left <= count;
                    done_left  <= count;
                    clocks     <= '0;
                    words      <= '0;
                    wrong      <= '0;
                    first      <= '0;
                    bits       <= '0;
                    idx        <= idx + 1'b1;
                    if (idx == 5'd3) begin          // the pattern is ready by now
                        idx   <= '0;
                        state <= RUN;
                    end
                end
                RUN: begin
                    clocks <= clocks + 1'b1;
                    if (valid && ready) begin
                        to_ask     <= to_ask + step[24:0];
                        asked_left <= asked_left - 1'b1;
                    end
                    if (rvalid) to_check <= to_check + step[24:0];
                    if (op ? got : (valid && ready)) begin
                        words     <= words + 1'b1;
                        done_left <= done_left - 1'b1;
                    end
                    if (op && got && differs != '0) begin
                        wrong <= wrong + 1'b1;
                        bits  <= bits | differs;
                        if (wrong == '0) first <= {7'b0, got_addr};
                    end
                    if (done_left == '0) begin
                        reply <= {16'b0, bits, first, wrong, words, clocks};
                        state <= HEAD;
                    end
                end
                HEAD: if (tx_ready) state <= SEND;
                SEND: if (tx_ready) begin
                    sum   <= sum + reply[7:0];
                    reply <= reply >> 8;
                    idx   <= idx + 1'b1;
                    if (idx == 5'd19) state <= SUM;
                end
                SUM: if (tx_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end

    assign busy_led  = (state == RUN);
    assign wrong_led = (wrong != '0);

endmodule
