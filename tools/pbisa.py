#!/usr/bin/env python3
"""Directed conformance tests for the reference model (stdlib only).

The scenario tests check protocols; the random tests compare the RTL with the model. Neither pins down
what each instruction is supposed to do, so a bug that is in the model and (by copy) in the RTL can pass
everywhere. These tests state the expected result of each instruction by hand, from design/isa.md, with
numbers worked out independently of tools/pbsim.py.

  python3 tools/pbisa.py
"""
import pbsim

SCHED = pbsim.SCHED


def run(src, cycles=600, **cfg):
    """Assemble `src`, run one thread, return (pin waveform, dir waveform, thread state)."""
    dwave = [(0, 0)]
    wave, th = pbsim.run(pbsim.assemble(src), [cfg], SCHED, cycles, dwave=dwave)
    return wave, dwave, th[0]


def pushed(src, **cfg):
    return run(src, **cfg)[2].rxf


def test_alu():
    src = """
        ld x, 200
        ld y, 100
        add x, y        ; 300
        mov isr, x
        push
        sub x, y        ; 200
        sub x, 250      ; -50 -> 0xFFCE (16 bits)
        mov isr, x
        push
        ld x, 0xF0
        and x, 0x3C     ; 0x30
        mov isr, x
        push
        or  x, 0x05     ; 0x35
        mov isr, x
        push
        xor x, 0xFF     ; 0xCA
        mov isr, x
        push
        ld y, 4
        shl x, y        ; 0xCA0
        mov isr, x
        push
        ld y, 0x13      ; the shift count is the low 4 bits: 3
        shr x, y        ; 0xCA0 >> 3 = 0x194
        mov isr, x
        push
        ld y, 20
        shl y, 12       ; 20 << 12 = 0x14000 -> 16 bits: 0x4000
        mov isr, y
        push
        halt
    """
    assert pushed(src) == [300, 0xFFCE, 0x30, 0x35, 0xCA, 0xCA0, 0x194, 0x4000], "ALU"


def test_jmp_conditions():
    src = """
        set x, 0
        jmp x--, skip1  ; x is 0: not taken, x wraps to 0xFFFF
        mov isr, x
        push            ; 0xFFFF
    skip1:
        set y, 2
    loop:
        jmp y--, loop   ; taken twice (y = 2, 1), then falls through with y = 0xFFFF
        mov isr, y
        push            ; 0xFFFF
        set x, 5
        set y, 5
        jmp x!=y, bad
        set y, 6
        jmp x!=y, ok1
    bad:
        set x, 99
    ok1:
        set x, 0
        jmp !x, ok2
        set x, 99
    ok2:
        set y, 1
        jmp !y, bad2
        mov isr, y
        push            ; 1: jmp !y not taken
        halt
    bad2:
        set y, 99
        halt
    """
    assert pushed(src) == [0xFFFF, 0xFFFF, 1], "jmp conditions"


def test_pin_conditions():
    src = """
        jmp pin 3, hi
        set x, 1        ; pin 3 low
        jmp end
    hi:
        set x, 2
    end:
        jmp !pin 5, lo5
        set y, 7
        halt
    lo5:
        set y, 8
        halt
    """
    for vec, want_x, want_y in ((0b001000, 2, 8), (0b100000, 1, 7), (0b101000, 2, 7), (0, 1, 8)):
        wave, th = pbsim.run(pbsim.assemble(src), [dict()], SCHED, 300, lambda t, p, d, v=vec: v)
        assert (th[0].x, th[0].y) == (want_x, want_y), f"pin conditions with inputs {vec:#b}: {th[0].x}, {th[0].y}"


def test_set_and_windows():
    # set pins writes a window of set_count pins at set_base; pindirs the same window; out at out_base
    wave, dwave, _ = run("set pins, 0b11\n set pindirs, 0b10\n halt", set_base=4, set_count=2, out_base=9)
    assert wave[-1][1] == 0b11 << 4 and dwave[-1][1] == 0b10 << 4, (wave, dwave)
    # set_count limits the write: only 2 of the 5 bits land
    wave, _, _ = run("set pins, 0b11111\n halt", set_base=1, set_count=2)
    assert wave[-1][1] == 0b110, wave
    # out pins / out pindirs write n bits at out_base, not at set_base
    wave, dwave, _ = run("pull\n out pins, 3\n out pindirs, 2\n halt", set_base=0, out_base=8, txf=[0b11_101])
    assert wave[-1][1] == 0b101 << 8 and dwave[-1][1] == 0b11 << 8, (wave, dwave)
    # a write only touches its own window: the neighbour's pins survive
    wave, _, _ = run("set pins, 1\n set pins, 0\n halt", set_base=2, set_count=1, out_base=0)
    assert wave[-1][1] == 0, wave
    wave, _, _ = run("pull\n out pins, 2\n halt", out_base=3, txf=[0b11])
    assert wave[-1][1] == 0b11000, wave


def test_sideset():
    # side-set is applied first, the instruction's own pin write wins on a shared pin
    wave, _, _ = run("set pins, 0 side 7\n halt", side_base=0, side_count=3, set_base=0, set_count=1)
    assert wave[-1][1] == 0b110, wave
    # side_count limits the width
    wave, _, _ = run("set x, 0 side 7\n halt", side_base=2, side_count=2)
    assert wave[-1][1] == 0b1100, wave
    # no `side` field: pins untouched
    wave, _, _ = run("set x, 1\n halt", side_base=0, side_count=3)
    assert wave[-1][1] == 0, wave


def test_shift_order():
    # LSB first (default): out gives bit 0 first; in fills from bit 0 and the word is right-aligned
    src = "pull\n out x, 4\n mov isr, x\n push\n out x, 4\n mov isr, x\n push\n halt"
    assert pushed(src, txf=[0xA5]) == [0x5, 0xA]
    # MSB first with word_bits = 8: the top bits go first
    assert pushed(src, txf=[0xA5], msb=True, word_bits=8) == [0xA, 0x5]
    # in: LSB-first fill, three bits 1, 0, 1 from the pins -> 0b101 (first bit in bit 0)
    src = "in pins, 1\n in pins, 1\n in pins, 1\n push\n halt"
    # feed pin 0 = 1, 0, 1 on successive instructions: the model samples at issue, one per 4 cycles
    wave, th = pbsim.run(pbsim.assemble(src), [dict()], SCHED, 100, lambda t, p, d: [1, 0, 1][min(t // 4, 2)])
    assert th[0].rxf == [0b101], th[0].rxf
    # in with msb: each new bit enters at the bottom and the word shifts left: 1, 0, 1 -> 0b101 too,
    # but 1, 1, 0 gives 0b110 where LSB-first gives 0b011
    wave, th = pbsim.run(pbsim.assemble(src), [dict(msb=True)], SCHED, 100, lambda t, p, d: [1, 1, 0][min(t // 4, 2)])
    assert th[0].rxf == [0b110], th[0].rxf
    wave, th = pbsim.run(pbsim.assemble(src), [dict()], SCHED, 100, lambda t, p, d: [1, 1, 0][min(t // 4, 2)])
    assert th[0].rxf == [0b011], th[0].rxf
    # in reads from in_base
    wave, th = pbsim.run(pbsim.assemble("in pins, 2\n push\n halt"), [dict(in_base=3)], SCHED, 60,
                         lambda t, p, d: 0b10110_000)
    assert th[0].rxf == [0b10], th[0].rxf
    # pull masks to word_bits
    assert pushed("pull\n mov isr, osr\n push\n halt", txf=[0x12345678], word_bits=16) == [0x5678]


def test_mov():
    # mov crc with width 5: invert and reverse stay inside the width
    src = """
        set x, 3
        mov crc, x
        mov isr, crc
        push            ; 3
        mov isr, ~crc
        push            ; ~3 within 5 bits = 28
        mov isr, ::crc
        push            ; reverse of 00011 within 5 bits = 11000 = 24
        mov x, ::crc
        mov isr, x
        push            ; 24 again, through x
        halt
    """
    assert pushed(src, crc_width=5) == [3, 28, 24, 24], "mov from crc"
    # other sources: 32-bit invert and reverse; null is 0; ~null is all ones
    src = """
        set x, 1
        mov isr, ::x
        push            ; bit 0 -> bit 31
        mov isr, ~x
        push
        mov isr, ~null
        push
        mov isr, null
        push
        halt
    """
    assert pushed(src) == [0x80000000, 0xFFFFFFFE, 0xFFFFFFFF, 0], "mov x / null"
    # mov x keeps the low 16 bits; mov osr is masked to word_bits
    assert pushed("pull\n mov x, osr\n mov isr, x\n push\n mov osr, ~null\n mov isr, osr\n push\n halt",
                  txf=[0xABCD1234], word_bits=12) == [0x234, 0xFFF]
    # mov status: bit 0 = TX FIFO empty, bit 1 = RX FIFO not empty
    src = """
        mov isr, status
        mov x, status
        push            ; rx FIFO now holds one word
        mov isr, status
        push
        pull
        mov isr, status
        push
        halt
    """
    # before the first push: tx has 1 word (empty = 0), rx empty -> 0; after: rx not empty -> 2;
    # after the pull: tx empty -> bit 0 set, plus rx not empty (two words by then) -> 3
    assert pushed(src, txf=[7]) == [0, 2, 3], "status"


def test_delay_and_divider():
    # one slot in four, one tick per instruction: `set pins, 1 [3]` holds for 4 ticks = 16 cycles
    wave, _, _ = run("set pins, 1 [3]\n set pins, 0\n halt", set_count=1)
    rise, fall = [c for c, p in wave[1:]]
    assert fall - rise == 16, (rise, fall)
    # divider 3: a tick takes 3 slot visits = 12 cycles
    wave, _, _ = run("set pins, 1 [3]\n set pins, 0\n halt", set_count=1, div=3)
    rise, fall = [c for c, p in wave[1:]]
    assert fall - rise == 48, (rise, fall)
    # a stalled wait applies no delay until it completes
    wave, th = pbsim.run(pbsim.assemble("wait 1, 0 [5]\n set pins, 1\n halt"), [dict(set_count=1)], SCHED, 200,
                         lambda t, p, d: int(t >= 40))
    assert wave[-1][0] - 40 <= 4 * 8 and wave[-1][0] >= 40 + 20, wave   # 6 ticks of delay after the wait completes


def test_irq_flags():
    src = """
        irq set 3
        wait 1, irq 3       ; the flag is set: completes and clears it
        set x, 1
        wait 0, irq 3       ; cleared by the wait above: completes at once
        set x, 2
        irq set 5
        irq clear 5
        wait 0, irq 5
        set x, 3
        halt
    """
    _, _, h = run(src)
    assert h.x == 3 and h.halted, h
    # wait 1 on a flag nobody sets stalls forever
    _, _, h = run("wait 1, irq 2\n set x, 9\n halt")
    assert h.x == 0 and not h.halted


def test_fifos_and_stalls():
    # pull stalls on an empty TX FIFO, then takes words in order; push appends in order
    src = "pull\n mov isr, osr\n push\n pull\n mov isr, osr\n push\n halt"
    assert pushed(src, txf=[11, 22]) == [11, 22]
    _, _, h = run(src, txf=[11])
    assert h.rxf == [11] and not h.halted and h.pc == 3, "pull must stall on an empty FIFO"


def test_bounded_rx_fifo():
    # With rxf_depth = 4 (the RTL): a thread pushing 0, 1, 2, ... stalls in its fifth push (the push at address 1) and keeps its pc
    src = "again:\n mov isr, x\n push\n add x, 1\n jmp again"
    words = pbsim.assemble(src)
    _, th = pbsim.run(words, [dict()], SCHED, 800, rxf_depth=4)
    assert th[0].rxf == [0, 1, 2, 3] and th[0].pc == 1 and th[0].x == 4, (th[0].rxf, th[0].pc, th[0].x)
    # a stalled push changes nothing: the ISR keeps the value it was going to push
    assert th[0].isr == 4, th[0].isr
    # unbounded (the default): the same program keeps going
    _, th = pbsim.run(words, [dict()], SCHED, 800)
    assert len(th[0].rxf) > 10 and th[0].rxf[:6] == [0, 1, 2, 3, 4, 5]


def test_crc_instruction():
    # CRC-8/MAXIM of the byte 0x01 is 0x5E (poly 0x31, reflected 0x8C, init 0, no xorout)
    src = "pull\n crc osr, 8\n mov isr, crc\n push\n halt"
    assert pushed(src, txf=[0x01], crc_poly=0x8C, crc_width=8, crc_ref=True, word_bits=8) == [0x5E]
    # the same value from x, from y and in two 4-bit pieces
    assert pushed("set x, 1\n crc x, 8\n mov isr, crc\n push\n halt", crc_poly=0x8C, crc_width=8, crc_ref=True) == [0x5E]
    assert pushed("set y, 1\n crc y, 8\n mov isr, crc\n push\n halt", crc_poly=0x8C, crc_width=8, crc_ref=True) == [0x5E]
    assert pushed("pull\n crc osr, 4\n crc osr, 4\n mov isr, crc\n push\n halt", txf=[0x01], crc_poly=0x8C,
                  crc_width=8, crc_ref=True) == [0x5E]
    # crc null feeds zeros: CRC-16/USB-style reflected register, one zero byte after init 0xFFFF
    assert pushed("mov crc, ~null\n crc null, 8\n mov isr, crc\n push\n halt", crc_poly=0xA001, crc_width=16,
                  crc_ref=True) == [0x40BF]


def test_mov_isr_resets_count():
    """isa.md: `mov isr` resets the ISR count. In the LSB-first fill the next `in` must then land at bit 0.
    (The count is only used by the LSB-first fill: with msb the ISR just shifts left, so protocol
    programs in msb mode cannot notice a stale count.)"""
    src = """
        set x, 5
        in x, 3          ; isr = 101, count 3
        mov isr, null    ; isr = 0 and count = 0
        set x, 3
        in x, 2
        push             ; 3, not 3 << 3
        set x, 0x10
        in x, 5          ; count 5
        mov isr, x       ; isr = 0x10 and count = 0
        set x, 3
        in x, 2
        push             ; 0x10 | 3
        halt
    """
    assert pushed(src) == [3, 0x13], "mov isr must reset the ISR count"


TESTS = [test_alu, test_jmp_conditions, test_pin_conditions, test_set_and_windows, test_sideset, test_shift_order,
         test_mov, test_mov_isr_resets_count, test_delay_and_divider, test_irq_flags, test_fifos_and_stalls, test_bounded_rx_fifo, test_crc_instruction]


def selftest():
    for t in TESTS:
        try:
            t()
        except AssertionError as e:
            raise AssertionError(f"{t.__name__}: {e}") from None
        print("OK:", t.__name__)


if __name__ == "__main__":
    selftest()
    print("pbisa selftest passed")
