/*
 * Copyright (c) 2026 Adiz Fazilov, Jason Evans
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// SPI slave (mode 0, MSB first) that turns host transactions into register
// reads and writes on pb_core's bus. One transaction is 48 clocks with CS_N low:
//
//   clocks  0..7    command byte: bit 7 = 1 write / 0 read, bits 6..0 = address
//   clocks  8..15   turnaround (ignored; lets a read finish)
//   clocks 16..47   32 data bits: written by the host, or read from the chip
//
// A write takes effect when CS_N rises after exactly 48 clocks; a transaction
// that is cut short is ignored. A read happens (with its side effects, like
// popping an RX FIFO) when the command byte completes.
//
// The inputs go through a 2-flop synchroniser, so SCK must be slower than
// clk/10 for reads (MISO changes about 3 clk after a falling edge) and
// slower than clk/6 for writes.
module pb_host (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        sck,
    input  wire        mosi,
    input  wire        cs_n,
    output reg         miso,
    output reg         bus_wr,
    output reg         bus_rd,
    output reg  [6:0]  bus_addr,
    output reg  [31:0] bus_wdata,
    input  wire [31:0] bus_rdata,
    input  wire        bus_rlate_v,
    input  wire [31:0] bus_rlate
);

  reg sck1, sck2, sck3, mosi1, mosi2, cs1, cs2, cs3;
  reg [5:0]  bitcnt;
  reg [6:0]  cmd;
  reg [31:0] wsh;
  reg        is_wr;
  reg [31:0] rd_data;

  wire rise   = sck2 & ~sck3;
  wire fall   = ~sck2 & sck3;
  wire active = ~cs2;
  wire cs_up  = cs2 & ~cs3;
  wire [5:0] ridx = 6'd47 - bitcnt;

  always @(posedge clk) begin
    if (!rst_n) begin
      sck1 <= 1'b0; sck2 <= 1'b0; sck3 <= 1'b0;
      mosi1 <= 1'b0; mosi2 <= 1'b0;
      cs1 <= 1'b1; cs2 <= 1'b1; cs3 <= 1'b1;
      bitcnt <= 6'd0;
      miso <= 1'b0;
      bus_wr <= 1'b0; bus_rd <= 1'b0;
      is_wr <= 1'b0;
      rd_data <= 32'd0;
      bus_addr <= 7'd0; bus_wdata <= 32'd0; cmd <= 7'd0; wsh <= 32'd0;
    end else begin
      sck1 <= sck;  sck2 <= sck1;  sck3 <= sck2;
      mosi1 <= mosi; mosi2 <= mosi1;
      cs1 <= cs_n;  cs2 <= cs1;  cs3 <= cs2;

      bus_wr <= 1'b0;
      bus_rd <= 1'b0;

      if (bus_rd)      rd_data <= bus_rdata;
      if (bus_rlate_v) rd_data <= bus_rlate;

      if (cs_up && bitcnt == 6'd48 && is_wr) begin
        bus_wr    <= 1'b1;
        bus_wdata <= wsh;
      end

      if (!active) begin
        bitcnt <= 6'd0;
        miso   <= 1'b0;
      end else begin
        if (rise) begin
          if (bitcnt != 6'd63) bitcnt <= bitcnt + 6'd1;
          if (bitcnt < 6'd7) cmd <= {cmd[5:0], mosi2};
          if (bitcnt == 6'd7) begin
            bus_addr <= {cmd[5:0], mosi2};
            is_wr    <= cmd[6];
            bus_rd   <= ~cmd[6];
          end
          if (bitcnt >= 6'd16 && bitcnt < 6'd48) wsh <= {wsh[30:0], mosi2};
        end
        // MISO only carries data in the data phase of a read, and is 0 otherwise
        if (fall) miso <= (!is_wr && bitcnt >= 6'd16 && bitcnt < 6'd48) ? rd_data[ridx[4:0]] : 1'b0;
      end
    end
  end

endmodule
