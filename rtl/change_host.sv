// Runs change_points from a byte stream, one frame at a time.
//
//   43  slopes, one per column then one per row, 3 bytes each   sum
//   50  pose (3x4 int16), w (uint16)                            sum
//   44  row number, one uint16 depth in mm per column           sum
//   45  forget the room                                         sum
//   47  frame number (uint16)                                   sum
//
// Each is answered 06, or EE if refused: wrong sum, no such row, or a frame asked
// for before the room was erased and the slopes, the pose and every row arrived.
// 47 is answered instead with the readings to send:
//
//   5A  for every 64 readings, a byte with a one for each 8 that have any, then for
//       each of those a byte with a one for each reading sent and its depths (uint16)
//       clocks in pass 1, in pass 2, steps, reads, writes (uint32)   sum
//
// golden/change_protocol.py is the same thing in Python. Everything is little-endian,
// and sum is the data bytes modulo 256.

module change_host #(
    parameter int COLS    = 160,
    parameter int ROWS    = 120,        // COLS * ROWS is a multiple of 64
    parameter int BX      = 9,
    parameter int BY      = 8,
    parameter int BZ      = 7,
    parameter int CLK_MHZ = 50,
    parameter int INIT_US = 200,
    parameter int TIMEOUT = 100_000 * CLK_MHZ
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic [7:0]  in_data,
    input  logic        in_valid,
    output logic        in_ready,
    output logic [7:0]  out_data,
    output logic        out_valid,
    input  logic        out_ready,
    output logic        busy,
    output logic        bad_request,    // one cycle, refused or timed out

    output logic        cke,
    output logic [3:0]  cmd,
    output logic [1:0]  ba,
    output logic [12:0] a,
    output logic [1:0]  dqm,
    output logic [15:0] dq_o,
    output logic        dq_oe,
    input  logic [15:0] dq_i
);

    localparam int CELLS  = COLS * ROWS;
    localparam int CELL_W = $clog2(CELLS);
    localparam int RAYS   = COLS + ROWS;
    localparam int LEN_W  = $clog2(3*RAYS + 2*COLS);
    localparam int IDLE_W = $clog2(TIMEOUT);

    localparam logic [7:0] CAMERA = 8'h43, POSE = 8'h50, ROW = 8'h44, ERASE = 8'h45, GO = 8'h47;

    typedef enum logic [3:0] {
        HUNT, LOAD, CHECK, WORK, ANSWER, HEAD, GATHER, GROUPS, MASK, FETCH, DEPTH, TALLY, TAIL
    } state_t;
    state_t state;

    logic [7:0]        kind, sum, row;
    logic [LEN_W-1:0]  left;
    logic [IDLE_W-1:0] idle;
    logic [1:0]        part;
    logic [$clog2(RAYS)-1:0] at;
    logic [15:0]       held;
    logic              camera_ok, pose_ok, erased, refuse, started;
    logic [ROWS-1:0]   rows_ok;
    logic [13*16-1:0]  pose_w;

    logic take;
    assign in_ready = (state == HUNT) || (state == LOAD) || (state == CHECK);
    assign take     = in_valid && in_ready;

    logic              core_busy, send, ray_we, depth_we, erase, go;
    logic [15:0]       depth;
    logic [CELL_W-1:0] read_at;
    logic [31:0]       tally [5];
    logic              valid, ready, write, rvalid;
    logic [24:0]       addr;
    logic [15:0]       wdata, rdata;

    assign ray_we   = (state == LOAD) && take && kind == CAMERA && part == 2'd2;
    assign depth_we = (state == LOAD) && take && kind == ROW && part == 2'd1 && int'(row) < ROWS;
    assign busy     = core_busy;

    change_points #(.COLS(COLS), .ROWS(ROWS), .BX(BX), .BY(BY), .BZ(BZ)) u_change (
        .clk, .rst_n,
        .depth_we, .depth_at(CELL_W'(int'(row) * COLS + int'(at))), .depth_in({in_data, held[15:8]}),
        .ray_we, .ray_at(at), .ray_in({in_data[1:0], held}),
        .pose(pose_w[12*16-1:0]), .w(pose_w[12*16 +: 16]),
        .erase, .go, .now(held[9:0]), .busy(core_busy),
        .read_at, .read_depth(depth), .read_send(send),
        .clocks1(tally[0]), .clocks2(tally[1]), .steps(tally[2]), .reads(tally[3]), .writes(tally[4]),
        .mem_valid(valid), .mem_ready(ready), .mem_write(write), .mem_addr(addr), .mem_wdata(wdata),
        .mem_rvalid(rvalid), .mem_rdata(rdata)
    );

    // 2.5 clocks is what sdram_check found to be safe on the board.
    sdram #(.CLK_MHZ(CLK_MHZ), .INIT_US(INIT_US)) u_sdram (
        .clk, .rst_n, .late(2'd1), .valid, .ready, .write, .addr, .wdata, .rvalid, .rdata,
        .cke, .cmd, .ba, .a, .dqm, .dq_o, .dq_oe, .dq_i
    );

    // ---- The reply, 64 readings at a time. ----
    logic [CELL_W:0] base;              // first of these 64
    logic [6:0]      n;                 // reading being gathered
    logic            n_valid;
    logic [5:0]      n_was;
    logic [63:0]     picked;
    logic [3:0]      group;             // 8 when these 64 are done
    logic [2:0]      bit_n;
    logic            high;
    logic [7:0]      groups, mask;
    logic [4:0]      word_n;            // tally byte
    for (genvar g = 0; g < 8; g++) assign groups[g] = |picked[g*8 +: 8];
    assign mask    = picked[group[2:0]*8 +: 8];
    assign read_at = CELL_W'(base) + ((state == GATHER) ? CELL_W'(n) : CELL_W'({group[2:0], bit_n}));

    always_comb begin
        case (state)
            ANSWER:  out_data = refuse ? 8'hEE : 8'h06;
            HEAD:    out_data = 8'h5A;
            GROUPS:  out_data = groups;
            MASK:    out_data = mask;
            DEPTH:   out_data = high ? depth[15:8] : depth[7:0];
            TALLY:   out_data = tally[word_n[4:2]][word_n[1:0]*8 +: 8];
            default: out_data = sum;
        endcase
    end
    // In these the byte depends on what `group` and `bit_n` point at.
    assign out_valid = (state == ANSWER) || (state == HEAD) || (state == GROUPS)
                    || (state == MASK && !group[3] && groups[group[2:0]])
                    || (state == DEPTH && mask[bit_n]) || (state == TALLY) || (state == TAIL);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state       <= HUNT;
            kind        <= '0;
            sum         <= '0;
            row         <= '0;
            left        <= '0;
            idle        <= '0;
            part        <= '0;
            at          <= '0;
            held        <= '0;
            camera_ok   <= 1'b0;
            pose_ok     <= 1'b0;
            erased      <= 1'b0;
            refuse      <= 1'b0;
            started     <= 1'b0;
            rows_ok     <= '0;
            pose_w      <= '0;
            erase       <= 1'b0;
            go          <= 1'b0;
            base        <= '0;
            n           <= '0;
            n_valid     <= 1'b0;
            n_was       <= '0;
            picked      <= '0;
            group       <= '0;
            bit_n       <= '0;
            high        <= 1'b0;
            word_n      <= '0;
            bad_request <= 1'b0;
        end else begin
            bad_request <= 1'b0;
            erase       <= 1'b0;
            go          <= 1'b0;
            idle        <= (state == HUNT || take) ? '0 : idle + 1'b1;
            if (out_valid && out_ready) sum <= sum + out_data;
            case (state)
                HUNT: begin
                    sum  <= '0;
                    at   <= '0;
                    part <= '0;
                    kind <= in_data;
                    if (take) case (in_data)
                        CAMERA: begin
                            left      <= LEN_W'(3*RAYS);
                            camera_ok <= 1'b0;
                            state     <= LOAD;
                        end
                        POSE: begin
                            left    <= LEN_W'(26);
                            pose_ok <= 1'b0;
                            state   <= LOAD;
                        end
                        ROW: begin
                            left  <= LEN_W'(2*COLS + 1);
                            part  <= 2'd3;          // the row number comes first
                            state <= LOAD;
                        end
                        GO: begin
                            left  <= LEN_W'(2);
                            state <= LOAD;
                        end
                        ERASE:   state <= CHECK;
                        default: ;
                    endcase
                end
                LOAD: if (take) begin
                    sum  <= sum + in_data;
                    left <= left - 1'b1;
                    held <= {in_data, held[15:8]};
                    part <= part + 1'b1;
                    if (ray_we || (kind == ROW && part == 2'd1)) begin
                        part <= '0;
                        at   <= at + 1'b1;
                    end
                    if (kind == ROW && part == 2'd3) begin
                        row <= in_data;
                        // Overwritten from here on, so not good until its sum is.
                        if (int'(in_data) < ROWS) rows_ok[in_data] <= 1'b0;
                    end
                    if (kind == POSE) pose_w <= {in_data, pose_w[13*16-1:8]};
                    if (left == LEN_W'(1)) state <= CHECK;
                end
                CHECK: if (take) begin
                    refuse  <= 1'b0;
                    started <= 1'b0;
                    state   <= ANSWER;
                    if (in_data != sum || (kind == ROW && int'(row) >= ROWS)
                        || (kind == GO && !(camera_ok && pose_ok && erased && (&rows_ok)))) begin
                        refuse      <= 1'b1;
                        bad_request <= 1'b1;
                    end else case (kind)
                        CAMERA:  camera_ok <= 1'b1;
                        POSE:    pose_ok   <= 1'b1;
                        ROW:     rows_ok[row] <= 1'b1;
                        ERASE: begin
                            erase  <= 1'b1;
                            erased <= 1'b1;
                            state  <= WORK;
                        end
                        default: begin
                            go      <= 1'b1;
                            rows_ok <= '0;
                            state   <= WORK;
                        end
                    endcase
                end
                WORK: begin
                    started <= 1'b1;                // busy rises a clock after the pulse
                    sum     <= '0;
                    base    <= '0;
                    word_n  <= '0;
                    if (started && !core_busy) begin
                        if (kind == GO) state <= HEAD;
                        else            state <= ANSWER;
                    end
                end
                ANSWER: if (out_ready) state <= HUNT;
                HEAD: if (out_ready) begin
                    sum     <= '0;
                    n       <= '0;
                    n_valid <= 1'b0;
                    state   <= GATHER;
                end
                GATHER: begin
                    if (!n[6]) n <= n + 1'b1;
                    n_valid <= !n[6];
                    n_was   <= n[5:0];
                    if (n_valid) picked[n_was] <= send;
                    group <= '0;
                    if (n[6] && !n_valid) state <= GROUPS;
                end
                GROUPS: if (out_ready) state <= MASK;
                MASK: begin
                    bit_n <= '0;
                    high  <= 1'b0;
                    if (group[3]) begin
                        base    <= base + (CELL_W+1)'(64);
                        n       <= '0;
                        n_valid <= 1'b0;
                        if (int'(base) == CELLS - 64) state <= TALLY;
                        else                          state <= GATHER;
                    end else if (!groups[group[2:0]]) group <= group + 1'b1;
                    else if (out_ready) state <= FETCH;
                end
                FETCH: state <= DEPTH;      // the depth arrives a clock after its address
                DEPTH: if (!mask[bit_n] || out_ready) begin
                    if (mask[bit_n] && !high) high <= 1'b1;
                    else begin
                        high  <= 1'b0;
                        bit_n <= bit_n + 1'b1;
                        state <= FETCH;
                        if (bit_n == '1) begin
                            group <= group + 1'b1;
                            state <= MASK;
                        end
                    end
                end
                TALLY: if (out_ready) begin
                    word_n <= word_n + 1'b1;
                    if (word_n == 5'd19) state <= TAIL;
                end
                TAIL: if (out_ready) state <= HUNT;
                default: state <= HUNT;
            endcase
            // One lost byte must not leave the two ends out of step for good.
            if ((state == LOAD || state == CHECK) && !take && idle == IDLE_W'(TIMEOUT - 1)) begin
                bad_request <= 1'b1;
                state       <= HUNT;
            end
        end
    end

endmodule
