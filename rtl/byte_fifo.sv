// Byte FIFO, one clock. The oldest byte is on `rd_data` whenever `rd_valid`.
// A write while full is dropped and reported; what is already queued is safe.

module byte_fifo #(
    parameter int DEPTH = 256
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic [7:0] wr_data,
    input  logic       wr_valid,
    output logic       overrun,
    output logic [7:0] rd_data,
    output logic       rd_valid,
    input  logic       rd_ready
);

    localparam int PTR_W = $clog2(DEPTH);

    logic [7:0]     mem [DEPTH];
    logic [PTR_W:0] wr_ptr, rd_ptr;
    logic           full;

    assign full     = (wr_ptr == {~rd_ptr[PTR_W], rd_ptr[PTR_W-1:0]});
    assign rd_valid = (wr_ptr != rd_ptr);
    assign rd_data  = mem[rd_ptr[PTR_W-1:0]];
    assign overrun  = wr_valid && full;

    always_ff @(posedge clk) begin
        if (wr_valid && !full) mem[wr_ptr[PTR_W-1:0]] <= wr_data;
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            wr_ptr <= '0;
            rd_ptr <= '0;
        end else begin
            if (wr_valid && !full)    wr_ptr <= wr_ptr + 1'b1;
            if (rd_valid && rd_ready) rd_ptr <= rd_ptr + 1'b1;
        end
    end

endmodule
