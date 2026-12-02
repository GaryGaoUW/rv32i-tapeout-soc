`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 2026/11/7 15:09:00
// Design Name: 
// Module Name: axil_uart
// Project Name: 
// Target Devices: 
// Tool Versions: 
// Description: AXI4-Lite slave UART ("axil" = AXI4-Lite), 8E1 frame
//              Registers (byte offset; only byte 0 is used except DIV):
//                0x00 RX_DATA  RO  head of RX FIFO, a read pops it
//                0x04 TX_DATA  WO  push into TX FIFO (dropped when full)
//                0x08 STAT     RO  status, error bits clear on read
//                0x0C CTRL     WO  commands and interrupt enable
//                0x10 DIV      RW  system clocks per bit, reset DEFAULT_DIV
//
//              STAT bits:
//                [0] rx_valid    RX FIFO not empty
//                [1] rx_full     RX FIFO full
//                [2] tx_empty    TX FIFO empty (1 after reset)
//                [3] tx_full     TX FIFO full
//                [4] irq_en      copy of CTRL[4]
//                [5] rx_overrun  byte received while RX FIFO full  (clear on read)
//                [6] frame_err   stop bit was 0                    (clear on read)
//                [7] parity_err  even parity mismatch              (clear on read)
//                [8] tx_drop     TX_DATA written while TX FIFO full (clear on read)
//                [9] break       line held low for a whole frame   (clear on read)
//
//              CTRL bits:
//                [0] clr_tx      write 1: empty TX FIFO (one-cycle pulse, not stored)
//                [1] clr_rx      write 1: empty RX FIFO (one-cycle pulse, not stored)
//                [4] irq_en      stored; irq_o = irq_en && rx_valid (level)
// 
// Dependencies: sync_fifo
// 
// Revision:
// Revision 0.01 - File Created
// Additional Comments:
// 
//////////////////////////////////////////////////////////////////////////////////


module axil_uart #(
    parameter DATA_WIDTH = 8,
    parameter TX_DEPTH = 16,
    parameter RX_DEPTH = 8,
    parameter DEFAULT_DIV = 217
) (
    // Interface with AXI4-Lite
    input a_clk,
    input a_reset_n,

    // AR
    input  [31:0] s_axil_araddr_i,
    input  [ 2:0] s_axil_arprot_i,   // Ignore for now
    input         s_axil_arvalid_i,
    output        s_axil_arready_o,

    // R
    output reg [31:0] s_axil_rdata_o,
    output     [ 1:0] s_axil_rresp_o,
    output            s_axil_rvalid_o,
    input             s_axil_rready_i,

    // AW
    input  [31:0] s_axil_awaddr_i,
    input  [ 2:0] s_axil_awprot_i,   // Ignore for now
    input         s_axil_awvalid_i,
    output        s_axil_awready_o,

    // W
    input  [31:0] s_axil_wdata_i,
    input  [ 3:0] s_axil_wstrb_i,
    input         s_axil_wvalid_i,
    output        s_axil_wready_o,

    // B
    output [1:0] s_axil_bresp_o,
    output       s_axil_bvalid_o,
    input        s_axil_bready_i,

    // Uart serial ports
    output uart_tx_o,
    input  uart_rx_i,
    output irq_o

);
    // All states for FSM
    localparam s_idle = 2'b00;
    localparam s_write_resp = 2'b01;
    localparam s_read_resp = 2'b10;
    reg [1:0] state;
    reg [1:0] next_state;


    // Practice 3-stages coding habit for FSM
    // Stage 1: Combinational logic to determine next state
    wire ar_done = s_axil_arvalid_i && s_axil_arready_o;
    wire r_done = s_axil_rvalid_o && s_axil_rready_i;
    wire aw_done = s_axil_awvalid_i && s_axil_awready_o;
    wire w_done = s_axil_wvalid_i && s_axil_wready_o;
    wire b_done = s_axil_bvalid_o && s_axil_bready_i;

    always @(*) begin
        // Good convention: preset default values
        next_state = state;
        case (state)
            s_idle: begin
                if (aw_done && w_done) begin
                    next_state = s_write_resp;
                end else if (ar_done) begin
                    next_state = s_read_resp;
                end
            end
            s_read_resp: begin
                if (r_done) begin
                    next_state = s_idle;
                end
            end
            s_write_resp: begin
                if (b_done) begin
                    next_state = s_idle;
                end
            end
            default: begin
                next_state = s_idle;
            end
        endcase
    end

    // Stage 2: Sequential logic to update state (Usually dont change)
    always @(posedge a_clk or negedge a_reset_n) begin
        if (!a_reset_n) begin
            state <= s_idle;
        end else begin
            state <= next_state;
        end
    end

    // Stage 3: Combinational logic to determine outputs

    // Frist time read has higher priority over write, to prevent miss read data (FIFO is full)
    // Afterward round robin decides read/write
    assign s_axil_awready_o = (state == s_idle) && s_axil_awvalid_i && s_axil_wvalid_i && !s_axil_arready_o;
    assign s_axil_wready_o = (state == s_idle) && s_axil_wvalid_i && s_axil_awvalid_i && !s_axil_arready_o;
    assign s_axil_bvalid_o = (state == s_write_resp);

    assign s_axil_arready_o = (state == s_idle) && s_axil_arvalid_i && !(wr_turn && s_axil_awvalid_i && s_axil_wvalid_i);
    assign s_axil_rvalid_o = (state == s_read_resp);

    assign s_axil_rresp_o = 2'b00;
    assign s_axil_bresp_o = 2'b00;

    wire [7:0] wr_offset = {
        s_axil_awaddr_i[7:2], 2'b00  // word aligned, last 2 bits handled by wstrb
    };
    wire [7:0] rd_offset = {
        s_axil_araddr_i[7:2], 2'b00  // word aligned, last 2 bits handled by wstrb
    };
    wire wr_fire = aw_done && w_done;

    // Round Robin for Axil read/write
    reg wr_turn;
    always @(posedge a_clk or negedge a_reset_n) begin
        if (!a_reset_n) begin
            wr_turn <= 1'b0;
        end else if (ar_done && s_axil_awvalid_i && s_axil_wvalid_i) begin
            wr_turn <= 1'b1;
        end else if (wr_fire) begin
            wr_turn <= 1'b0;
        end
    end

    // Registers
    wire [ 7:0] rx_data;
    wire [ 9:0] stat;
    reg  [ 7:0] ctrl;
    reg  [15:0] div;

    // place holder
    assign rx_data = 8'h0;

    always @(posedge a_clk or negedge a_reset_n) begin
        if (!a_reset_n) begin
            // tx_data <= 8'h00;
            ctrl <= 8'h00;
            div  <= DEFAULT_DIV[15:0];
        end else if (wr_fire) begin
            case (wr_offset)
                8'h0C: begin
                    if (s_axil_wstrb_i[0]) ctrl <= s_axil_wdata_i[7:0];
                end
                8'h10: begin
                    // the div write is depends on wstrb, user might use sb instead of sw if the num is small
                    if (s_axil_wstrb_i[0]) div[7:0] <= s_axil_wdata_i[7:0];
                    if (s_axil_wstrb_i[1]) div[15:8] <= s_axil_wdata_i[15:8];
                end
                default: ;
            endcase
        end
    end

    reg [31:0] rd_mux;

    always @(*) begin
        rd_mux = 32'h0;
        case (rd_offset)
            8'h00:   rd_mux = {24'h0, rx_data};
            8'h08:   rd_mux = {22'h0, stat};
            8'h10:   rd_mux = {16'h0, div};
            default: rd_mux = 32'h0;
        endcase
    end

    always @(posedge a_clk) begin
        if (ar_done) s_axil_rdata_o <= rd_mux;
    end

    wire tx_clear = wr_fire && (wr_offset == 8'h0C) && s_axil_wstrb_i[0] && s_axil_wdata_i[0];
    wire tx_push_req = wr_fire && (wr_offset == 8'h04) && s_axil_wstrb_i[0];
    wire tx_pop_req = 1'b0;  // place holder for now
    wire [DATA_WIDTH-1:0] tx_pop_data;
    wire tx_empty;
    wire tx_full;

    sync_fifo #(
        .WIDTH(DATA_WIDTH),
        .DEPTH(TX_DEPTH)
    ) u_tx_sync_fifo (
        .a_clk(a_clk),
        .a_reset_n(a_reset_n),

        .clear_i(tx_clear),
        .push_req_i(tx_push_req),
        .push_data_i(s_axil_wdata_i[7:0]),
        .pop_req_i(tx_pop_req),
        .pop_data_o(tx_pop_data),
        .full_o(tx_full),
        .empty_o(tx_empty)
    );







    assign stat[0] = 1'b0;  // TO DO
    assign stat[1] = 1'b0;
    assign stat[2] = tx_empty;
    assign stat[3] = tx_full;
    assign stat[4] = ctrl[4];  // Interrupt enable
    assign stat[5] = 1'b0;
    assign stat[6] = 1'b0;
    assign stat[7] = 1'b0;
    assign stat[8] = 1'b0;
    assign stat[9] = 1'b0;

endmodule
