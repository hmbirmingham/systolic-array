// Decides which readings of a frame are worth sending. golden/change_ref.py is the
// same rule in Python and explains it. One 16-bit word of outside memory a cube:
//
//   {last frame touched (10), was that a surface (1), away (3), count (2)}
//
// Pass 1 turns every reading into a point and looks up the cube it is in. Pass 2
// walks from the sensor towards each reading, one step a clock, and looks for
// cubes that should be full. Both use the same path:
//
//   position -> cube number -> near[] -> memory -> decide -> memory
//
// `near` is one bit for each 4x4x4 cubes, on the chip. The walk only stops for the
// memory where that bit is set, which is about one step in twenty-five.
//
// Lengths are half millimetres. The sensor and every point must be within 16 m of
// the middle. Load the readings, slopes and pose while `busy` is low.

module change_points #(
    parameter int COLS = 160,           // a multiple of four
    parameter int ROWS = 120,
    parameter int BX   = 9,             // address bits for each axis
    parameter int BY   = 8,
    parameter int BZ   = 7,
    localparam int CELLS  = COLS * ROWS,
    localparam int CELL_W = $clog2(CELLS),
    localparam int RAY_W  = $clog2(COLS + ROWS),
    localparam int AT_W   = BX + BY + BZ
) (
    input  logic              clk,
    input  logic              rst_n,

    input  logic              depth_we,
    input  logic [CELL_W-1:0] depth_at,
    input  logic [15:0]       depth_in,     // mm, 0 when there is no reading
    input  logic              ray_we,
    input  logic [RAY_W-1:0]  ray_at,       // columns, then rows
    input  logic [17:0]       ray_in,
    input  logic [12*16-1:0]  pose,
    input  logic [15:0]       w,

    input  logic              erase,        // forget the room
    input  logic              go,           // decide about the frame that is loaded
    input  logic [9:0]        now,          // its number
    output logic              busy,

    // The answer, one clock after the address, while not busy.
    input  logic [CELL_W-1:0] read_at,
    output logic [15:0]       read_depth,
    output logic              read_send,

    output logic [31:0]       clocks1,      // spent in each pass
    output logic [31:0]       clocks2,
    output logic [31:0]       steps,        // in pass 2
    output logic [31:0]       reads,
    output logic [31:0]       writes,

    output logic              mem_valid,
    input  logic              mem_ready,
    output logic              mem_write,
    output logic [24:0]       mem_addr,
    output logic [15:0]       mem_wdata,
    input  logic              mem_rvalid,
    input  logic [15:0]       mem_rdata
);

    localparam int SIDE   = 40;
    localparam int KEEP   = 3;
    localparam int LOOKS  = 5;
    localparam int BEHIND = 200;
    localparam int NEAR_W = AT_W - 6;

    typedef enum logic [3:0] {
        IDLE, ERASE, PASS1, SEEK, FETCH, LOOK, MULTIPLY, ADD, AIM, WALK
    } state_t;
    state_t state;
    assign busy = (state != IDLE);

    function automatic logic [NEAR_W-1:0] block(input logic [AT_W-1:0] at);
        block = {at[AT_W-1 -: BX-2], at[BZ+BY-1 -: BY-2], at[BZ-1 -: BZ-2]};
    endfunction

    logic pass1;
    assign pass1 = (state == PASS1);

    // ---------------------------------------------------------------- memories

    logic [15:0] depths [CELLS];
    logic [17:0] rays_x [COLS];
    logic [17:0] rays_y [ROWS];
    logic [1:0]  flags  [CELLS];        // {a usable point, send it}
    logic        near   [1 << NEAR_W];

    logic [CELL_W:0]         cell_n;    // cell being read, or CELLS when done
    logic [$clog2(COLS)-1:0] col;
    logic [$clog2(ROWS)-1:0] row;
    logic [CELL_W-1:0]       cell_at;
    logic [15:0]             depth_q;
    logic signed [17:0]      ray_x, ray_y;
    logic [1:0]              flag_q;

    logic                    flag_we;
    logic [CELL_W-1:0]       flag_at;
    logic [1:0]              flag_in;
    logic                    near_we;
    logic [NEAR_W-1:0]       near_at;

    assign cell_at    = busy ? cell_n[CELL_W-1:0] : read_at;
    assign read_depth = depth_q;
    assign read_send  = flag_q[0];

    // A name of its own, because an index cast from an int is signed.
    logic [$clog2(ROWS)-1:0] ray_row;
    assign ray_row = ($clog2(ROWS))'(int'(ray_at) - COLS);

    always_ff @(posedge clk) begin
        if (depth_we) depths[depth_at] <= depth_in;
        if (ray_we && int'(ray_at) < COLS)  rays_x[ray_at[$clog2(COLS)-1:0]] <= ray_in;
        if (ray_we && int'(ray_at) >= COLS) rays_y[ray_row] <= ray_in;
        if (flag_we) flags[flag_at] <= flag_in;
        if (near_we) near[near_at] <= (state != ERASE);
        depth_q <= depths[cell_at];
        flag_q  <= flags[cell_at];
        ray_x   <= rays_x[col];
        ray_y   <= rays_y[row];
    end

    logic next_cell, to_look, settled;
    always_ff @(posedge clk) begin
        if (!busy || (pass1 && to_look)) begin
            cell_n <= '0;
            col    <= '0;
            row    <= '0;
        end else if (next_cell) begin
            cell_n <= cell_n + 1'b1;
            col    <= col + 1'b1;
            if (int'(col) == COLS - 1) begin
                col <= '0;
                row <= (int'(row) == ROWS - 1) ? '0 : row + 1'b1;
            end
        end
    end

    // ---------------------------------------------------------- pass 1, points

    logic        offer, in_ready, p_valid, p_take;
    logic [15:0] px, py, pz;
    depth_points u_points (
        .clk, .rst_n, .pose, .w,
        .in_z(depth_q), .in_ray_x(ray_x), .in_ray_y(ray_y), .in_valid(offer), .in_ready,
        .out_x(px), .out_y(py), .out_z(pz), .out_valid(p_valid), .out_ready(p_take)
    );

    // The memories answer one clock after cell_n, so offer a cell the clock after.
    always_ff @(posedge clk) begin
        if (!rst_n || !pass1) offer <= 1'b0;
        else if (!offer)      offer <= (int'(cell_n) != CELLS);
        else if (in_ready)    offer <= 1'b0;
    end

    // ---------------------------------------------------------- pass 2, a walk

    // One step is 2 cm of depth: 40 * (m0*ray_x + m1*ray_y + m2), 14 fraction bits.
    logic signed [31:0] start [3], pos [3];
    logic signed [33:0] across [3], down [3];
    logic signed [35:0] sum [3];
    logic signed [25:0] step [3];
    logic signed [16:0] limit, walked;
    logic               more;
    assign more = (state == WALK) && (walked < limit);

    logic adv;                              // the path below moves on
    for (genvar r = 0; r < 3; r++) begin : g_axis
        logic signed [15:0] m0, m1, m2, m3;
        logic signed [41:0] scaled;
        assign m0 = pose[(r*4 + 0)*16 +: 16];
        assign m1 = pose[(r*4 + 1)*16 +: 16];
        assign m2 = pose[(r*4 + 2)*16 +: 16];
        assign m3 = pose[(r*4 + 3)*16 +: 16];
        assign scaled = (42'(sum[r]) <<< 5) + (42'(sum[r]) <<< 3);
        always_ff @(posedge clk) begin
            start[r]  <= m3 * $signed({1'b0, w[14:0]});
            across[r] <= m0 * ray_x;
            down[r]   <= m1 * ray_y;
            sum[r]    <= 36'(across[r]) + 36'(down[r]) + (36'(m2) <<< 16);
            if (state == AIM) begin
                step[r] <= scaled[41:16];
                pos[r]  <= start[r];
            end else if (more && adv) pos[r] <= pos[r] + 32'(step[r]);
        end
    end

    // ------------------------------------------------- the path both passes use

    logic [15:0]     place [3];             // from the corner of the 32 m cube
    logic [31:0]     prod [3];
    logic [3:0]      v;                     // which stages hold something
    logic            missing;
    logic [AT_W-1:0] at3, at4;
    logic            near4;
    logic [CELL_W-1:0] owner;               // the reading this is about

    // 52429 / 2^21 is 1/40, and rounds down right for every 16-bit number.
    always_ff @(posedge clk) if (adv) begin
        place[0] <= pass1 ? {~px[15], px[14:0]} : {~pos[0][29], pos[0][28:14]};
        place[1] <= pass1 ? {~py[15], py[14:0]} : {~pos[1][29], pos[1][28:14]};
        place[2] <= pass1 ? {~pz[15], pz[14:0]} : {~pos[2][29], pos[2][28:14]};
        for (int r = 0; r < 3; r++) prod[r] <= place[r] * 16'd52429;
        at3   <= {prod[0][21 +: BX], prod[1][21 +: BY], prod[2][21 +: BZ]};
        at4   <= at3;
        near4 <= near[block(at3)];
        if (p_take) missing <= (px == 16'h8000);
    end

    typedef enum logic [2:0] {NONE, ASK, WAIT, DECIDE, PUT, DONE} visit_t;
    visit_t      visit;
    logic        stop;
    logic [15:0] word;
    assign stop = v[3] && (pass1 || near4);
    assign adv  = (visit == NONE && !stop) || (visit == DONE);
    // One point at a time: its cube may be the next point's cube too.
    assign p_take = pass1 && p_valid && visit == NONE && v == '0;

    // What to do about the word that came back.
    logic [1:0]  count, count_now;
    logic [2:0]  away, away_now;
    logic [10:0] last, as_surface, as_passed;
    logic        emptied, send, put;
    logic [15:0] word_now;
    assign {last, away, count} = word;
    assign as_surface = {now, 1'b1};
    assign as_passed  = {now, 1'b0};
    assign emptied    = !last[0] && int'(away) == LOOKS;
    always_comb begin
        if (pass1) begin
            count_now = emptied ? 2'd0 : count;
            send      = (last == as_surface) ? (away == 3'd1) : (int'(count_now) < KEEP);
            put       = (last != as_surface);
            away_now  = {2'b0, send};
            word_now  = {as_surface, away_now, count_now + 2'(send)};
        end else begin
            count_now = count;
            send      = (count != '0) && (last != as_surface) && !(emptied && last != as_passed);
            put       = send && (last != as_passed);
            away_now  = (last[0] ? 3'd0 : away) + 3'd1;
            word_now  = {as_passed, away_now, count_now};
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n || !busy) begin
            v     <= '0;
            visit <= NONE;
            owner <= '0;
        end else begin
            if (adv) v <= {v[2:0], pass1 ? p_take : more};
            case (visit)
                NONE: if (stop) begin
                    if (pass1 && missing) visit <= DONE;
                    else                  visit <= ASK;
                end
                ASK:  if (mem_ready) visit <= WAIT;
                WAIT: if (mem_rvalid) begin
                    word  <= mem_rdata;
                    visit <= DECIDE;
                end
                DECIDE: begin
                    if (put) visit <= PUT;
                    else     visit <= DONE;
                end
                PUT:    if (mem_ready) visit <= DONE;
                default: visit <= NONE;
            endcase
            if (pass1) begin
                if (visit == DONE) owner <= owner + 1'b1;
            end else owner <= cell_n[CELL_W-1:0];
        end
    end

    assign flag_we = (visit == DECIDE && (pass1 || send)) || (visit == NONE && stop && pass1 && missing);
    assign flag_at = owner;
    assign flag_in = (visit == DECIDE) ? {1'b1, send} : 2'b00;

    logic [AT_W:0] erased;                  // words asked for so far
    assign near_we   = (state == ERASE) || (visit == DECIDE && pass1 && put && send);
    assign near_at   = (state == ERASE) ? erased[NEAR_W-1:0] : block(at4);
    assign mem_valid = (state == ERASE && !erased[AT_W]) || visit == ASK || visit == PUT;
    assign mem_write = (visit != ASK);
    assign mem_addr  = (state == ERASE) ? 25'(erased[AT_W-1:0]) : 25'(at4);
    assign mem_wdata = (state == ERASE) ? 16'd0 : word_now;

    // ------------------------------------------------------------------- order

    assign settled   = (v == '0) && (visit == NONE);
    assign to_look   = pass1 && visit == DONE && int'(owner) == CELLS - 1;
    assign next_cell = pass1 ? (offer && in_ready)
                             : (state == LOOK && !flag_q[1]) || (state == WALK && !more && settled);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state   <= IDLE;
            erased  <= '0;
            clocks1 <= '0;
            clocks2 <= '0;
            steps   <= '0;
            reads   <= '0;
            writes  <= '0;
            walked  <= '0;
            limit   <= '0;
        end else begin
            if (pass1)                              clocks1 <= clocks1 + 1'b1;
            else if (state != IDLE && state != ERASE) clocks2 <= clocks2 + 1'b1;
            if (more && adv)                        steps   <= steps + 1'b1;
            if (!pass1 && visit == ASK && mem_ready) reads  <= reads + 1'b1;
            if (!pass1 && visit == PUT && mem_ready) writes <= writes + 1'b1;
            case (state)
                IDLE: begin
                    erased <= '0;
                    if (erase) state <= ERASE;
                    else if (go) begin
                        state   <= PASS1;
                        clocks1 <= '0;
                        clocks2 <= '0;
                        steps   <= '0;
                        reads   <= '0;
                        writes  <= '0;
                    end
                end
                ERASE: begin
                    if (erased[AT_W]) state <= IDLE;
                    else if (mem_ready) erased <= erased + 1'b1;
                end
                PASS1:    if (to_look) state <= SEEK;
                SEEK: begin
                    if (int'(cell_n) == CELLS) state <= IDLE;
                    else                       state <= FETCH;
                end
                FETCH:    state <= LOOK;
                LOOK: begin
                    if (flag_q[1]) state <= MULTIPLY;
                    else           state <= SEEK;
                end
                MULTIPLY: state <= ADD;
                ADD:      state <= AIM;
                AIM: begin
                    limit  <= $signed({1'b0, depth_q[14:0], 1'b0}) - 17'(BEHIND);
                    walked <= '0;
                    state  <= WALK;
                end
                WALK: begin
                    if (more && adv) walked <= walked + 17'(SIDE);
                    if (!more && settled) state <= SEEK;
                end
                default: state <= IDLE;
            endcase
        end
    end

endmodule
