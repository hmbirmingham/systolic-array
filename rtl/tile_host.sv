// Runs the array one tile at a time from a byte stream.
//
//   request   A5, A (4x4 int16), B (4x4 int16), checksum
//   reply     5A, A*B (4x4 int32), checksum
//   refusal   EE, when the request's checksum is wrong
//
// Matrices are row-major and little-endian. The checksum is the sum of the 64
// data bytes, modulo 256. golden/tile_protocol.py is the same thing in Python.
//
// `systolic_4x4_top` has no guard on `read_start`: a second pulse during a
// readout overwrites it. Here one state machine does everything in turn, so the
// next tile cannot start until the last reply has been sent. in_ready is low in
// the meantime and the caller queues.

module tile_host #(
    // Clocks without a byte before I give up on a half-received request.
    // Without this, one lost byte would leave host and board out of step.
    parameter int TIMEOUT = 2_500_000
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic [7:0] in_data,
    input  logic       in_valid,
    output logic       in_ready,
    output logic [7:0] out_data,
    output logic       out_valid,
    input  logic       out_ready,
    output logic       tile_done,   // one cycle, last reply byte accepted
    output logic       bad_request  // one cycle, wrong checksum or timeout
);

    localparam int N      = 4;
    localparam int DATA_W = 16;
    localparam int ACC_W  = 32;
    localparam int BYTES  = 64;             // both operands, and also the result
    localparam int STEPS  = N + 2*(N - 1);  // fill and drain, ADR-0004
    localparam int IDLE_W = $clog2(TIMEOUT);

    localparam logic [7:0] REQUEST = 8'hA5;
    localparam logic [7:0] REPLY   = 8'h5A;
    localparam logic [7:0] REFUSAL = 8'hEE;

    typedef enum logic [2:0] {HUNT, LOAD, RUN, LATCH, READ, SEND, REFUSE} state_t;
    state_t state;

    // Holds the operands, then the result. They are never both needed: the
    // array has consumed the operands before the first result word comes out.
    logic [BYTES*8-1:0] buffer;
    logic [6:0]         idx;
    logic [3:0]         step;
    logic [7:0]         sum;
    logic [IDLE_W-1:0]  idle;

    // Skewed feed: row i of A is delayed i steps, column j of B is delayed j,
    // and zeros go in outside the tile (ADR-0001).
    logic [N*DATA_W-1:0] a_in, b_in;
    always_comb begin
        a_in = '0;
        b_in = '0;
        for (int e = 0; e < N; e++) begin
            for (int k = 0; k < N; k++) begin
                if (state == RUN && int'(step) == e + k) begin
                    a_in[e*DATA_W +: DATA_W] = buffer[(e*N + k)*DATA_W +: DATA_W];
                    b_in[e*DATA_W +: DATA_W] = buffer[(N*N + k*N + e)*DATA_W +: DATA_W];
                end
            end
        end
    end

    logic [ACC_W-1:0] result;
    logic             result_valid;

    systolic_4x4_top #(.DATA_W(DATA_W), .ACC_W(ACC_W), .N(N)) u_array (
        .clk, .rst_n,
        .en          (state == RUN),
        .clear       (state == RUN && step == '0),
        .a_in_flat   (a_in),
        .b_in_flat   (b_in),
        .read_start  (state == LATCH),
        .result,
        .result_valid,
        .read_done   ()
    );

    assign in_ready  = (state == HUNT) || (state == LOAD);
    assign out_valid = (state == SEND) || (state == REFUSE);

    always_comb begin
        if (state == REFUSE)                  out_data = REFUSAL;
        else if (idx == '0)                   out_data = REPLY;
        else if (idx == 7'(BYTES + 1))        out_data = sum;
        else                                  out_data = buffer[7:0];
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state       <= HUNT;
            buffer      <= '0;
            idx         <= '0;
            step        <= '0;
            sum         <= '0;
            idle        <= '0;
            tile_done   <= 1'b0;
            bad_request <= 1'b0;
        end else begin
            tile_done   <= 1'b0;
            bad_request <= 1'b0;
            case (state)
                HUNT: begin
                    idx  <= '0;
                    sum  <= '0;
                    idle <= '0;
                    step <= '0;
                    if (in_valid && in_data == REQUEST) state <= LOAD;
                end
                LOAD: if (in_valid) begin
                    idle <= '0;
                    if (idx != 7'(BYTES)) begin
                        buffer <= {in_data, buffer[BYTES*8-1:8]};
                        sum    <= sum + in_data;
                        idx    <= idx + 1'b1;
                    end else if (in_data == sum) begin
                        state <= RUN;
                    end else begin
                        bad_request <= 1'b1;
                        state       <= REFUSE;
                    end
                end else if (idle == IDLE_W'(TIMEOUT - 1)) begin
                    bad_request <= 1'b1;
                    state       <= HUNT;
                end else begin
                    idle <= idle + 1'b1;
                end
                RUN: begin
                    step <= step + 1'b1;
                    if (step == 4'(STEPS - 1)) state <= LATCH;
                end
                LATCH: state <= READ;
                // One word per clock and it cannot be paused, so all sixteen go
                // into the buffer before the first one is sent.
                READ: if (result_valid) begin
                    buffer <= {result, buffer[BYTES*8-1:ACC_W]};
                end else begin
                    idx   <= '0;
                    sum   <= '0;
                    state <= SEND;
                end
                SEND: if (out_ready) begin
                    idx <= idx + 1'b1;
                    if (idx == 7'(BYTES + 1)) begin
                        tile_done <= 1'b1;
                        state     <= HUNT;
                    end else if (idx != '0) begin
                        sum    <= sum + buffer[7:0];
                        buffer <= buffer >> 8;
                    end
                end
                REFUSE: if (out_ready) state <= HUNT;
                default: state <= HUNT;
            endcase
        end
    end

endmodule
