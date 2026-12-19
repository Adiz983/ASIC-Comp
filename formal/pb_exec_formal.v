// Formal wrapper for src/pb_exec.v (SymbiYosys, see pb_exec.sby). pb_exec is purely combinational, so
// one step with free inputs covers every instruction word and every thread state.
//
// Properties (all from design/isa.md and the header of pb_exec.v):
//   1. A stalled instruction (done = 0) changes nothing but the side-set pins: no register, FIFO strobe,
//      direction or IRQ flag moves.
//   2. FIFO strobes only come from a completed pull / push.
//   3. halt is raised by opcode 5 and by the reserved opcodes 12 to 15, and always with done = 0.
//   4. A pin or pin-direction write only touches its own window: set (set_base, set_count), out
//      (out_base, count) and side-set (side_base, side_count). A neighbouring thread's pins are never
//      changed: the bug class the three-UART test found in the first version.
//   5. The delay field is taken from the instruction word unchanged.
//   6. A set / out / in / mov / ALU instruction leaves the registers it does not name alone.
`default_nettype none

module pb_exec_formal (
    input wire [31:0] instr,
    input wire [8:0]  pc,
    input wire [15:0] x, y,
    input wire [31:0] osr, isr,
    input wire [5:0]  isr_cnt,
    input wire [31:0] crc,
    input wire [15:0] pins, dirs, pins_in,
    input wire [7:0]  irq_flags,
    input wire [3:0]  set_base, out_base, side_base, in_base,
    input wire [2:0]  set_count, side_count,
    input wire        msb,
    input wire [5:0]  word_bits,
    input wire [31:0] crc_poly,
    input wire [5:0]  crc_width,
    input wire        crc_ref,
    input wire        txf_empty, rxf_empty, rxf_full,
    input wire [31:0] txf_head
);
    wire        done, halt, pop_tx, push_rx;
    wire [8:0]  pc_o;
    wire [15:0] x_o, y_o, pins_o, dirs_o;
    wire [31:0] osr_o, isr_o, crc_o;
    wire [5:0]  isr_cnt_o;
    wire [7:0]  irq_o, delay_o;

    pb_exec dut (
        .instr(instr), .pc(pc), .x(x), .y(y), .osr(osr), .isr(isr), .isr_cnt(isr_cnt), .crc(crc),
        .pins(pins), .dirs(dirs), .pins_in(pins_in), .irq_flags(irq_flags),
        .set_base(set_base), .out_base(out_base), .side_base(side_base), .in_base(in_base),
        .set_count(set_count), .side_count(side_count), .msb(msb), .word_bits(word_bits),
        .crc_poly(crc_poly), .crc_width(crc_width), .crc_ref(crc_ref),
        .txf_empty(txf_empty), .rxf_empty(rxf_empty), .rxf_full(rxf_full), .txf_head(txf_head),
        .done(done), .halt(halt), .pop_tx(pop_tx), .push_rx(push_rx),
        .pc_o(pc_o), .x_o(x_o), .y_o(y_o), .pins_o(pins_o), .dirs_o(dirs_o),
        .osr_o(osr_o), .isr_o(isr_o), .isr_cnt_o(isr_cnt_o), .crc_o(crc_o), .irq_o(irq_o),
        .delay_o(delay_o)
    );

    wire [3:0]  op  = instr[31:28];
    wire        sen = instr[19];
    wire [15:0] opr = instr[15:0];
    wire [2:0]  dst = opr[15:13];
    wire [5:0]  n   = opr[5:0];

    // out and in take a count of 1 to 32 (the assembler enforces it)
    always @(*) if (op == 4'd3 || op == 4'd6 || op == 4'd11) assume(n >= 6'd1 && n <= 6'd32);

    // the bit windows, worked out independently in 64 bits
    wire [63:0] side_m = (64'd1 << side_count) - 64'd1;
    wire [63:0] set_m  = (64'd1 << set_count)  - 64'd1;
    wire [63:0] out_m  = (64'd1 << n)          - 64'd1;
    wire [15:0] side_win = sen ? (side_m << side_base) : 16'd0;
    wire [15:0] set_win  = set_m << set_base;
    wire [15:0] out_win  = out_m << out_base;

    wire writes_pins_set  = (op == 4'd2) && (dst == 3'd0);
    wire writes_dirs_set  = (op == 4'd2) && (dst == 3'd1);
    wire writes_pins_out  = (op == 4'd3) && (dst == 3'd0);
    wire writes_dirs_out  = (op == 4'd3) && (dst == 3'd3);

    wire [15:0] pin_win = side_win | (writes_pins_set ? set_win : 16'd0) | (writes_pins_out ? out_win : 16'd0);
    wire [15:0] dir_win = (writes_dirs_set ? set_win : 16'd0) | (writes_dirs_out ? out_win : 16'd0);

    always @(*) begin
        // 1. a stalled instruction changes nothing but the side-set pins
        if (!done) begin
            assert(x_o == x && y_o == y);
            assert(osr_o == osr && isr_o == isr && isr_cnt_o == isr_cnt && crc_o == crc);
            assert(irq_o == irq_flags);
            assert(dirs_o == dirs);
            assert(((pins_o ^ pins) & ~side_win) == 16'd0);
            assert(!pop_tx && !push_rx);
        end
        // 2. FIFO strobes
        if (pop_tx)  assert(done && op == 4'd4);
        if (push_rx) assert(done && op == 4'd7);
        // 3. halt
        assert(halt == (op == 4'd5 || op >= 4'd12));
        if (halt) assert(!done);
        // 4. pin and direction writes stay inside their windows
        assert(((pins_o ^ pins) & ~pin_win) == 16'd0);
        assert(((dirs_o ^ dirs) & ~dir_win) == 16'd0);
        // 5. the delay field
        assert(delay_o == instr[27:20]);
        // 6. registers an instruction does not name stay as they were
        if (op == 4'd2) assert(osr_o == osr && isr_o == isr && crc_o == crc && irq_o == irq_flags);
        if (op == 4'd6) assert(x_o == x && y_o == y && osr_o == osr && crc_o == crc && irq_o == irq_flags);
        if (op == 4'd9) assert(osr_o == osr && isr_o == isr && crc_o == crc && irq_o == irq_flags);
        if (op == 4'd10) assert(x_o == x && y_o == y && osr_o == osr && isr_o == isr && crc_o == crc);
    end

    // the interesting cases exist
    always @(*) begin
        cover(!done && op == 4'd1);
        cover(!done && op == 4'd4);
        cover(!done && op == 4'd7);
        cover(writes_pins_set && sen && (set_win != 16'd0));
        cover(writes_pins_out && n > 6'd8);
        cover(halt && op == 4'd12);
    end
endmodule
