/*
 * Copyright (c) 2026 Adiz Fazilov, Jason Evans
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// Combinational execute logic for one instruction of one thread. It mirrors
// the reference model in tools/pbsim.py (see design/isa.md): given the thread
// state and an instruction word, it returns the next state. The caller
// (pb_core) latches the results.
//
// Side-set is applied on every attempt, including a stalled one, and the
// instruction's own pin write wins over it. A stalled instruction (done_o = 0)
// leaves all thread state alone apart from the side-set pins.
module pb_exec (
    input  wire [31:0] instr,
    input  wire [8:0]  pc,
    input  wire [15:0] x,
    input  wire [15:0] y,
    input  wire [31:0] osr,
    input  wire [31:0] isr,
    input  wire [5:0]  isrc,        // bits in the ISR (0..32)
    input  wire [3:0]  set_base,
    input  wire [3:0]  out_base,
    input  wire [3:0]  side_base,
    input  wire [3:0]  in_base,
    input  wire        msb,
    input  wire [5:0]  word_bits,
    input  wire [15:0] pins,        // current pin outputs
    input  wire [15:0] dirs,        // current pin directions
    input  wire [15:0] inp,         // synchronised input pins
    input  wire        tx_empty,
    input  wire [31:0] tx_head,
    input  wire        rx_full,
    output reg  [8:0]  pc_o,
    output reg  [15:0] x_o,
    output reg  [15:0] y_o,
    output reg  [31:0] osr_o,
    output reg  [31:0] isr_o,
    output reg  [5:0]  isrc_o,
    output reg  [15:0] pins_o,
    output reg  [15:0] dirs_o,
    output reg         done_o,      // completed: advance pc, apply delay
    output reg         halt_o,
    output reg         pop_tx_o,
    output reg         push_rx_o
);

  // n ones (n >= 32 gives all ones)
  function [31:0] mask32(input [5:0] n);
    mask32 = (n >= 6'd32) ? 32'hFFFFFFFF : ((32'd1 << n) - 32'd1);
  endfunction

  // Replace `width` bits of v at `base` with the low bits of val; bits that
  // fall outside the 16 pins are dropped.
  function [15:0] put(input [15:0] v, input [3:0] base, input [5:0] width, input [31:0] val);
    reg [31:0] m, s;
    begin
      m = mask32(width) << base;
      s = val << base;
      put = (v & ~m[15:0]) | (s[15:0] & m[15:0]);
    end
  endfunction

  wire [3:0]  op      = instr[31:28];
  wire        side_en = instr[19];
  wire [2:0]  side_v  = instr[18:16];
  wire [15:0] opr     = instr[15:0];
  wire [2:0]  cond    = opr[11:9];
  wire [3:0]  jpin    = opr[15:12];
  wire [2:0]  dsel    = opr[15:13];
  wire [7:0]  imm     = opr[7:0];
  wire [5:0]  cnt6    = opr[5:0];
  wire [5:0]  ncl     = (cnt6 > 6'd32) ? 6'd32 : cnt6;
  wire [5:0]  wb      = (word_bits > 6'd32) ? 6'd32 : word_bits;

  wire [15:0] pins_s = side_en ? put(pins, side_base, 6'd3, {29'd0, side_v}) : pins;

  reg        take;
  reg [5:0]  nn;
  reg [31:0] bits;
  reg [31:0] srcv;
  reg [6:0]  sum;

  always @* begin
    pc_o      = pc + 9'd1;
    x_o       = x;
    y_o       = y;
    osr_o     = osr;
    isr_o     = isr;
    isrc_o    = isrc;
    pins_o    = pins_s;
    dirs_o    = dirs;
    done_o    = 1'b1;
    halt_o    = 1'b0;
    pop_tx_o  = 1'b0;
    push_rx_o = 1'b0;
    take      = 1'b0;
    nn        = 6'd0;
    bits      = 32'd0;
    srcv      = 32'd0;
    sum       = 7'd0;

    case (op)
      4'd0: begin  // jmp
        take = (cond == 3'd0) ? 1'b1 :
               (cond == 3'd1) ? (x != 16'd0) :
               (cond == 3'd2) ? (y != 16'd0) :
               (inp[jpin] == (cond == 3'd3));
        if (cond == 3'd1) x_o = x - 16'd1;
        if (cond == 3'd2) y_o = y - 16'd1;
        if (take) pc_o = opr[8:0];
      end

      4'd1: begin  // wait
        done_o = (inp[opr[3:0]] == opr[4]);
      end

      4'd2: begin  // set
        case (dsel)
          3'd0:    pins_o = put(pins_s, set_base, 6'd5, {24'd0, imm});
          3'd1:    dirs_o = put(dirs, set_base, 6'd5, {24'd0, imm});
          3'd2:    x_o = {8'd0, imm};
          default: y_o = {8'd0, imm};
        endcase
      end

      4'd3: begin  // out
        nn = msb ? ((ncl > wb) ? wb : ncl) : ncl;
        if (msb) begin
          bits  = (osr >> (wb - nn)) & mask32(nn);
          osr_o = (osr << nn) & mask32(wb);
        end else begin
          bits  = osr & mask32(nn);
          osr_o = osr >> nn;
        end
        case (dsel)
          3'd0:    pins_o = put(pins_s, out_base, nn, bits);
          3'd1:    x_o = bits[15:0];
          3'd2:    y_o = bits[15:0];
          3'd3:    dirs_o = put(dirs, out_base, nn, bits);
          default: ;  // null
        endcase
      end

      4'd4: begin  // pull
        if (!tx_empty) begin
          osr_o    = tx_head & mask32(wb);
          pop_tx_o = 1'b1;
        end else begin
          done_o = 1'b0;
        end
      end

      4'd6: begin  // in
        nn = ncl;
        case (dsel)
          3'd0:    srcv = {16'd0, inp} >> in_base;
          3'd1:    srcv = {16'd0, x};
          3'd2:    srcv = {16'd0, y};
          default: srcv = 32'd0;
        endcase
        bits = srcv & mask32(nn);
        isr_o = msb ? ((isr << nn) | bits) : (isr | (bits << isrc));
        sum = {1'b0, isrc} + {1'b0, nn};
        isrc_o = (sum > 7'd32) ? 6'd32 : sum[5:0];
      end

      4'd7: begin  // push
        if (!rx_full) begin
          push_rx_o = 1'b1;
          isr_o     = 32'd0;
          isrc_o    = 6'd0;
        end else begin
          done_o = 1'b0;
        end
      end

      default: begin  // halt (5) and the illegal opcodes 8..15
        halt_o = 1'b1;
        done_o = 1'b0;
      end
    endcase
  end

endmodule
