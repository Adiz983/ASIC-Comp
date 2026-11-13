// Barrel-processor core, v0.1: ONE thread, issuing every 4th cycle.
// Same schedule as pbsim.SCHED = [0, None, None, None]. The execute logic is in
// pb_exec.v and is kept thread-agnostic so more threads can be added around it.
//
// Timing of one visit (c0 = the cycle where ph == 0):
//   c0  issue: divider/delay bookkeeping; if the thread executes, the fetch
//       address and enable are loaded into the SRAM input registers
//   c1  the macro samples them at the end of the cycle
//   c2  the macro output (sram_dout) holds the instruction; pb_exec decodes it
//       and the thread state is updated at the end of the cycle
//   c3  new state visible (pins change here); next visit is c4
//
// Host registers (cfg_addr, written with cfg_we):
//   0  bit 0 run, bit 1 soft reset (clears thread state and both FIFOs)
//   1  [7:0] div
//   2  [3:0] set_base, [7:4] out_base, [11:8] side_base, [15:12] in_base
//   3  bit 0 msb, [13:8] word_bits (reset value 32)
//   4  [15:0] od (open-drain mask)
// The program is written through prog_* while run = 0.
`default_nettype none

module pb_core (
    input  wire        clk,
    input  wire        rst_n,
    // program memory load (only while run = 0)
    input  wire        prog_we,
    input  wire [8:0]  prog_addr,
    input  wire [31:0] prog_data,
    // host configuration
    input  wire        cfg_we,
    input  wire [3:0]  cfg_addr,
    input  wire [31:0] cfg_data,
    // host FIFOs
    input  wire        txf_push,
    input  wire [31:0] txf_din,
    output wire        txf_full,
    input  wire        rxf_pop,
    output wire [31:0] rxf_dout,
    output wire        rxf_empty,
    // pins
    input  wire [15:0] pins_in,
    output wire [15:0] pins_out,
    output wire [15:0] dirs_out,
    output wire [15:0] od_out,
    // SRAM macro (512 x 32); every output is a flip-flop
    output wire        sram_men,
    output wire        sram_wen,
    output wire        sram_ren,
    output wire [8:0]  sram_addr,
    output wire [31:0] sram_din,
    output wire [31:0] sram_bm,
    input  wire [31:0] sram_dout
);
    // ---- host configuration ----
    reg        run;
    reg [7:0]  div;
    reg [3:0]  set_base, out_base, side_base, in_base;
    reg        msb;
    reg [5:0]  word_bits;
    reg [15:0] od;

    // ---- thread state ----
    reg [8:0]  pc;
    reg [15:0] x, y, pins, dirs;
    reg [31:0] osr, isr;
    reg [5:0]  isr_cnt;
    reg [7:0]  delay;
    reg [7:0]  cnt;
    reg        halted;

    // ---- pipeline ----
    reg [1:0]  ph;
    reg        v1, v2;
    reg        men_q, wen_q, ren_q;
    reg [8:0]  addr_q;
    reg [31:0] din_q;

    wire soft_rst = cfg_we && (cfg_addr == 4'd0) && cfg_data[1];

    // ---- issue ----
    wire       issue_slot = run && (ph == 2'd0) && !halted;
    wire [8:0] cnt_n      = {1'b0, cnt} + 9'd1;
    wire       tick       = issue_slot && !(cnt_n < {1'b0, div});
    wire       issue_exec = tick && (delay == 8'd0);

    // ---- execute ----
    wire        txf_empty, rxf_full;
    wire [31:0] txf_head;
    wire        e_done, e_halt, e_pop, e_push;
    wire [8:0]  e_pc;
    wire [15:0] e_x, e_y, e_pins, e_dirs;
    wire [31:0] e_osr, e_isr;
    wire [5:0]  e_isr_cnt;
    wire [7:0]  e_delay;

    pb_exec u_exec (
        .instr(sram_dout),
        .pc(pc), .x(x), .y(y), .osr(osr), .isr(isr), .isr_cnt(isr_cnt),
        .pins(pins), .dirs(dirs), .pins_in(pins_in),
        .set_base(set_base), .out_base(out_base), .side_base(side_base),
        .in_base(in_base), .msb(msb), .word_bits(word_bits),
        .txf_empty(txf_empty), .rxf_full(rxf_full), .txf_head(txf_head),
        .done(e_done), .halt(e_halt), .pop_tx(e_pop), .push_rx(e_push),
        .pc_o(e_pc), .x_o(e_x), .y_o(e_y), .pins_o(e_pins), .dirs_o(e_dirs),
        .osr_o(e_osr), .isr_o(e_isr), .isr_cnt_o(e_isr_cnt), .delay_o(e_delay)
    );

    pb_fifo #(.W(32), .AW(2)) u_txf (
        .clk(clk), .rst_n(rst_n), .flush(soft_rst),
        .push(txf_push), .din(txf_din),
        .pop(v2 && e_done && e_pop), .dout(txf_head),
        .empty(txf_empty), .full(txf_full)
    );

    pb_fifo #(.W(32), .AW(2)) u_rxf (
        .clk(clk), .rst_n(rst_n), .flush(soft_rst),
        .push(v2 && e_done && e_push), .din(isr),
        .pop(rxf_pop), .dout(rxf_dout),
        .empty(rxf_empty), .full(rxf_full)
    );

    always @(posedge clk) begin
        if (!rst_n) begin
            run <= 1'b0;  div <= 8'd1;
            set_base <= 4'd0; out_base <= 4'd0; side_base <= 4'd0; in_base <= 4'd0;
            msb <= 1'b0;  word_bits <= 6'd32;  od <= 16'd0;
            pc <= 9'd0;  x <= 16'd0;  y <= 16'd0;  pins <= 16'd0;  dirs <= 16'd0;
            osr <= 32'd0;  isr <= 32'd0;  isr_cnt <= 6'd0;
            delay <= 8'd0;  cnt <= 8'd0;  halted <= 1'b0;
            ph <= 2'd0;  v1 <= 1'b0;  v2 <= 1'b0;
            men_q <= 1'b0;  wen_q <= 1'b0;  ren_q <= 1'b0;
            addr_q <= 9'd0;  din_q <= 32'd0;
        end else begin
            // host configuration writes
            if (cfg_we) begin
                case (cfg_addr)
                    4'd0: run <= cfg_data[0];
                    4'd1: div <= cfg_data[7:0];
                    4'd2: begin
                        set_base  <= cfg_data[3:0];
                        out_base  <= cfg_data[7:4];
                        side_base <= cfg_data[11:8];
                        in_base   <= cfg_data[15:12];
                    end
                    4'd3: begin
                        msb       <= cfg_data[0];
                        word_bits <= cfg_data[13:8];
                    end
                    4'd4: od <= cfg_data[15:0];
                    default: ;
                endcase
            end

            // pipeline flags
            ph <= run ? (ph + 2'd1) : 2'd0;
            v1 <= issue_exec;
            v2 <= v1;

            // SRAM input registers: host writes while stopped, fetches while running
            men_q <= 1'b0;  wen_q <= 1'b0;  ren_q <= 1'b0;
            if (!run) begin
                if (prog_we) begin
                    men_q <= 1'b1;  wen_q <= 1'b1;
                    addr_q <= prog_addr;  din_q <= prog_data;
                end
            end else if (issue_exec) begin
                men_q <= 1'b1;  ren_q <= 1'b1;
                addr_q <= pc;
            end

            // issue-time bookkeeping: clock divider and delay countdown
            if (issue_slot) begin
                if (tick) begin
                    cnt <= 8'd0;
                    if (delay != 8'd0) delay <= delay - 8'd1;
                end else begin
                    cnt <= cnt_n[7:0];
                end
            end

            // commit the instruction that is now on sram_dout
            if (v2) begin
                pins <= e_pins;
                dirs <= e_dirs;
                if (e_halt) halted <= 1'b1;
                if (e_done) begin
                    pc <= e_pc;  x <= e_x;  y <= e_y;
                    osr <= e_osr;  isr <= e_isr;  isr_cnt <= e_isr_cnt;
                    delay <= e_delay;
                end
            end

            // soft reset goes last so it wins
            if (soft_rst) begin
                pc <= 9'd0;  x <= 16'd0;  y <= 16'd0;  pins <= 16'd0;  dirs <= 16'd0;
                osr <= 32'd0;  isr <= 32'd0;  isr_cnt <= 6'd0;
                delay <= 8'd0;  cnt <= 8'd0;  halted <= 1'b0;
                ph <= 2'd0;  v1 <= 1'b0;  v2 <= 1'b0;
            end
        end
    end

    assign pins_out  = pins;
    assign dirs_out  = dirs;
    assign od_out    = od;
    assign sram_men  = men_q;
    assign sram_wen  = wen_q;
    assign sram_ren  = ren_q;
    assign sram_addr = addr_q;
    assign sram_din  = din_q;
    assign sram_bm   = 32'hFFFFFFFF;
endmodule
