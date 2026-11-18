// Combinational execute stage for one instruction (ISA, design/isa.md).
// It mirrors run() in tools/pbsim.py: if you change one, change the other.
// Outputs are the thread's next state if the instruction completes (done).
// A stalled instruction (done = 0) changes nothing except the side-set pins.
`default_nettype none

module pb_exec (
    input  wire [31:0] instr,
    // thread state
    input  wire [8:0]  pc,
    input  wire [15:0] x,
    input  wire [15:0] y,
    input  wire [31:0] osr,
    input  wire [31:0] isr,
    input  wire [5:0]  isr_cnt,
    input  wire [31:0] crc,
    input  wire [15:0] pins,
    input  wire [15:0] dirs,
    input  wire [15:0] pins_in,
    input  wire [7:0]  irq_flags,
    // thread configuration
    input  wire [3:0]  set_base,
    input  wire [3:0]  out_base,
    input  wire [3:0]  side_base,
    input  wire [3:0]  in_base,
    input  wire [2:0]  set_count,
    input  wire [2:0]  side_count,
    input  wire        msb,
    input  wire [5:0]  word_bits,
    input  wire [31:0] crc_poly,
    input  wire [5:0]  crc_width,
    input  wire        crc_ref,
    // FIFO status
    input  wire        txf_empty,
    input  wire        rxf_empty,
    input  wire        rxf_full,
    input  wire [31:0] txf_head,
    // results
    output reg         done,
    output reg         halt,
    output reg         pop_tx,
    output reg         push_rx,
    output reg  [8:0]  pc_o,
    output reg  [15:0] x_o,
    output reg  [15:0] y_o,
    output reg  [15:0] pins_o,
    output reg  [15:0] dirs_o,
    output reg  [31:0] osr_o,
    output reg  [31:0] isr_o,
    output reg  [5:0]  isr_cnt_o,
    output reg  [31:0] crc_o,
    output reg  [7:0]  irq_o,
    output wire [7:0]  delay_o
);
    function [31:0] mask;          // n low bits set (n = 32 gives all ones)
        input [5:0] n;
        begin
            mask = (32'd1 << n) - 32'd1;
        end
    endfunction

    function [15:0] put;           // write the low `width` bits of val at `base`
        input [15:0] v;
        input [3:0]  base;
        input [5:0]  width;
        input [31:0] val;
        reg   [31:0] m;
        begin
            m   = (mask(width) << base) & 32'h0000FFFF;
            put = (v & ~m[15:0]) | ((val << base) & m[15:0]);
        end
    endfunction

    function [31:0] rev32;         // bit reverse
        input [31:0] v;
        integer k;
        begin
            for (k = 0; k < 32; k = k + 1) rev32[k] = v[31 - k];
        end
    endfunction

    // Feed cnt (1 to 8) bits into a CRC register, one bit at a time.
    // refl: reflected register (poly is the reflected polynomial).
    // Bits go in the order they shift out of the OSR: bit 0 first, or bit cnt-1 first with msbf.
    function [31:0] crc_step;
        input [31:0] c0;
        input [7:0]  bits;
        input [3:0]  cnt;
        input        msbf;
        input        refl;
        input [31:0] poly;
        input [5:0]  wdt;
        reg   [31:0] c, m, p;
        reg          b, fb;
        integer      i;
        begin
            m = (wdt >= 6'd32) ? 32'hFFFFFFFF : ((32'd1 << wdt) - 32'd1);
            p = poly & m;
            c = c0 & m;
            for (i = 0; i < 8; i = i + 1) begin
                if (i < cnt) begin
                    b = msbf ? bits[cnt - 1 - i] : bits[i];
                    if (refl) begin
                        fb = c[0] ^ b;
                        c  = (c >> 1) ^ (fb ? p : 32'd0);
                    end else begin
                        fb = c[wdt - 1] ^ b;
                        c  = ((c << 1) & m) ^ (fb ? p : 32'd0);
                    end
                end
            end
            crc_step = c & m;
        end
    endfunction

    wire [3:0]  op     = instr[31:28];
    wire        sen    = instr[19];
    wire [2:0]  sval   = instr[18:16];
    wire [15:0] opr    = instr[15:0];
    wire [2:0]  dst    = opr[15:13];
    wire [5:0]  n      = opr[5:0];
    wire [8:0]  jaddr  = opr[8:0];
    wire [2:0]  cnd    = opr[11:9];
    wire        pinbit = pins_in[opr[15:12]];

    assign delay_o = instr[27:20];

    wire [15:0] pins_s = sen ? put(pins, side_base, {3'd0, side_count}, {29'd0, sval}) : pins;

    wire [31:0] m_n  = mask(n);
    wire [31:0] m_wb = mask(word_bits);

    wire [31:0] out_bits = msb ? ((osr >> (word_bits - n)) & m_n) : (osr & m_n);
    wire [31:0] out_osr  = msb ? ((osr << n) & m_wb) : (osr >> n);

    wire [31:0] in_src = (dst == 3'd0) ? ({16'd0, pins_in} >> in_base) :
                         (dst == 3'd1) ? {16'd0, x} :
                         (dst == 3'd2) ? {16'd0, y} : 32'd0;
    wire [31:0] in_bits = in_src & m_n;
    wire [6:0]  cnt_sum = {1'b0, isr_cnt} + {1'b0, n};

    // mov: [15:13] destination, [12:10] source, [9:8] operation (none, invert, reverse)
    wire [31:0] cmask = (crc_width >= 6'd32) ? 32'hFFFFFFFF : ((32'd1 << crc_width) - 32'd1);
    wire [5:0]  rsh   = 6'd32 - crc_width;
    wire [2:0]  msrc  = opr[12:10];
    wire [1:0]  mop   = opr[9:8];
    wire [31:0] mv_raw = (msrc == 3'd0) ? {16'd0, x} :
                         (msrc == 3'd1) ? {16'd0, y} :
                         (msrc == 3'd2) ? osr :
                         (msrc == 3'd3) ? isr :
                         (msrc == 3'd4) ? (crc & cmask) :
                         (msrc == 3'd5) ? ({16'd0, pins_in} >> in_base) :
                         (msrc == 3'd6) ? 32'd0 :
                                          {30'd0, ~rxf_empty, txf_empty};
    wire [31:0] mv = (mop == 2'd1) ? ((msrc == 3'd4) ? (~mv_raw & cmask) : ~mv_raw) :
                     (mop == 2'd2) ? ((msrc == 3'd4) ? (rev32(mv_raw & cmask) >> rsh) : rev32(mv_raw)) :
                     mv_raw;

    // alu on x and y: [15:13] function, [12] destination, [11:10] source (x, y, imm), [7:0] imm
    wire [15:0] a_d = opr[12] ? y : x;
    wire [15:0] a_s = (opr[11:10] == 2'd0) ? x : (opr[11:10] == 2'd1) ? y : {8'd0, opr[7:0]};
    reg  [15:0] a_r;
    always @* begin
        case (opr[15:13])
            3'd0:    a_r = a_d + a_s;
            3'd1:    a_r = a_d - a_s;
            3'd2:    a_r = a_d & a_s;
            3'd3:    a_r = a_d | a_s;
            3'd4:    a_r = a_d ^ a_s;
            3'd5:    a_r = a_d << a_s[3:0];
            3'd6:    a_r = a_d >> a_s[3:0];
            default: a_r = a_s;
        endcase
    end

    // crc: [15:13] source (osr, x, y, pins, null), [5:0] bit count 1 to 8
    wire [31:0] crc_in = (dst == 3'd0) ? out_bits :
                         (dst == 3'd1) ? ({16'd0, x} & m_n) :
                         (dst == 3'd2) ? ({16'd0, y} & m_n) :
                         (dst == 3'd3) ? (({16'd0, pins_in} >> in_base) & m_n) : 32'd0;
    wire [31:0] crc_next = crc_step(crc, crc_in[7:0], n[3:0], msb, crc_ref, crc_poly, crc_width);

    always @* begin
        done      = 1'b1;
        halt      = 1'b0;
        pop_tx    = 1'b0;
        push_rx   = 1'b0;
        pc_o      = pc + 9'd1;
        x_o       = x;
        y_o       = y;
        pins_o    = pins_s;
        dirs_o    = dirs;
        osr_o     = osr;
        isr_o     = isr;
        isr_cnt_o = isr_cnt;
        crc_o     = crc;
        irq_o     = irq_flags;

        case (op)
            4'd0: begin                                   // jmp
                case (cnd)
                    3'd0: pc_o = jaddr;
                    3'd1: begin
                        if (x != 16'd0) pc_o = jaddr;
                        x_o = x - 16'd1;
                    end
                    3'd2: begin
                        if (y != 16'd0) pc_o = jaddr;
                        y_o = y - 16'd1;
                    end
                    3'd3: if (pinbit)         pc_o = jaddr;
                    3'd4: if (!pinbit)        pc_o = jaddr;
                    3'd5: if (x == 16'd0)     pc_o = jaddr;
                    3'd6: if (y == 16'd0)     pc_o = jaddr;
                    default: if (x != y)      pc_o = jaddr;
                endcase
            end
            4'd1: begin                                   // wait
                if (opr[5]) begin                         // IRQ flag; waiting for 1 clears it
                    done = (irq_flags[opr[2:0]] == opr[4]);
                    if (done && opr[4]) irq_o[opr[2:0]] = 1'b0;
                end else begin
                    done = (pins_in[opr[3:0]] == opr[4]);
                end
            end
            4'd2: begin                                   // set
                case (dst)
                    3'd0:    pins_o = put(pins_s, set_base, {3'd0, set_count}, {24'd0, opr[7:0]});
                    3'd1:    dirs_o = put(dirs,   set_base, {3'd0, set_count}, {24'd0, opr[7:0]});
                    3'd2:    x_o = {8'd0, opr[7:0]};
                    default: y_o = {8'd0, opr[7:0]};
                endcase
            end
            4'd3: begin                                   // out
                osr_o = out_osr;
                case (dst)
                    3'd0: pins_o = put(pins_s, out_base, n, out_bits);
                    3'd1: x_o = out_bits[15:0];
                    3'd2: y_o = out_bits[15:0];
                    3'd3: dirs_o = put(dirs, out_base, n, out_bits);
                    default: ;
                endcase
            end
            4'd4: begin                                   // pull
                if (txf_empty) done = 1'b0;
                else begin
                    osr_o  = txf_head & m_wb;
                    pop_tx = 1'b1;
                end
            end
            4'd5: begin                                   // halt
                done = 1'b0;
                halt = 1'b1;
            end
            4'd6: begin                                   // in
                if (msb) isr_o = (isr << n) | in_bits;
                else     isr_o = isr | (in_bits << isr_cnt);
                isr_cnt_o = (cnt_sum > 7'd32) ? 6'd32 : cnt_sum[5:0];
            end
            4'd7: begin                                   // push (stalls if the RX FIFO is full)
                if (rxf_full) done = 1'b0;
                else begin
                    push_rx   = 1'b1;
                    isr_o     = 32'd0;
                    isr_cnt_o = 6'd0;
                end
            end
            4'd8: begin                                   // mov
                case (dst)
                    3'd0: x_o = mv[15:0];
                    3'd1: y_o = mv[15:0];
                    3'd2: osr_o = mv & m_wb;
                    3'd3: begin
                        isr_o     = mv;
                        isr_cnt_o = 6'd0;
                    end
                    3'd4: crc_o = mv & cmask;
                    default: ;
                endcase
            end
            4'd9: begin                                   // alu
                if (opr[12]) y_o = a_r;
                else         x_o = a_r;
            end
            4'd10: begin                                  // irq
                case (opr[5:4])
                    2'd0: irq_o[opr[2:0]] = 1'b1;
                    2'd1: irq_o[opr[2:0]] = 1'b0;
                    default: ;
                endcase
            end
            4'd11: begin                                  // crc
                if (dst == 3'd0) osr_o = out_osr;
                crc_o = crc_next;
            end
            default: begin                                // illegal opcode: stop the thread
                done = 1'b0;
                halt = 1'b1;
            end
        endcase

        if (!done) begin
            pins_o = pins_s;
            dirs_o = dirs;
        end
    end
endmodule
