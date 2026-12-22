// Times the array on the chip, so the serial link is not part of the figure.
//
// The Mac loads TILES tiles and their correct products. A run streams them
// through the array again and again with no gaps, compares every word that comes
// out, and counts clocks. Only the load and the final counts use the link.
//
//   load   4C, operands, products          reply: sum of the data bytes
//   run    52, mode, tiles (uint32)        reply: 5A, four uint32, their sum
//
// The four counts are array clocks, `clk` clocks over the same run, words
// checked, and words that were wrong. golden/timer_protocol.py is the same in
// Python. Mode 0 starts a tile every 16 clocks and checks them all: a readout
// takes 16. Mode 1 starts one every 10, the array's own limit, and checks every
// third tile. TILES is a power of two, so three passes check them all.
//
// Two clocks. The link runs on `clk`; the array, its memories' read side and
// the counters run on `fclk`, which can be anything.

module array_timer #(
    parameter int CLKS_PER_BIT = 25,
    parameter int TILES        = 64,        // a power of two
    parameter int TIMEOUT      = 2_500_000  // clocks of silence before I drop a request
) (
    input  logic clk,
    input  logic rst_n,
    input  logic rx,
    output logic tx,
    output logic busy_led,
    output logic wrong_led,   // the last run had a wrong word
    input  logic fclk,
    input  logic frst_n
);

    localparam int N      = 4;
    localparam int DATA_W = 16;
    localparam int ACC_W  = 32;
    localparam int STEPS  = N + 2*(N - 1);  // fill and drain, ADR-0004
    localparam int LAST   = STEPS + N*N;    // clocks from `clear` to the last word
    localparam int T_W    = $clog2(TILES);
    localparam int B_W    = T_W + 7;        // 128 bytes a tile, half of them products

    // Word {tile, k} holds column k of A and row k of B: what enters the array
    // together before the skew.
    logic [2*N*DATA_W-1:0] operands [TILES*N];
    logic [ACC_W-1:0]      products [TILES*N*N];

    // ---------------------------------------------------------------- link side

    logic [7:0] rx_data, tx_data;
    logic       rx_valid, tx_valid, tx_ready;

    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_rx (
        .clk, .rst_n, .rx, .data(rx_data), .valid(rx_valid), .frame_err()
    );
    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_tx (
        .clk, .rst_n, .data(tx_data), .valid(tx_valid), .ready(tx_ready), .tx
    );

    typedef enum logic [2:0] {IDLE, LOAD, ARGS, WAIT, ACK, HEAD, SEND, SUM} state_t;
    state_t state;

    logic [B_W-1:0]             idx;
    logic [2*N*DATA_W-1:0]      bytes_in;
    logic [7:0]                 sum;
    logic [127:0]               reply;
    logic [$clog2(TIMEOUT)-1:0] quiet;
    logic                       mode;
    logic [31:0]                tiles;
    logic                       start_t;

    logic [2:0]  done_s;
    logic [1:0]  busy_s;
    logic [31:0] ref_clocks;

    // Written by the fast side. They hold still from before done_t flips.
    logic        done_t, busy;
    logic [31:0] clocks, words, wrong;

    // The word as it looks with the byte that is arriving now.
    logic [2*N*DATA_W-1:0] bytes_now;
    assign bytes_now = {rx_data, bytes_in[2*N*DATA_W-1:8]};

    always_ff @(posedge clk) begin
        if (state == LOAD && rx_valid && !idx[B_W-1] && idx[3:0] == '1)
            operands[idx[B_W-2:4]] <= bytes_now;
        if (state == LOAD && rx_valid && idx[B_W-1] && idx[1:0] == '1)
            products[idx[B_W-2:2]] <= bytes_now[2*N*DATA_W-1 -: ACC_W];
    end

    assign tx_valid = (state == ACK) || (state == HEAD) || (state == SEND) || (state == SUM);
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
            idx        <= '0;
            bytes_in   <= '0;
            sum        <= '0;
            reply      <= '0;
            quiet      <= '0;
            mode       <= 1'b0;
            tiles      <= '0;
            start_t    <= 1'b0;
            done_s     <= '0;
            busy_s     <= '0;
            ref_clocks <= '0;
        end else begin
            done_s <= {done_s[1:0], done_t};
            busy_s <= {busy_s[0], busy};
            if (busy_s[1]) ref_clocks <= ref_clocks + 1'b1;

            if (rx_valid) bytes_in <= bytes_now;
            quiet <= rx_valid ? '0 : quiet + 1'b1;

            case (state)
                IDLE: begin
                    idx   <= '0;
                    sum   <= '0;
                    quiet <= '0;
                    if (rx_valid && rx_data == 8'h4C) state <= LOAD;
                    if (rx_valid && rx_data == 8'h52) state <= ARGS;
                end
                LOAD: if (rx_valid) begin
                    sum <= sum + rx_data;
                    idx <= idx + 1'b1;
                    if (idx == '1) state <= ACK;
                end else if (int'(quiet) == TIMEOUT - 1) state <= IDLE;
                ARGS: if (rx_valid) begin
                    idx <= idx + 1'b1;
                    if (idx == '0) mode <= rx_data[0];
                    if (idx[2:0] == 3'd4) begin
                        tiles      <= bytes_now[2*N*DATA_W-1 -: 32];
                        ref_clocks <= '0;
                        start_t    <= ~start_t;
                        state      <= WAIT;
                    end
                end else if (int'(quiet) == TIMEOUT - 1) state <= IDLE;
                WAIT: if (done_s[2] != done_s[1]) begin
                    reply <= {wrong, words, ref_clocks, clocks};
                    idx   <= '0;
                    state <= HEAD;
                end
                HEAD: if (tx_ready) state <= SEND;
                SEND: if (tx_ready) begin
                    sum   <= sum + reply[7:0];
                    reply <= reply >> 8;
                    idx   <= idx + 1'b1;
                    if (idx[3:0] == '1) state <= SUM;
                end
                ACK, SUM: if (tx_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end

    // --------------------------------------------------------------- array side

    // `mode` and `tiles` were set at least two fclk edges before start is seen.
    logic [2:0] start_s;
    logic       start;
    always_ff @(posedge fclk) start_s <= !frst_n ? '0 : {start_s[1:0], start_t};
    assign start = start_s[2] != start_s[1];

    // Issue: one operand word a clock for the first four clocks of each tile.
    logic           issuing, final_tile;
    logic [1:0]     third;
    logic [3:0]     phase, phase_end;
    logic [T_W-1:0] tile;
    logic [31:0]    left;
    always_ff @(posedge fclk) begin
        phase_end  <= mode ? 4'(STEPS - 1) : 4'(N*N - 1);
        final_tile <= (left == 32'd1);      // `left` has been still for many clocks
        if (!frst_n) begin
            issuing  <= 1'b0;
            phase    <= '0;
            tile     <= '0;
            third    <= '0;
            left     <= '0;
        end else if (start) begin
            issuing  <= 1'b1;
            phase    <= '0;
            tile     <= '0;
            third    <= '0;
            left     <= tiles;
        end else if (issuing) begin
            phase <= phase + 1'b1;
            if (phase == phase_end) begin
                phase <= '0;
                tile  <= tile + 1'b1;
                left  <= left - 1'b1;
                third <= (third == 2'd2) ? '0 : third + 1'b1;
                if (final_tile) issuing <= 1'b0;
            end
        end
    end

    // Two registers between the memory and the array, so the array's own path
    // stays the slowest one.
    logic [2*N*DATA_W-1:0] word1, word2;
    logic                  data1, first1, check1, clear, check2;
    logic [T_W-1:0]        tile1, tile2;
    always_ff @(posedge fclk) begin
        word1  <= operands[{tile, phase[1:0]}];
        data1  <= issuing && phase < 4'(N);
        first1 <= issuing && phase == '0;
        tile1  <= tile;
        check1 <= !mode || (third == '0);
        word2  <= data1 ? word1 : '0;
        clear  <= first1 && frst_n;
        tile2  <= tile1;
        check2 <= check1;
    end

    // Skew: lane n of each side is n clocks behind lane 0 (ADR-0001).
    logic [N*DATA_W-1:0] a_in, b_in;
    assign a_in[DATA_W-1:0] = word2[DATA_W-1:0];
    assign b_in[DATA_W-1:0] = word2[N*DATA_W +: DATA_W];
    for (genvar n = 1; n < N; n++) begin : g_skew
        logic [n*DATA_W-1:0] a_d, b_d;
        if (n == 1) begin : g_one
            always_ff @(posedge fclk) begin
                a_d <= word2[n*DATA_W +: DATA_W];
                b_d <= word2[(N + n)*DATA_W +: DATA_W];
            end
        end else begin : g_more
            always_ff @(posedge fclk) begin
                a_d <= {a_d[(n-1)*DATA_W-1:0], word2[n*DATA_W +: DATA_W]};
                b_d <= {b_d[(n-1)*DATA_W-1:0], word2[(N + n)*DATA_W +: DATA_W]};
            end
        end
        assign a_in[n*DATA_W +: DATA_W] = a_d[n*DATA_W-1 -: DATA_W];
        assign b_in[n*DATA_W +: DATA_W] = b_d[n*DATA_W-1 -: DATA_W];
    end

    // `busy` is high from the first `clear` to the last result word, and `clocks`
    // counts exactly that. `since` is the number of clocks after the last clear.
    logic [4:0] since;
    logic [7:0] ending;
    always_ff @(posedge fclk) begin
        since <= first1 ? '0 : since + 1'b1;
        if (!frst_n)                                       busy <= 1'b0;
        else if (first1)                                   busy <= 1'b1;
        else if (!issuing && int'(since) == LAST)          busy <= 1'b0;

        if (start)     clocks <= '0;
        else if (busy) clocks <= clocks + 1'b1;

        // The checker is a few clocks behind, so wait before saying done.
        ending <= !frst_n ? '0 : {ending[6:0], busy};
        if (!frst_n)                         done_t <= 1'b0;
        else if (ending[7] && !ending[6])    done_t <= ~done_t;
    end

    // The accumulators are ready STEPS clocks after `clear`. In mode 1 that is the
    // same clock as the next tile's clear, and the snapshot takes the old values.
    logic [STEPS-1:0] clear_d;
    logic             read_start, check;
    logic [T_W-1:0]   tile_in;
    assign read_start = clear_d[STEPS-1] && check;
    always_ff @(posedge fclk) begin
        clear_d <= !frst_n ? '0 : {clear_d[STEPS-2:0], clear};
        if (clear) begin
            tile_in <= tile2;
            check   <= check2;
        end
    end

    logic [ACC_W-1:0] result;
    logic             result_valid;
    systolic_4x4_top #(.DATA_W(DATA_W), .ACC_W(ACC_W), .N(N)) u_array (
        .clk(fclk), .rst_n(frst_n), .en(busy), .clear,
        .a_in_flat(a_in), .b_in_flat(b_in),
        .read_start, .result, .result_valid, .read_done()
    );

    // Check every word against what the Mac says it should be.
    logic [T_W-1:0]   tile_out;
    logic [3:0]       word_n;
    logic [ACC_W-1:0] got, want;
    logic [3:0]       differs;
    logic             valid1, valid2, valid3, wrong3;
    always_ff @(posedge fclk) begin
        if (read_start) begin
            tile_out <= tile_in;
            word_n   <= '0;
        end else if (result_valid) word_n <= word_n + 1'b1;

        got    <= result;
        want   <= products[{tile_out, word_n}];
        valid1 <= result_valid && frst_n;
        for (int n = 0; n < 4; n++) differs[n] <= got[n*8 +: 8] != want[n*8 +: 8];
        valid2 <= valid1;
        valid3 <= valid2;
        wrong3 <= valid2 && differs != '0;

        if (start) begin
            words <= '0;
            wrong <= '0;
        end else begin
            if (valid3) words <= words + 1'b1;
            if (wrong3) wrong <= wrong + 1'b1;
        end
    end

    logic [1:0] wrong_s;
    always_ff @(posedge clk) wrong_s <= {wrong_s[0], wrong != '0};
    assign wrong_led = wrong_s[1];
    assign busy_led  = busy_s[1];

endmodule
