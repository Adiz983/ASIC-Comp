/*
 * Copyright (c) 2026 Adiz Fazilov, Jason Evans
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// Barrel-threaded protocol emulator core: 8 thread contexts, one shared
// pipeline, a host-written slot table, program memory in an external SRAM.
// See design/isa.md (instruction set) and design/host_interface.md (registers).
//
// Pipeline, for a thread granted a slot in cycle t:
//   t    F1  slot table -> thread, 4-slot rule, divider and delay counters,
//            fetch request registered (req_*)
//   t+1  F2  the SRAM latches the address from req_*
//   t+2  F3  the SRAM output is registered into instr_q
//   t+3  X   pb_exec runs; thread state, pins and FIFOs update at the end
// The same thread can be granted again in t+4, after its state is updated.
// That is why a thread may not be granted twice within 4 slots: the core
// inserts a bubble instead. Pins change 3 cycles after the model's cycle t.
module pb_core (
    input  wire        clk,
    input  wire        rst_n,

    // Host register bus (from pb_host)
    input  wire        bus_wr,
    input  wire        bus_rd,
    input  wire [6:0]  bus_addr,
    input  wire [31:0] bus_wdata,
    output reg  [31:0] bus_rdata,       // value for bus_addr, combinational
    output wire        bus_rlate_v,     // late read data (program memory)
    output wire [31:0] bus_rlate,

    // Pins
    input  wire [15:0] pin_in,          // synchronised inputs
    output wire [15:0] pin_out,
    output wire [15:0] pin_dir,
    output wire [15:0] pin_od,          // open-drain mask

    // Instruction SRAM, every input comes from a flip-flop
    output wire        sram_men,
    output wire        sram_wen,
    output wire        sram_ren,
    output wire [8:0]  sram_addr,
    output wire [31:0] sram_din,
    input  wire [31:0] sram_dout
);

  // ---- Global registers --------------------------------------------------
  reg         run;
  reg  [3:0]  slot_len;                 // slot table length - 1
  reg  [63:0] slot_tbl;                 // 16 x {valid, thread[2:0]}
  reg  [15:0] od;
  reg  [8:0]  prog_addr;
  reg  [9:0]  prog_len;                 // fetches at pc >= prog_len read as halt
  reg  [15:0] pins, dirs;

  assign pin_out = pins;
  assign pin_dir = dirs;
  assign pin_od  = od;

  // ---- Thread state, flattened (one slice per thread) ----------------------
  wire [8*9-1:0]  pc_f;
  wire [8*16-1:0] x_f, y_f;
  wire [8*32-1:0] osr_f, isr_f;
  wire [8*6-1:0]  isrc_f;
  wire [8*16-1:0] pcfg_f, div_f;
  wire [7:0]      msb_f;
  wire [8*6-1:0]  wb_f;
  wire [7:0]      halted_f;
  wire [7:0]      go_ok_f;
  wire [8*32-1:0] txhead_f, rxdout_f;
  wire [7:0]      txempty_f, txfull_f, rxempty_f, rxfull_f;
  wire [8*3-1:0]  txcnt_f, rxcnt_f;

  // ---- F1: slot table, 4-slot rule -----------------------------------------
  reg  [3:0] slot_idx;
  reg  [2:0] rv;                        // valid bits of the last 3 grants
  reg  [8:0] rt;                        // their thread ids

  wire [3:0] entry   = slot_tbl[{slot_idx, 2'b00} +: 4];
  wire       e_v     = entry[3];
  wire [2:0] e_thr   = entry[2:0];
  wire       blocked = (rv[0] && rt[2:0] == e_thr) ||
                       (rv[1] && rt[5:3] == e_thr) ||
                       (rv[2] && rt[8:6] == e_thr);
  wire       granted = run && e_v && !blocked && !halted_f[e_thr];
  wire       exec_go = granted && go_ok_f[e_thr];

  // ---- Pipeline registers --------------------------------------------------
  reg         req_v, req_wr;
  reg  [8:0]  req_a;
  reg  [31:0] req_d;
  reg         p1_v, p2_v, p3_v;
  reg  [2:0]  p1_t, p2_t, p3_t;
  reg  [31:0] instr_q;
  reg         hf1, hf2;                 // forced-halt flag, travels with the fetch
  reg         hr1, hr2, rlate_v_q;
  reg  [31:0] prog_rd_q;

  assign sram_men  = req_v;
  assign sram_wen  = req_v & req_wr;
  assign sram_ren  = req_v & ~req_wr;
  assign sram_addr = req_a;
  assign sram_din  = req_d;
  assign bus_rlate_v = rlate_v_q;
  assign bus_rlate   = prog_rd_q;

  // ---- X: execute ----------------------------------------------------------
  wire [8:0]  ex_pc;
  wire [15:0] ex_x, ex_y;
  wire [31:0] ex_osr, ex_isr;
  wire [5:0]  ex_isrc;
  wire [15:0] ex_pcfg = pcfg_f[p3_t*16 +: 16];
  wire [15:0] ex_pins_o, ex_dirs_o;
  wire [8:0]  pc_o;
  wire [15:0] x_o, y_o;
  wire [31:0] osr_o, isr_o;
  wire [5:0]  isrc_o;
  wire        done_o, halt_o, pop_tx_o, push_rx_o;

  assign ex_pc   = pc_f[p3_t*9 +: 9];
  assign ex_x    = x_f[p3_t*16 +: 16];
  assign ex_y    = y_f[p3_t*16 +: 16];
  assign ex_osr  = osr_f[p3_t*32 +: 32];
  assign ex_isr  = isr_f[p3_t*32 +: 32];
  assign ex_isrc = isrc_f[p3_t*6 +: 6];

  pb_exec ex (
      .instr(instr_q), .pc(ex_pc), .x(ex_x), .y(ex_y), .osr(ex_osr), .isr(ex_isr),
      .isrc(ex_isrc),
      .set_base(ex_pcfg[3:0]), .out_base(ex_pcfg[7:4]), .side_base(ex_pcfg[11:8]),
      .in_base(ex_pcfg[15:12]),
      .msb(msb_f[p3_t]), .word_bits(wb_f[p3_t*6 +: 6]),
      .pins(pins), .dirs(dirs), .inp(pin_in),
      .tx_empty(txempty_f[p3_t]), .tx_head(txhead_f[p3_t*32 +: 32]),
      .rx_full(rxfull_f[p3_t]),
      .pc_o(pc_o), .x_o(x_o), .y_o(y_o), .osr_o(osr_o), .isr_o(isr_o), .isrc_o(isrc_o),
      .pins_o(ex_pins_o), .dirs_o(ex_dirs_o),
      .done_o(done_o), .halt_o(halt_o), .pop_tx_o(pop_tx_o), .push_rx_o(push_rx_o)
  );

  // ---- Per-thread state and FIFOs ----------------------------------------
  genvar t;
  generate
    for (t = 0; t < 8; t = t + 1) begin : th
      reg [8:0]  pc;
      reg [15:0] x, y;
      reg [31:0] osr, isr;
      reg [5:0]  isrc;
      reg [7:0]  delay;
      reg [15:0] cnt, div;
      reg [15:0] pcfg;
      reg        msb;
      reg [5:0]  wb;
      reg        halted;

      wire [15:0] cnt_inc = cnt + 16'd1;
      wire        cnt_lt  = cnt_inc < div;
      wire        f_go    = granted && (e_thr == t);
      wire        x_go    = p3_v && (p3_t == t);
      wire        sel     = (bus_addr[6:3] == (t + 2));
      wire        h_wr    = bus_wr && sel;
      wire        h_rd    = bus_rd && sel;
      wire [2:0]  r       = bus_addr[2:0];

      wire        tx_push  = h_wr && (r == 3'd5);
      wire        tx_flush = h_wr && (r == 3'd0) && bus_wdata[2];
      wire        rx_flush = h_wr && (r == 3'd0) && bus_wdata[3];
      wire        rx_pop   = h_rd && (r == 3'd6);

      wire [31:0] tx_dout, rx_dout;
      wire [2:0]  tx_cnt, rx_cnt;
      wire        tx_full, tx_empty, rx_full, rx_empty;

      pb_fifo #(.W(32), .D(4), .AW(2)) txf (
          .clk(clk), .rst_n(rst_n), .flush(tx_flush),
          .push(tx_push), .din(bus_wdata), .pop(x_go & pop_tx_o),
          .dout(tx_dout), .count(tx_cnt), .full(tx_full), .empty(tx_empty));
      pb_fifo #(.W(32), .D(4), .AW(2)) rxf (
          .clk(clk), .rst_n(rst_n), .flush(rx_flush),
          .push(x_go & push_rx_o), .din(isr), .pop(rx_pop),
          .dout(rx_dout), .count(rx_cnt), .full(rx_full), .empty(rx_empty));

      always @(posedge clk) begin
        if (!rst_n) begin
          pc <= 9'd0; x <= 16'd0; y <= 16'd0; osr <= 32'd0; isr <= 32'd0; isrc <= 6'd0;
          delay <= 8'd0; cnt <= 16'd0; div <= 16'd1; pcfg <= 16'd0; msb <= 1'b0;
          wb <= 6'd32; halted <= 1'b1;
        end else begin
          // F1: divider and delay counters tick on every granted slot
          if (f_go) begin
            if (cnt_lt) cnt <= cnt_inc;
            else begin
              cnt <= 16'd0;
              if (delay != 8'd0) delay <= delay - 8'd1;
            end
          end
          // X: results of the executed instruction
          if (x_go) begin
            x <= x_o; y <= y_o; osr <= osr_o; isr <= isr_o; isrc <= isrc_o;
            if (done_o) begin
              pc    <= pc_o;
              delay <= instr_q[27:20];
            end
            if (halt_o) halted <= 1'b1;
          end
          // Host writes win over everything above
          if (h_wr) begin
            case (r)
              3'd0: begin
                halted <= ~bus_wdata[0];
                if (bus_wdata[1]) begin
                  x <= 16'd0; y <= 16'd0; osr <= 32'd0; isr <= 32'd0; isrc <= 6'd0;
                  delay <= 8'd0; cnt <= 16'd0;
                end
              end
              3'd1: pc   <= bus_wdata[8:0];
              3'd2: div  <= bus_wdata[15:0];
              3'd3: pcfg <= bus_wdata[15:0];
              3'd4: begin msb <= bus_wdata[0]; wb <= bus_wdata[6:1]; end
              default: ;
            endcase
          end
        end
      end

      assign pc_f[t*9 +: 9]       = pc;
      assign x_f[t*16 +: 16]      = x;
      assign y_f[t*16 +: 16]      = y;
      assign osr_f[t*32 +: 32]    = osr;
      assign isr_f[t*32 +: 32]    = isr;
      assign isrc_f[t*6 +: 6]     = isrc;
      assign pcfg_f[t*16 +: 16]   = pcfg;
      assign div_f[t*16 +: 16]    = div;
      assign msb_f[t]             = msb;
      assign wb_f[t*6 +: 6]       = wb;
      assign halted_f[t]          = halted;
      assign go_ok_f[t]           = !cnt_lt && (delay == 8'd0);
      assign txhead_f[t*32 +: 32] = tx_dout;
      assign rxdout_f[t*32 +: 32] = rx_dout;
      assign txempty_f[t]         = tx_empty;
      assign txfull_f[t]          = tx_full;
      assign rxempty_f[t]         = rx_empty;
      assign rxfull_f[t]          = rx_full;
      assign txcnt_f[t*3 +: 3]    = tx_cnt;
      assign rxcnt_f[t*3 +: 3]    = rx_cnt;
    end
  endgenerate

  // ---- Host register read mux ----------------------------------------------
  wire [3:0] ablk   = bus_addr[6:3];
  wire       in_thr = (ablk >= 4'd2) && (ablk <= 4'd9);
  wire [2:0] tsel   = ablk[2:0] - 3'd2;
  wire [2:0] rsel   = bus_addr[2:0];

  always @* begin
    bus_rdata = 32'd0;
    if (in_thr) begin
      case (rsel)
        3'd0: bus_rdata = {25'd0, rxcnt_f[tsel*3 +: 3], txcnt_f[tsel*3 +: 3], ~halted_f[tsel]};
        3'd1: bus_rdata = {23'd0, pc_f[tsel*9 +: 9]};
        3'd2: bus_rdata = {16'd0, div_f[tsel*16 +: 16]};
        3'd3: bus_rdata = {16'd0, pcfg_f[tsel*16 +: 16]};
        3'd4: bus_rdata = {25'd0, wb_f[tsel*6 +: 6], msb_f[tsel]};
        3'd6: bus_rdata = rxdout_f[tsel*32 +: 32];
        3'd7: bus_rdata = {y_f[tsel*16 +: 16], x_f[tsel*16 +: 16]};
        default: ;
      endcase
    end else begin
      case (bus_addr)
        7'h00: bus_rdata = {31'd0, run};
        7'h01: bus_rdata = {28'd0, slot_len};
        7'h02: bus_rdata = slot_tbl[31:0];
        7'h03: bus_rdata = slot_tbl[63:32];
        7'h04: bus_rdata = {16'd0, od};
        7'h05: bus_rdata = {23'd0, prog_addr};
        7'h07: bus_rdata = {8'd0, txfull_f, ~rxempty_f, ~halted_f};
        7'h08: bus_rdata = {16'd0, pins};
        7'h09: bus_rdata = {16'd0, dirs};
        7'h0A: bus_rdata = {16'd0, pin_in};
        7'h0B: bus_rdata = 32'h5042_0001;
        7'h0C: bus_rdata = {22'd0, prog_len};
        default: ;
      endcase
    end
  end

  // ---- Host program memory access (only while the slot machine is stopped) ---
  wire h_prog_wr = bus_wr && (bus_addr == 7'h06);
  wire h_prog_rd = bus_rd && (bus_addr == 7'h06);

  // ---- Sequential logic --------------------------------------------------
  always @(posedge clk) begin
    if (!rst_n) begin
      run <= 1'b0; slot_len <= 4'd0; slot_tbl <= 64'd0; od <= 16'd0; prog_addr <= 9'd0; prog_len <= 10'd0;
      pins <= 16'd0; dirs <= 16'd0;
      slot_idx <= 4'd0; rv <= 3'd0;
      req_v <= 1'b0; req_wr <= 1'b0;
      p1_v <= 1'b0; p2_v <= 1'b0; p3_v <= 1'b0;
      hr1 <= 1'b0; hr2 <= 1'b0; rlate_v_q <= 1'b0;
    end else begin
      // slot machine
      if (!run) begin
        slot_idx <= 4'd0;
        rv       <= 3'd0;
      end else begin
        slot_idx <= (slot_idx == slot_len) ? 4'd0 : slot_idx + 4'd1;
        rv       <= {rv[1:0], granted};
        rt       <= {rt[5:0], e_thr};
      end

      // fetch request, or a host access to the program memory
      req_v <= 1'b0;
      if (exec_go) begin
        req_v  <= 1'b1;
        req_wr <= 1'b0;
        req_a  <= pc_f[e_thr*9 +: 9];
      end else if (!run && (h_prog_wr || h_prog_rd)) begin
        req_v  <= 1'b1;
        req_wr <= h_prog_wr;
        req_a  <= prog_addr;
        req_d  <= bus_wdata;
      end

      // pipeline control
      p1_v <= exec_go;
      p1_t <= e_thr;
      p2_v <= p1_v;
      p2_t <= p1_t;
      p3_v <= p2_v;
      p3_t <= p2_t;
      // The SRAM powers up with arbitrary contents, so anything at or beyond prog_len
      // is replaced by halt (opcode 5) instead of being executed.
      hf1 <= ({1'b0, pc_f[e_thr*9 +: 9]} >= prog_len);
      hf2 <= hf1;
      instr_q <= hf2 ? 32'h5000_0000 : sram_dout;

      // late read data for the host
      hr1 <= h_prog_rd && !run;
      hr2 <= hr1;
      rlate_v_q <= hr2;
      if (hr2) prog_rd_q <= sram_dout;

      // pins and directions
      if (p3_v) begin
        pins <= ex_pins_o;
        dirs <= ex_dirs_o;
      end

      // host register writes
      if (bus_wr) begin
        case (bus_addr)
          7'h00: run <= bus_wdata[0];
          7'h01: slot_len <= bus_wdata[3:0];
          7'h02: slot_tbl[31:0] <= bus_wdata;
          7'h03: slot_tbl[63:32] <= bus_wdata;
          7'h04: od <= bus_wdata[15:0];
          7'h05: prog_addr <= bus_wdata[8:0];
          7'h0C: prog_len <= bus_wdata[9:0];
          default: ;
        endcase
      end
      if ((h_prog_wr || h_prog_rd) && !run) prog_addr <= prog_addr + 9'd1;
    end
  end

endmodule
