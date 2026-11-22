// Barrel-processor core, v0.2: NT threads share one pipeline and one SRAM
// port. A 16-entry slot table names the thread that issues in each cycle.
// pb_exec.v is thread-agnostic: this file only stores per-thread state and
// feeds the slot's thread into it.
//
// Pipeline (one new instruction per cycle is possible):
//   c0  issue : slot table -> thread; divider/delay bookkeeping; if the thread
//               executes, its pc goes to the SRAM address register
//   c1  the macro samples the address at the end of the cycle
//   c2  the macro output holds the instruction; it is registered into ir and
//       the thread's state is copied into the execute registers (t_*)
//   c3  pb_exec decodes ir and the thread's state is updated at the end of the cycle
//   c4  new state (and pins) visible
// A thread is "busy" from issue until its state update, so a slot table that
// schedules a thread too soon gets a bubble instead of stale state. The spec
// (and the model) require at least 4 slots between visits of the same thread.
//
// Host registers (cfg_addr; thread registers use thread_sel):
//   0  bit 0 run, bit 1 soft reset (clears all thread state and FIFOs)
//   1  [15:0] od (open-drain mask)
//   2  slot table entry: [7:4] index, [3:0] value (bit 3 = idle, [2:0] thread)
//   4  [7:0] div                                   (thread)
//   5  [3:0] set_base, [7:4] out_base, [11:8] side_base, [15:12] in_base (thread)
//   6  [2:0] set_count, [5:3] side_count           (thread)
//   7  bit 0 msb, [13:8] word_bits                 (thread)
//   8  [8:0] start pc                              (thread, only while run = 0)
//   9  [31:0] crc_poly                             (thread; reflected polynomial if crc_ref)
//  10  [5:0] crc_width (1 to 32), bit 8 crc_ref    (thread)
//  11  [7:0] IRQ flags (overwrites all eight)
// The program is written through prog_* while run = 0.
`default_nettype none

module pb_core #(
    parameter NT  = 4,        // threads, at most 8
    parameter FAW = 2         // FIFO depth = 2**FAW words
) (
    input  wire        clk,
    input  wire        rst_n,
    // program memory load (only while run = 0)
    input  wire        prog_we,
    input  wire [8:0]  prog_addr,
    input  wire [31:0] prog_data,
    // host configuration and FIFOs (all use thread_sel)
    input  wire [2:0]  thread_sel,
    input  wire        cfg_we,
    input  wire [3:0]  cfg_addr,
    input  wire [31:0] cfg_data,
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
    integer i;

    // ---- shared state ----
    reg        run;
    reg [15:0] od;
    reg [3:0]  slot_tbl [0:15];
    reg [3:0]  slot_ctr;
    reg [15:0] pins, dirs;
    reg [7:0]  irq_flags;

    // ---- per-thread state and configuration ----
    reg [8:0]    pc        [0:NT-1];
    reg [15:0]   x         [0:NT-1];
    reg [15:0]   y         [0:NT-1];
    reg [31:0]   osr       [0:NT-1];
    reg [31:0]   isr       [0:NT-1];
    reg [5:0]    isr_cnt   [0:NT-1];
    reg [7:0]    delay     [0:NT-1];
    reg [7:0]    cnt       [0:NT-1];
    reg [7:0]    div       [0:NT-1];
    reg [3:0]    set_base  [0:NT-1];
    reg [3:0]    out_base  [0:NT-1];
    reg [3:0]    side_base [0:NT-1];
    reg [3:0]    in_base   [0:NT-1];
    reg [2:0]    set_count [0:NT-1];
    reg [2:0]    side_count[0:NT-1];
    reg [5:0]    word_bits [0:NT-1];
    reg [31:0]   crc_acc   [0:NT-1];
    reg [31:0]   crc_poly  [0:NT-1];
    reg [5:0]    crc_width [0:NT-1];
    reg [NT-1:0] crc_ref;
    reg [NT-1:0] msb;
    reg [NT-1:0] halted;
    reg [NT-1:0] busy;

    // ---- pipeline registers ----
    reg        v1, v2, v3;
    reg [2:0]  tid1, tid2, tid3;
    reg [31:0] ir;               // the instruction, registered out of the SRAM (c3)
    reg        men_q, wen_q, ren_q;
    reg [8:0]  addr_q;
    reg [31:0] din_q;

    wire soft_rst = cfg_we && (cfg_addr == 4'd0) && cfg_data[1];

    // ---- issue ----
    wire [3:0] slot    = slot_tbl[slot_ctr];
    wire [2:0] i_tid   = slot[2:0];
    wire       i_valid = run && !slot[3] && !halted[i_tid] && !busy[i_tid];
    wire [8:0] i_cnt_n = {1'b0, cnt[i_tid]} + 9'd1;
    wire       i_tick  = i_valid && !(i_cnt_n < {1'b0, div[i_tid]});
    wire       i_exec  = i_tick && (delay[i_tid] == 8'd0);

    // ---- execute (thread tid3, instruction in ir) ----
    // Thread state for the instruction in c3, copied in c2 (tid2). A thread has
    // at most one instruction in flight, so its state cannot change in between.
    // This keeps the thread-select fanout and the thread mux out of the execute path.
    reg [8:0]  t_pc;
    reg [15:0] t_x, t_y;
    reg [31:0] t_osr, t_isr;
    reg [5:0]  t_isr_cnt;
    reg [3:0]  t_set_base, t_out_base, t_side_base, t_in_base;
    reg [2:0]  t_set_count, t_side_count;
    reg [5:0]  t_word_bits;
    reg        t_msb;
    reg [31:0] t_crc, t_crc_poly;
    reg [5:0]  t_crc_width;
    reg        t_crc_ref;
    always @(posedge clk) begin
        t_pc <= pc[tid2];  t_x <= x[tid2];  t_y <= y[tid2];
        t_osr <= osr[tid2];  t_isr <= isr[tid2];  t_isr_cnt <= isr_cnt[tid2];
        t_set_base <= set_base[tid2];  t_out_base <= out_base[tid2];
        t_side_base <= side_base[tid2];  t_in_base <= in_base[tid2];
        t_set_count <= set_count[tid2];  t_side_count <= side_count[tid2];
        t_word_bits <= word_bits[tid2];  t_msb <= msb[tid2];
        t_crc <= crc_acc[tid2];  t_crc_poly <= crc_poly[tid2];
        t_crc_width <= crc_width[tid2];  t_crc_ref <= crc_ref[tid2];
    end

    wire [NT-1:0]    txf_empty_v, txf_full_v, rxf_empty_v, rxf_full_v;
    wire [NT*32-1:0] txf_head_v, rxf_dout_v;

    wire        e_done, e_halt, e_pop, e_push;
    wire [8:0]  e_pc;
    wire [15:0] e_x, e_y, e_pins, e_dirs;
    wire [31:0] e_osr, e_isr;
    wire [5:0]  e_isr_cnt;
    wire [31:0] e_crc;
    wire [7:0]  e_irq;
    wire [7:0]  e_delay;

    pb_exec u_exec (
        .instr(ir),
        .pc(t_pc), .x(t_x), .y(t_y), .osr(t_osr), .isr(t_isr), .isr_cnt(t_isr_cnt), .crc(t_crc),
        .pins(pins), .dirs(dirs), .pins_in(pins_in), .irq_flags(irq_flags),
        .set_base(t_set_base), .out_base(t_out_base), .side_base(t_side_base),
        .in_base(t_in_base), .set_count(t_set_count), .side_count(t_side_count),
        .msb(t_msb), .word_bits(t_word_bits),
        .crc_poly(t_crc_poly), .crc_width(t_crc_width), .crc_ref(t_crc_ref),
        .txf_empty(txf_empty_v[tid3]), .rxf_empty(rxf_empty_v[tid3]), .rxf_full(rxf_full_v[tid3]),
        .txf_head(txf_head_v[tid3*32 +: 32]),
        .done(e_done), .halt(e_halt), .pop_tx(e_pop), .push_rx(e_push),
        .pc_o(e_pc), .x_o(e_x), .y_o(e_y), .pins_o(e_pins), .dirs_o(e_dirs),
        .osr_o(e_osr), .isr_o(e_isr), .isr_cnt_o(e_isr_cnt), .crc_o(e_crc), .irq_o(e_irq),
        .delay_o(e_delay)
    );

    genvar g;
    generate
        for (g = 0; g < NT; g = g + 1) begin : thr
            pb_fifo #(.W(32), .AW(FAW)) u_txf (
                .clk(clk), .rst_n(rst_n), .flush(soft_rst),
                .push(txf_push && (thread_sel == g)), .din(txf_din),
                .pop(v3 && (tid3 == g) && e_done && e_pop),
                .dout(txf_head_v[g*32 +: 32]),
                .empty(txf_empty_v[g]), .full(txf_full_v[g])
            );
            pb_fifo #(.W(32), .AW(FAW)) u_rxf (
                .clk(clk), .rst_n(rst_n), .flush(soft_rst),
                .push(v3 && (tid3 == g) && e_done && e_push), .din(t_isr),
                .pop(rxf_pop && (thread_sel == g)),
                .dout(rxf_dout_v[g*32 +: 32]),
                .empty(rxf_empty_v[g]), .full(rxf_full_v[g])
            );
        end
    endgenerate

    assign txf_full  = txf_full_v[thread_sel];
    assign rxf_empty = rxf_empty_v[thread_sel];
    assign rxf_dout  = rxf_dout_v[thread_sel*32 +: 32];

    always @(posedge clk) begin
        if (!rst_n) begin
            run <= 1'b0;  od <= 16'd0;
            slot_ctr <= 4'd0;  pins <= 16'd0;  dirs <= 16'd0;  irq_flags <= 8'd0;
            for (i = 0; i < 16; i = i + 1) slot_tbl[i] <= 4'b1000;   // all idle
            for (i = 0; i < NT; i = i + 1) begin
                pc[i] <= 9'd0;  x[i] <= 16'd0;  y[i] <= 16'd0;
                osr[i] <= 32'd0;  isr[i] <= 32'd0;  isr_cnt[i] <= 6'd0;
                delay[i] <= 8'd0;  cnt[i] <= 8'd0;
                div[i] <= 8'd1;
                set_base[i] <= 4'd0;  out_base[i] <= 4'd0;
                side_base[i] <= 4'd0;  in_base[i] <= 4'd0;
                set_count[i] <= 3'd5;  side_count[i] <= 3'd3;
                word_bits[i] <= 6'd32;
                crc_acc[i] <= 32'd0;  crc_poly[i] <= 32'd0;  crc_width[i] <= 6'd16;
            end
            msb <= {NT{1'b0}};  halted <= {NT{1'b0}};  busy <= {NT{1'b0}};  crc_ref <= {NT{1'b0}};
            v1 <= 1'b0;  v2 <= 1'b0;  v3 <= 1'b0;  tid1 <= 3'd0;  tid2 <= 3'd0;  tid3 <= 3'd0;
            ir <= 32'd0;
            men_q <= 1'b0;  wen_q <= 1'b0;  ren_q <= 1'b0;
            addr_q <= 9'd0;  din_q <= 32'd0;
        end else begin
            // host configuration writes
            if (cfg_we) begin
                case (cfg_addr)
                    4'd0: run <= cfg_data[0];
                    4'd1: od <= cfg_data[15:0];
                    4'd2: slot_tbl[cfg_data[7:4]] <= cfg_data[3:0];
                    4'd4: div[thread_sel] <= cfg_data[7:0];
                    4'd5: begin
                        set_base[thread_sel]  <= cfg_data[3:0];
                        out_base[thread_sel]  <= cfg_data[7:4];
                        side_base[thread_sel] <= cfg_data[11:8];
                        in_base[thread_sel]   <= cfg_data[15:12];
                    end
                    4'd6: begin
                        set_count[thread_sel]  <= cfg_data[2:0];
                        side_count[thread_sel] <= cfg_data[5:3];
                    end
                    4'd7: begin
                        msb[thread_sel]       <= cfg_data[0];
                        word_bits[thread_sel] <= cfg_data[13:8];
                    end
                    4'd8: pc[thread_sel] <= cfg_data[8:0];
                    4'd9: crc_poly[thread_sel] <= cfg_data;
                    4'd10: begin
                        crc_width[thread_sel] <= cfg_data[5:0];
                        crc_ref[thread_sel]   <= cfg_data[8];
                    end
                    4'd11: irq_flags <= cfg_data[7:0];
                    default: ;
                endcase
            end

            // pipeline flags
            slot_ctr <= run ? (slot_ctr + 4'd1) : 4'd0;
            v1   <= i_exec;   tid1 <= i_tid;
            v2   <= v1;       tid2 <= tid1;
            v3   <= v2;       tid3 <= tid2;
            ir   <= sram_dout;

            // SRAM input registers: host writes while stopped, fetches while running
            men_q <= 1'b0;  wen_q <= 1'b0;  ren_q <= 1'b0;
            if (!run) begin
                if (prog_we) begin
                    men_q <= 1'b1;  wen_q <= 1'b1;
                    addr_q <= prog_addr;  din_q <= prog_data;
                end
            end else if (i_exec) begin
                men_q <= 1'b1;  ren_q <= 1'b1;
                addr_q <= pc[i_tid];
            end

            // issue-time bookkeeping: clock divider and delay countdown
            if (i_valid) begin
                if (i_tick) begin
                    cnt[i_tid] <= 8'd0;
                    if (delay[i_tid] != 8'd0) delay[i_tid] <= delay[i_tid] - 8'd1;
                end else begin
                    cnt[i_tid] <= i_cnt_n[7:0];
                end
            end
            if (i_exec) busy[i_tid] <= 1'b1;

            // commit the instruction that is now in ir
            if (v3) begin
                pins <= e_pins;
                dirs <= e_dirs;
                busy[tid3] <= 1'b0;
                if (e_halt) halted[tid3] <= 1'b1;
                if (e_done) begin
                    pc[tid3] <= e_pc;  x[tid3] <= e_x;  y[tid3] <= e_y;
                    osr[tid3] <= e_osr;  isr[tid3] <= e_isr;  isr_cnt[tid3] <= e_isr_cnt;
                    crc_acc[tid3] <= e_crc;  irq_flags <= e_irq;
                    delay[tid3] <= e_delay;
                end
            end

            // soft reset goes last so it wins
            if (soft_rst) begin
                slot_ctr <= 4'd0;  pins <= 16'd0;  dirs <= 16'd0;  irq_flags <= 8'd0;
                for (i = 0; i < NT; i = i + 1) begin
                    pc[i] <= 9'd0;  x[i] <= 16'd0;  y[i] <= 16'd0;
                    osr[i] <= 32'd0;  isr[i] <= 32'd0;  isr_cnt[i] <= 6'd0;  crc_acc[i] <= 32'd0;
                    delay[i] <= 8'd0;  cnt[i] <= 8'd0;
                end
                halted <= {NT{1'b0}};  busy <= {NT{1'b0}};
                v1 <= 1'b0;  v2 <= 1'b0;  v3 <= 1'b0;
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
