`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 2026/11/24 19:44:00
// Design Name: 
// Module Name: sync_fifo
// Project Name: 
// Target Devices: 
// Tool Versions: 
// Description: This is a synchronous FIFO module, combinational FIFO logic, Depth must be power of 2
//              clear_i resets FIFO and have priority over push/pop
//              when full, push is ignored
//              pop is ignored when empty
// 
// Dependencies: 
// 
// Revision:
// Revision 0.01 - File Created
// Additional Comments:
// 
//////////////////////////////////////////////////////////////////////////////////


module sync_fifo #(
    parameter WIDTH = 8,
    parameter DEPTH = 16
) (
    input a_clk,
    input a_reset_n,

    // Control
    input              clear_i,
    // Write
    input              push_req_i,
    input  [WIDTH-1:0] push_data_i,
    // Read
    input              pop_req_i,
    output [WIDTH-1:0] pop_data_o,
    // Status
    output             full_o,
    output             empty_o
);
    localparam _DEPTH_LOG2 = $clog2(DEPTH);

    reg [WIDTH-1:0] fifo_mem[0:DEPTH-1];
    reg [_DEPTH_LOG2:0] wr_ptr;
    reg [_DEPTH_LOG2:0] rd_ptr;

    // Illegal requests (push when full, pop when empty) are dropped here
    wire push_ok = push_req_i && !full_o;
    wire pop_ok = pop_req_i && !empty_o;

    // Separate the pointers update logic with FIFO memory logic
    // Since pointers always need reset, but memory doesn't
    // Reset registers/flip-flops is much more expensive then non-reset registers
    // DFFR using dfxtp in SKY130
    // DFF using dfrtp in SKY130, which is 25-30% cheaper then DFFR :)

    // Write pointer (control, has reset)
    always @(posedge a_clk or negedge a_reset_n) begin
        if (!a_reset_n) begin
            wr_ptr <= {(_DEPTH_LOG2 + 1) {1'b0}};
        end else if (clear_i) begin
            wr_ptr <= {(_DEPTH_LOG2 + 1) {1'b0}};
        end else if (push_ok) begin
            wr_ptr <= wr_ptr + 1'b1;
        end
    end

    // Read pointer (control, has reset)
    always @(posedge a_clk or negedge a_reset_n) begin
        if (!a_reset_n) begin
            rd_ptr <= {(_DEPTH_LOG2 + 1) {1'b0}};
        end else if (clear_i) begin
            rd_ptr <= {(_DEPTH_LOG2 + 1) {1'b0}};
        end else if (pop_ok) begin
            rd_ptr <= rd_ptr + 1'b1;
        end
    end

    // Update memory array (data, no reset; validity comes from the pointers)
    always @(posedge a_clk) begin
        if (push_ok) fifo_mem[wr_ptr[_DEPTH_LOG2-1:0]] <= push_data_i;
    end

    assign pop_data_o = fifo_mem[rd_ptr[_DEPTH_LOG2-1:0]];
    // Full: MSBs differ (push is one lap ahead, overflowed) and rest pointers bits match
    assign full_o = (wr_ptr[_DEPTH_LOG2] ^ rd_ptr[_DEPTH_LOG2]) &&
                    (wr_ptr[_DEPTH_LOG2-1:0] == rd_ptr[_DEPTH_LOG2-1:0]);
    // Empty: pointers match exactly
    assign empty_o = (wr_ptr == rd_ptr);

endmodule
