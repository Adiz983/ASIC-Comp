#!/usr/bin/env python3
"""Assembler + reference model for the barrel-processor ISA v0 (see design/isa.md).

  python3 tools/pbsim.py prog.asm [origin] -> prints one 32-bit hex word per line
  python3 tools/pbsim.py            -> runs the self-checks (UART, SPI, I2C, WS2812, PS/2, ...)
"""
import os
import re
import sys
from types import SimpleNamespace

OPS = {"jmp": 0, "wait": 1, "set": 2, "out": 3, "pull": 4, "halt": 5, "in": 6, "push": 7}
DEST = {"set": {"pins": 0, "pindirs": 1, "x": 2, "y": 3},
        "out": {"pins": 0, "x": 1, "y": 2, "pindirs": 3, "null": 4},
        "in": {"pins": 0, "x": 1, "y": 2, "null": 3}}
COND = {"x--": 1, "y--": 2, "pin": 3, "!pin": 4}
PROG_WORDS = 512
HALT_WORD = OPS["halt"] << 28
HERE = os.path.dirname(os.path.abspath(__file__))


def num(s, lo, hi, what):
    v = int(s, 0)
    if not lo <= v <= hi:
        raise ValueError(f"{what} {v} out of range {lo}..{hi}")
    return v


def assemble(src, origin=0):
    lines, labels = [], {}
    for n, raw in enumerate(src.splitlines(), 1):
        s = raw.split(";")[0].strip()
        m = re.match(r"(\w+):\s*(.*)", s)
        if m:
            labels[m[1]] = origin + len(lines)
            s = m[2]
        if s:
            lines.append((n, s))
    words = []
    for n, s in lines:
        try:
            words.append(encode(s, labels))
        except (ValueError, KeyError) as e:
            raise ValueError(f"line {n} '{s}': {e!r}") from None
    if origin + len(words) > PROG_WORDS:
        raise ValueError(f"program ends at word {origin + len(words)}, max {PROG_WORDS}")
    return words


def encode(s, labels):
    d = re.search(r"\[(\w+)\]", s)
    delay = num(d[1], 0, 255, "delay") if d else 0
    s = re.sub(r"\[\w+\]", "", s)
    sd = re.search(r"\bside\s+(\w+)", s)
    side = (8 | num(sd[1], 0, 7, "side-set")) if sd else 0
    s = re.sub(r"\bside\s+\w+", "", s).strip()
    mn, _, rest = s.partition(" ")
    mn = mn.lower()
    args = [a.strip() for a in rest.split(",")] if rest.strip() else []
    op = OPS[mn]
    if mn == "jmp":
        cond, pin = 0, 0
        if len(args) == 2:
            c = args[0].split()
            cond = COND[c[0]]
            if cond >= 3:
                pin = num(c[1], 0, 15, "pin")
        opr = (pin << 12) | (cond << 9) | num(str(labels[args[-1]]), 0, PROG_WORDS - 1, "address")
    elif mn == "wait":
        opr = (num(args[0], 0, 1, "polarity") << 4) | num(args[1], 0, 15, "pin")
    elif mn == "set":
        dest = DEST["set"][args[0]]
        opr = (dest << 13) | num(args[1], 0, 31 if dest < 2 else 255, "immediate")
    elif mn in ("out", "in"):
        opr = (DEST[mn][args[0]] << 13) | num(args[1], 1, 32, "bit count")
    else:  # pull, push, halt
        opr = 0
    return (op << 28) | (delay << 20) | (side << 16) | opr


def put(v, base, width, val):
    m = ((1 << width) - 1) << base
    return ((v & ~m) | ((val << base) & m)) & 0xFFFF


def check_schedule(sched):
    # shortcut: a thread may issue at most once per 4 slots; the RTL will
    # insert a bubble instead, so upgrade this to a bubble model with the RTL.
    for i, a in enumerate(sched):
        for d in (1, 2, 3):
            assert a is None or sched[(i + d) % len(sched)] != a, \
                f"thread {a} scheduled twice within 4 slots"


def run(words, threads, sched, cycles, pins_in=lambda t, pins, dirs: 0, dwave=None):
    """One slot per cycle. threads: list of dicts overriding the defaults below
    (txf = words queued by the host). pins_in(t, out_pins, dirs) is called once
    per cycle, in order, and returns the 16-bit input vector (so it may keep
    state, e.g. an I2C slave). If dwave is a list starting with (0, 0), changes
    of the pin-direction vector are appended to it. Returns (waveform [(cycle, out_pins)] on change,
    thread states)."""
    check_schedule(sched)
    prog = (words + [HALT_WORD] * PROG_WORDS)[:PROG_WORDS]
    dflt = dict(pc=0, div=1, set_base=0, out_base=0, side_base=0, in_base=0,
                set_count=5, side_count=3,
                msb=False, word_bits=32, x=0, y=0, osr=0, isr=0, isr_n=0,
                delay=0, cnt=0, halted=False)
    th = [SimpleNamespace(**{**dflt, **c, "txf": list(c.get("txf", [])), "rxf": []}) for c in threads]
    pins = dirs = 0
    wave = [(0, 0)]
    for t in range(cycles):
        inp = pins_in(t, pins, dirs)
        i = sched[t % len(sched)]
        if i is None or th[i].halted:
            continue
        h = th[i]
        h.cnt += 1
        if h.cnt < h.div:
            continue
        h.cnt = 0
        if h.delay:
            h.delay -= 1
            continue
        w = prog[h.pc]
        op, delay, opr = w >> 28, (w >> 20) & 0xFF, w & 0xFFFF
        if (w >> 19) & 1:  # side-set first; the instruction's own pin write wins
            pins = put(pins, h.side_base, h.side_count, (w >> 16) & 7)
        nxt, done = (h.pc + 1) % PROG_WORDS, True
        if op == 0:  # jmp
            c, p = (opr >> 9) & 7, (opr >> 12) & 15
            if c == 0:
                take = True
            elif c in (1, 2):
                v = h.x if c == 1 else h.y
                take = v != 0
                if c == 1:
                    h.x = (v - 1) & 0xFFFF
                else:
                    h.y = (v - 1) & 0xFFFF
            else:
                take = bool((inp >> p) & 1) == (c == 3)
            if take:
                nxt = opr & 511
        elif op == 1:  # wait
            done = ((inp >> (opr & 15)) & 1) == ((opr >> 4) & 1)
        elif op == 2:  # set
            d, imm = opr >> 13, opr & 255
            if d == 0:
                pins = put(pins, h.set_base, h.set_count, imm)
            elif d == 1:
                dirs = put(dirs, h.set_base, h.set_count, imm)
            elif d == 2:
                h.x = imm
            else:
                h.y = imm
        elif op == 3:  # out
            d, n = opr >> 13, opr & 63
            if h.msb:
                if n > h.word_bits:
                    raise ValueError("out count exceeds word_bits")
                bits = (h.osr >> (h.word_bits - n)) & ((1 << n) - 1)
                h.osr = (h.osr << n) & ((1 << h.word_bits) - 1)
            else:
                bits = h.osr & ((1 << n) - 1)
                h.osr >>= n
            if d == 0:
                pins = put(pins, h.out_base, n, bits)
            elif d == 1:
                h.x = bits & 0xFFFF
            elif d == 2:
                h.y = bits & 0xFFFF
            elif d == 3:
                dirs = put(dirs, h.out_base, n, bits)
        elif op == 4:  # pull: stall until the host has queued a word
            if h.txf:
                h.osr = h.txf.pop(0) & ((1 << h.word_bits) - 1)
            else:
                done = False
        elif op == 5:  # halt
            h.halted, done = True, False
        elif op == 6:  # in
            d, n = opr >> 13, opr & 63
            bits = [inp >> h.in_base, h.x, h.y, 0][d] & ((1 << n) - 1)
            if h.msb:
                h.isr = ((h.isr << n) | bits) & 0xFFFFFFFF
            else:
                h.isr = (h.isr | bits << h.isr_n) & 0xFFFFFFFF
            h.isr_n = min(32, h.isr_n + n)
        elif op == 7:  # push: no FIFO depth limit yet
            h.rxf.append(h.isr)
            h.isr = h.isr_n = 0
        else:
            raise ValueError(f"illegal opcode {op} at pc {h.pc}")
        if done:
            h.pc, h.delay = nxt, delay
        if pins != wave[-1][1]:
            wave.append((t, pins))
        if dwave is not None and dirs != dwave[-1][1]:
            dwave.append((t, dirs))
    return wave, th


def at(wave, t):
    return [p for c, p in wave if c <= t][-1]


def load(name, origin=0):
    with open(os.path.join(HERE, "..", "programs", name)) as f:
        return assemble(f.read(), origin)


SCHED = [0, None, None, None]
BAUD_CYCLES = 25e6 / 115200  # a real peer runs at the nominal baud, not our 216


def test_uart_tx():
    byte = 0xA5
    wave, _ = run(load("uart_tx.asm"), [dict(txf=[byte])], SCHED, 3000)
    s = next(cur[0] for prev, cur in zip(wave, wave[1:]) if prev[1] & 1 and not cur[1] & 1)
    assert at(wave, s + 215) & 1 == 0 and at(wave, s + 216) & 1 == 1, "bit time is not 216 cycles"
    bits = [at(wave, int(s + (k + 0.5) * BAUD_CYCLES)) & 1 for k in range(10)]
    got = sum(bits[1 + i] << i for i in range(8))
    assert bits[0] == 0 and bits[9] == 1 and got == byte, f"bad frame {bits}, byte {got:#x}"
    return f"tx sent {got:#04x}"


def uart_frame(wave, pin, nominal):
    """Decode one 8N1 frame on `pin` the way a receiver at `nominal` cycles/bit would."""
    s = next(cur[0] for prev, cur in zip(wave, wave[1:]) if (prev[1] >> pin) & 1 and not (cur[1] >> pin) & 1)
    bits = [(at(wave, int(s + (k + 0.5) * nominal)) >> pin) & 1 for k in range(10)]
    assert bits[0] == 0 and bits[9] == 1, f"bad framing on pin {pin}: {bits}"
    return sum(bits[1 + i] << i for i in range(8))


def test_concurrent_uarts(set_count=1):
    """Three threads run the same uart_tx.asm on pins 0, 1 and 2; thread 2 has
    div = 2, so it sends at half the baud rate."""
    base = dict(set_count=set_count)
    cfgs = [dict(base, txf=[0xA5]),
            dict(base, txf=[0x3C], set_base=1, out_base=1),
            dict(base, txf=[0x5A], set_base=2, out_base=2, div=2)]
    wave, _ = run(load("uart_tx.asm"), cfgs, [0, 1, 2, None] * 4, 6000)
    got = [uart_frame(wave, 0, BAUD_CYCLES), uart_frame(wave, 1, BAUD_CYCLES),
           uart_frame(wave, 2, 25e6 / 57600)]
    assert got == [0xA5, 0x3C, 0x5A], f"concurrent UARTs sent {[hex(b) for b in got]}"
    return f"3 concurrent UARTs sent {[hex(b) for b in got]} (115200, 115200, 57600 baud)"


def selftest():
    for bad in ("bogus", "set pins, 99", "in pins, 99"):
        try:
            assemble(bad)
        except (ValueError, KeyError):
            pass
        else:
            raise AssertionError(f"'{bad}' should not assemble")
    try:
        run(load("uart_tx.asm"), [dict()], [0, 0, None, None], 10)
    except AssertionError:
        pass
    else:
        raise AssertionError("schedule rule not enforced")
    for t in (test_uart_tx, test_concurrent_uarts):
        print("OK:", t())
    import pbscen  # peers and protocol scenarios: UART RX, SPI, I2C, WS2812, PS/2, ...
    pbscen.run_all()
    print("selftest passed")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        with open(sys.argv[1]) as f:
            src = f.read()
        for w in assemble(src, int(sys.argv[2], 0) if len(sys.argv) > 2 else 0):
            print(f"{w:08x}")
    else:
        selftest()
