// Controller for the 16-bit SDRAM on the ULX3S. One word per request.
//
// Every access opens a row, moves one word and closes the row again. That is the
// slow way to stream, but my use is a map of a room, where the next address has
// nothing to do with the last one.
//
// The timing covers every chip the ULX3S has shipped with, up to 100 MHz: CAS
// latency 2, and the slowest figure among them for each wait.
//
// The memory samples on the falling edge of `clk`: the board drives its clock
// pin inverted. Read data comes back a cable's worth later than that, so `late`
// picks when I sample it: 2, 2.5, 3 or 3.5 clocks after the read command leaves.
//
// addr = {column bit 9, row, bank, column}. A 32 MB chip has no column bit 9 and
// ignores it. A 64 MB chip uses it.

module sdram #(
    parameter int CLK_MHZ = 50,
    parameter int INIT_US = 200
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic [1:0]  late,

    // A request is taken when valid and ready are both high.
    input  logic        valid,
    output logic        ready,
    input  logic        write,
    input  logic [24:0] addr,
    input  logic [15:0] wdata,
    // Read data, in the order asked for.
    output logic        rvalid,
    output logic [15:0] rdata,

    output logic        cke,
    output logic [3:0]  cmd,        // {csn, rasn, casn, wen}
    output logic [1:0]  ba,
    output logic [12:0] a,
    output logic [1:0]  dqm,
    output logic [15:0] dq_o,
    output logic        dq_oe,
    input  logic [15:0] dq_i
);

    localparam logic [3:0] NOP = 4'b0111, ACT = 4'b0011, RD = 4'b0101, WR = 4'b0100,
                           PRE = 4'b0010, REF = 4'b0001, MRS = 4'b0000;

    function automatic int clocks(input int ns);
        clocks = (ns * CLK_MHZ + 999) / 1000;
    endfunction
    function automatic int max2(input int x, input int y);
        max2 = (x > y) ? x : y;
    endfunction

    localparam int RP  = clocks(21);
    localparam int RFC = clocks(70);
    localparam int RC  = clocks(70);
    // The row closes itself one clock after a read. Reading no sooner than this
    // keeps it open for its minimum of 45 ns.
    localparam int RCD    = max2(clocks(21), clocks(45) - 1);
    localparam int RD_GAP = max2(1 + RP, RC - RCD);
    localparam int WR_GAP = max2(2 + RP, RC - RCD);
    localparam int INIT   = INIT_US * CLK_MHZ;
    // 8192 rows in 64 ms is one every 7.8 us. 7 leaves room to finish an access.
    localparam int REFI   = 7 * CLK_MHZ;

    typedef enum logic [2:0] {POWER, SETTLE, MODE, IDLE, ACCESS} state_t;
    state_t                    state;
    logic [$clog2(INIT+1)-1:0] cnt;
    logic [3:0]                settle;      // refreshes left before the mode is set
    logic [$clog2(REFI)-1:0]   ref_cnt;
    logic                      ref_due;
    logic                      is_write;
    logic [9:0]                column;
    logic [15:0]               data;

    assign ready = (state == IDLE) && (cnt == '0) && !ref_due;
    assign cke   = 1'b1;

    always_ff @(posedge clk) begin
        cmd   <= NOP;
        dq_oe <= 1'b0;
        if (!rst_n) begin
            state   <= POWER;
            cnt     <= ($bits(cnt))'(INIT);
            settle  <= '0;
            ref_cnt <= '0;
            ref_due <= 1'b0;
            dqm     <= 2'b11;
            ba      <= '0;
            a       <= '0;
        end else begin
            ref_cnt <= ref_cnt + 1'b1;
            if (int'(ref_cnt) == REFI - 1) begin
                ref_cnt <= '0;
                ref_due <= 1'b1;
            end

            if (cnt != '0) cnt <= cnt - 1'b1;
            else case (state)
                POWER: begin
                    cmd    <= PRE;
                    a      <= 13'h0400;             // A10: every bank
                    cnt    <= ($bits(cnt))'(RP - 1);
                    settle <= 4'd8;
                    state  <= SETTLE;
                end
                SETTLE: begin
                    cmd    <= REF;
                    cnt    <= ($bits(cnt))'(RFC - 1);
                    settle <= settle - 1'b1;
                    if (settle == 4'd1) state <= MODE;
                end
                MODE: begin
                    cmd   <= MRS;
                    ba    <= '0;
                    a     <= 13'h0220;              // single writes, CAS 2, one word
                    cnt   <= ($bits(cnt))'(2);
                    state <= IDLE;
                end
                IDLE: begin
                    dqm <= 2'b00;
                    if (ref_due) begin
                        cmd     <= REF;
                        cnt     <= ($bits(cnt))'(RFC - 1);
                        ref_due <= 1'b0;
                    end else if (valid) begin
                        cmd      <= ACT;
                        ba       <= addr[10:9];
                        a        <= addr[23:11];
                        column   <= {addr[24], addr[8:0]};
                        is_write <= write;
                        data     <= wdata;
                        cnt      <= ($bits(cnt))'(RCD - 1);
                        state    <= ACCESS;
                    end
                end
                ACCESS: begin
                    cmd   <= is_write ? WR : RD;
                    a     <= {3'b001, column};      // A10: close the row afterwards
                    dq_oe <= is_write;
                    cnt   <= ($bits(cnt))'((is_write ? WR_GAP : RD_GAP) - 1);
                    state <= IDLE;
                end
                default: state <= POWER;
            endcase
        end
    end
    always_ff @(posedge clk) dq_o <= data;

    // Sample on both edges and keep a short history, then pick one.
    logic [15:0] fall, up0, up1, up2, down0, down1;
    logic [3:0]  reading;
    always_ff @(negedge clk) fall <= dq_i;
    always_ff @(posedge clk) begin
        up0   <= dq_i;
        up1   <= up0;
        up2   <= up1;
        down0 <= fall;
        down1 <= down0;
        reading <= !rst_n ? '0 : {reading[2:0], cmd == RD};
        rvalid  <= rst_n && reading[3];
        case (late)
            2'd0:    rdata <= up2;
            2'd1:    rdata <= down1;
            2'd2:    rdata <= up1;
            default: rdata <= down0;
        endcase
    end

endmodule
