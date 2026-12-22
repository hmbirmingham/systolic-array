// Runs depth_points from a byte stream, one row of the depth image at a time.
//
//   43  slopes, one per column then one per row, 3 bytes each   sum    reply 06
//   50  pose (3x4 int16), w (uint16)                            sum    reply 06
//   44  row number, one uint16 depth in mm per column           sum    reply below
//
//   5A  row number, x y z as int16 half millimetres per column  sum
//   EE  refused: wrong sum, no such row, or no good camera and pose yet
//
// Everything is little-endian. sum is the data bytes modulo 256.
// golden/depth_protocol.py is the same thing in Python.
//
// The slopes and the pose are written over the old ones as they arrive, so each
// is unusable from the first byte of a new one until its sum has been checked.
// A frame of points with half of a new pose would look plausible and be wrong.

module depth_host #(
    parameter int COLS    = 160,        // a multiple of four
    parameter int ROWS    = 120,
    parameter int TIMEOUT = 2_500_000   // clocks without a byte before I give up
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic [7:0] in_data,
    input  logic       in_valid,
    output logic       in_ready,
    output logic [7:0] out_data,
    output logic       out_valid,
    input  logic       out_ready,
    output logic       row_done,        // one cycle, last reply byte accepted
    output logic       bad_request      // one cycle, refused or timed out
);

    localparam int RAYS   = COLS + ROWS;
    localparam int RAY_W  = $clog2(RAYS);
    localparam int COL_W  = $clog2(COLS);
    localparam int LEN_W  = $clog2(3*RAYS + 2*COLS);
    localparam int IDLE_W = $clog2(TIMEOUT);

    localparam logic [7:0] CAMERA = 8'h43, POSE = 8'h50, ROW = 8'h44;
    localparam logic [7:0] ACK = 8'h06, REPLY = 8'h5A, REFUSAL = 8'hEE;

    typedef enum logic [3:0] {
        HUNT, LOAD, CHECK, ANSWER, RAY_Y, KEEP_Y, HEAD, NUMBER, BODY, TAIL
    } state_t;
    state_t state;

    logic [7:0]        kind, sum, row;
    logic [LEN_W-1:0]  left;            // data bytes still to come
    logic [IDLE_W-1:0] idle;
    logic [1:0]        part;            // byte within one slope or depth
    logic [RAY_W-1:0]  at;              // which slope or depth
    logic [15:0]       held;            // its earlier bytes
    logic              camera_ok, pose_ok, refuse;
    logic [13*16-1:0]  pose_w;

    logic take;
    assign in_ready = (state == HUNT) || (state == LOAD) || (state == CHECK);
    assign take     = in_valid && in_ready;

    // ---- Memories. One slope or one depth per word. ----
    logic [17:0]      rays   [RAYS];
    logic [15:0]      depths [COLS];
    logic [17:0]      ray_q;
    logic [15:0]      depth_q;
    logic [RAY_W-1:0] ray_at;
    logic [COL_W:0]   cell_n;           // next cell to give to depth_points
    logic             ray_we, depth_we;

    assign ray_we   = (state == LOAD) && take && kind == CAMERA && part == 2'd2;
    assign depth_we = (state == LOAD) && take && kind == ROW && part == 2'd1;
    assign ray_at   = (state == RAY_Y) ? RAY_W'(COLS + int'(row)) : RAY_W'(cell_n);

    always_ff @(posedge clk) begin
        if (ray_we)   rays[at]               <= {in_data[1:0], held};
        if (depth_we) depths[at[COL_W-1:0]]  <= {in_data, held[15:8]};
        ray_q   <= rays[ray_at];
        depth_q <= depths[cell_n[COL_W-1:0]];
    end

    // ---- The calculation. ----
    logic signed [17:0] ray_y;
    logic               offer, ready, p_valid, p_ready;
    logic [15:0]        px, py, pz;
    logic [2:0]         byte_n;
    logic [COL_W:0]     given;          // points fully sent

    depth_points u_points (
        .clk, .rst_n,
        .pose(pose_w[12*16-1:0]), .w(pose_w[12*16 +: 16]),
        .in_z(depth_q), .in_ray_x(ray_q), .in_ray_y(ray_y),
        .in_valid(offer), .in_ready(ready),
        .out_x(px), .out_y(py), .out_z(pz), .out_valid(p_valid), .out_ready(p_ready)
    );

    assign p_ready = (state == BODY) && out_ready && byte_n == 3'd5;

    logic [47:0] point;
    assign point = {pz, py, px};

    always_comb begin
        case (state)
            ANSWER:  out_data = refuse ? REFUSAL : ACK;
            HEAD:    out_data = REPLY;
            NUMBER:  out_data = row;
            BODY:    out_data = point[byte_n*8 +: 8];
            default: out_data = sum;
        endcase
    end
    assign out_valid = (state == ANSWER) || (state == HEAD) || (state == NUMBER)
                    || (state == BODY && p_valid) || (state == TAIL);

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
            refuse      <= 1'b0;
            pose_w      <= '0;
            ray_y       <= '0;
            cell_n      <= '0;
            offer       <= 1'b0;
            byte_n      <= '0;
            given       <= '0;
            row_done    <= 1'b0;
            bad_request <= 1'b0;
        end else begin
            row_done    <= 1'b0;
            bad_request <= 1'b0;
            idle        <= (state == HUNT || take) ? '0 : idle + 1'b1;
            case (state)
                HUNT: begin
                    sum    <= '0;
                    at     <= '0;
                    part   <= '0;
                    cell_n <= '0;
                    byte_n <= '0;
                    given  <= '0;
                    kind   <= in_data;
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
                        default: ;
                    endcase
                end
                LOAD: if (take) begin
                    sum  <= sum + in_data;
                    left <= left - 1'b1;
                    held <= {in_data, held[15:8]};
                    part <= part + 1'b1;
                    if (ray_we || depth_we) begin
                        part <= '0;
                        at   <= at + 1'b1;
                    end
                    if (kind == ROW && part == 2'd3) row <= in_data;
                    if (kind == POSE) pose_w <= {in_data, pose_w[13*16-1:8]};
                    if (left == LEN_W'(1)) state <= CHECK;
                end
                CHECK: if (take) begin
                    refuse <= 1'b0;
                    if (in_data != sum
                        || (kind == ROW && (!camera_ok || !pose_ok || int'(row) >= ROWS))) begin
                        refuse      <= 1'b1;
                        bad_request <= 1'b1;
                        state       <= ANSWER;
                    end else if (kind == ROW) begin
                        sum   <= '0;
                        state <= RAY_Y;
                    end else begin
                        if (kind == CAMERA) camera_ok <= 1'b1;
                        else                pose_ok   <= 1'b1;
                        state <= ANSWER;
                    end
                end
                ANSWER: if (out_ready) state <= HUNT;
                RAY_Y:  state <= KEEP_Y;
                KEEP_Y: begin
                    ray_y <= ray_q;
                    state <= HEAD;
                end
                HEAD:   if (out_ready) state <= NUMBER;
                NUMBER: if (out_ready) begin
                    sum   <= row;
                    state <= BODY;
                end
                BODY: begin
                    // The memories answer one clock after cell_n, so a cell is
                    // offered on the clock after its address is set.
                    if (!offer) begin
                        offer <= (cell_n != (COL_W+1)'(COLS));
                    end else if (ready) begin
                        offer  <= 1'b0;
                        cell_n <= cell_n + 1'b1;
                    end
                    if (p_valid && out_ready) begin
                        sum    <= sum + out_data;
                        byte_n <= byte_n + 1'b1;
                        if (byte_n == 3'd5) begin
                            byte_n <= '0;
                            given  <= given + 1'b1;
                            if (given == (COL_W+1)'(COLS - 1)) state <= TAIL;
                        end
                    end
                end
                TAIL: if (out_ready) begin
                    row_done <= 1'b1;
                    state    <= HUNT;
                end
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
