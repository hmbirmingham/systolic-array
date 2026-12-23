// Turns depth readings into points in the room, four at a time.
//
//   x = ray_x * z    y = ray_y * z    then the array applies the 3x4 pose
//
// Lengths inside are half millimetres, so a reading in whole millimetres only
// needs a shift. The two ray multiplies are the only multipliers outside the
// array. golden/depth_ref.py is the same arithmetic in Python.
//
// A cell with no reading, or whose point does not fit 16 bits, comes out as
// MISSING in all three coordinates. Without that, a missing reading would look
// like a real point at the sensor's own position.
//
// Nothing here knows about the serial link, so a sensor could drive it directly.
// A group of four takes about 40 clocks. The groups do not overlap.

module depth_points (
    input  logic               clk,
    input  logic               rst_n,
    // Q1.14, 3x4 row-major, and the fourth component of every point (ADR-0002).
    // Both must hold still while points are in flight.
    input  logic [12*16-1:0]   pose,
    input  logic [15:0]        w,
    input  logic [15:0]        in_z,        // mm, 0 when there is no reading
    input  logic signed [17:0] in_ray_x,    // slope, 16 fraction bits
    input  logic signed [17:0] in_ray_y,
    input  logic               in_valid,
    output logic               in_ready,
    output logic [15:0]        out_x,       // half millimetres
    output logic [15:0]        out_y,
    output logic [15:0]        out_z,
    output logic               out_valid,
    input  logic               out_ready
);

    localparam int N       = 4;
    localparam int DATA_W  = 16;
    localparam int ACC_W   = 32;
    localparam int STEPS   = N + 2*(N - 1);     // fill and drain, ADR-0004
    localparam int F_RAY   = 16;
    localparam int F_POSE  = 14;
    localparam logic [15:0] MISSING = 16'h8000;

    typedef enum logic [2:0] {COLLECT, RUN, LATCH, READ, GIVE} state_t;
    state_t state;

    logic [2:0] taken;      // cells accepted into this group
    logic [1:0] slot;       // cell being stored, then point being given
    logic [3:0] step;       // feed step, then result word
    logic [3:0] bad;

    assign in_ready = (state == COLLECT) && !taken[2];

    // ---- Depth to camera point. Two register stages, one cell per clock. ----
    logic               v1, v2, bad1, bad2;
    logic [15:0]        z1, z2;
    logic signed [17:0] rx1, ry1;
    logic signed [33:0] px, py;

    always_ff @(posedge clk) begin
        z1   <= {1'b0, in_z[13:0], 1'b0};
        bad1 <= (in_z == '0) || (in_z[15:14] != '0);
        rx1  <= in_ray_x;
        ry1  <= in_ray_y;
        px   <= rx1 * $signed(z1);
        py   <= ry1 * $signed(z1);
        z2   <= z1;
        bad2 <= bad1;
        if (!rst_n) {v2, v1} <= '0;
        else        {v2, v1} <= {v1, in_valid && in_ready};
    end

    // To nearest, halves up.
    logic signed [33:0] xr, yr;
    assign xr = (px + 34'sd32768) >>> F_RAY;
    assign yr = (py + 34'sd32768) >>> F_RAY;

    logic xy_fits;
    assign xy_fits = (xr >= -34'sd32767) && (xr <= 34'sd32767)
                  && (yr >= -34'sd32767) && (yr <= 34'sd32767);

    // ---- The array. A is the pose, B has one point per column. ----
    logic [4*DATA_W-1:0]   bx, by, bz;          // point j at j*16
    logic [16*DATA_W-1:0]  mat_a, mat_b;
    assign mat_a = {64'd0, pose};
    assign mat_b = {{4{w}}, bz, by, bx};

    logic [N*DATA_W-1:0] a_in, b_in;
    always_comb begin
        a_in = '0;
        b_in = '0;
        for (int e = 0; e < N; e++) begin
            for (int k = 0; k < N; k++) begin
                if (state == RUN && int'(step) == e + k) begin
                    a_in[e*DATA_W +: DATA_W] = mat_a[(e*N + k)*DATA_W +: DATA_W];
                    b_in[e*DATA_W +: DATA_W] = mat_b[(k*N + e)*DATA_W +: DATA_W];
                end
            end
        end
    end

    logic [ACC_W-1:0] result;

    systolic_4x4_top #(.DATA_W(DATA_W), .ACC_W(ACC_W), .N(N)) u_array (
        .clk, .rst_n,
        .en          (state == RUN),
        .clear       (state == RUN && step == '0),
        .a_in_flat   (a_in),
        .b_in_flat   (b_in),
        .read_start  (state == LATCH),
        .result,
        .result_valid(),
        .read_done   ()
    );

    logic signed [32:0] rounded;
    logic               r_fits;
    assign rounded = ($signed({result[ACC_W-1], result}) + 33'sd8192) >>> F_POSE;
    assign r_fits  = (rounded >= -33'sd32767) && (rounded <= 33'sd32767);

    logic [12*DATA_W-1:0] points;               // coordinate r of point c at (r*4 + c)*16

    assign out_valid = (state == GIVE);
    assign out_x = bad[slot] ? MISSING : points[{2'd0, slot}*DATA_W +: DATA_W];
    assign out_y = bad[slot] ? MISSING : points[{2'd1, slot}*DATA_W +: DATA_W];
    assign out_z = bad[slot] ? MISSING : points[{2'd2, slot}*DATA_W +: DATA_W];

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state  <= COLLECT;
            taken  <= '0;
            slot   <= '0;
            step   <= '0;
            bad    <= '0;
            bx     <= '0;
            by     <= '0;
            bz     <= '0;
            points <= '0;
        end else begin
            case (state)
                COLLECT: begin
                    if (in_valid && in_ready) taken <= taken + 1'b1;
                    if (v2) begin
                        bx[slot*DATA_W +: DATA_W] <= xr[15:0];
                        by[slot*DATA_W +: DATA_W] <= yr[15:0];
                        bz[slot*DATA_W +: DATA_W] <= z2;
                        bad[slot]                 <= bad2 || !xy_fits;
                        slot                      <= slot + 1'b1;
                        if (slot == 2'd3) state   <= RUN;
                    end
                end
                RUN: begin
                    step <= step + 1'b1;
                    if (step == 4'(STEPS - 1)) begin
                        step  <= '0;
                        state <= LATCH;
                    end
                end
                LATCH: state <= READ;
                // Sixteen words, one per clock, row-major. The last four are the
                // unused fourth row.
                READ: begin
                    step <= step + 1'b1;
                    if (step[3:2] != 2'd3) begin
                        points[step*DATA_W +: DATA_W] <= rounded[15:0];
                        if (!r_fits) bad[step[1:0]]   <= 1'b1;
                    end
                    if (step == 4'd15) state <= GIVE;
                end
                GIVE: if (out_ready) begin
                    slot <= slot + 1'b1;
                    if (slot == 2'd3) begin
                        taken <= '0;
                        state <= COLLECT;
                    end
                end
                default: state <= COLLECT;
            endcase
        end
    end

endmodule
