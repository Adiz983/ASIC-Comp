/*
 * Copyright (c) 2026 Adiz Fazilov, Jason Evans
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// Small synchronous FIFO (D must be 2**AW). The head word is always on dout,
// and reads as zero while the FIFO is empty. Push on a full FIFO and pop on an
// empty one are ignored; the callers check full/empty first and stall.
module pb_fifo #(
    parameter W  = 32,
    parameter D  = 4,
    parameter AW = 2
) (
    input  wire          clk,
    input  wire          rst_n,
    input  wire          flush,
    input  wire          push,
    input  wire [W-1:0]  din,
    input  wire          pop,
    output wire [W-1:0]  dout,
    output wire [AW:0]   count,
    output wire          full,
    output wire          empty
);

  reg [W-1:0] mem[0:D-1];
  reg [AW-1:0] wp, rp;
  reg [AW:0] cnt;

  assign full  = (cnt == D);
  assign empty = (cnt == 0);
  assign count = cnt;
  assign dout  = empty ? {W{1'b0}} : mem[rp];

  wire do_push = push && !full;
  wire do_pop = pop && !empty;

  always @(posedge clk) begin
    if (!rst_n || flush) begin
      wp  <= 0;
      rp  <= 0;
      cnt <= 0;
    end else begin
      if (do_push) begin
        mem[wp] <= din;
        wp <= wp + 1'b1;
      end
      if (do_pop) rp <= rp + 1'b1;
      cnt <= cnt + {{AW{1'b0}}, do_push} - {{AW{1'b0}}, do_pop};
    end
  end

endmodule
