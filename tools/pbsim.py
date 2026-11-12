#!/usr/bin/env python3
"""Assembler + reference model for the barrel-processor ISA v0 (see design/isa.md).

  python3 tools/pbsim.py prog.asm   -> prints one 32-bit hex word per line
  python3 tools/pbsim.py            -> runs the self-check (UART TX at 115200)
"""
import os
import re
import sys
from types import SimpleNamespace

OPS = {"jmp": 0, "wait": 1, "set": 2, "out": 3, "pull": 4, "halt": 5}
DEST = {"set": {"pins": 0, "pindirs": 1, "x": 2, "y": 3},
        "out": {"pins": 0, "x": 1, "y": 2, "pindirs": 3, "null": 4}}
COND = {"x--": 1, "y--": 2, "pin": 3, "!pin": 4}
PROG_WORDS = 512
HALT_WORD = OPS["halt"] << 28


def num(s, lo, hi, what):
    v = int(s, 0)
    if not lo <= v <= hi:
        raise ValueError(f"{what} {v} out of range {lo}..{hi}")
    return v


def assemble(src):
    lines, labels = [], {}
    for n, raw in enumerate(src.splitlines(), 1):
        s = raw.split(";")[0].strip()
        m = re.match(r"(\w+):\s*(.*)", s)
        if m:
            labels[m[1]] = len(lines)
            s = m[2]
        if s:
            lines.append((n, s))
    words = []
    for n, s in lines:
        try:
            words.append(encode(s, labels))
        except (ValueError, KeyError) as e:
            raise ValueError(f"line {n} '{s}': {e}") from None
    if len(words) > PROG_WORDS:
        raise ValueError(f"program has {len(words)} words, max {PROG_WORDS}")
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
    elif mn == "out":
        opr = (DEST["out"][args[0]] << 13) | num(args[1], 1, 32, "bit count")
    else:  # pull, halt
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


def run(words, threads, sched, cycles, pins_in=lambda t: 0):
    """One slot per cycle. threads: list of dicts (pc, div, set_base, out_base,
    side_base, txf). Returns the waveform [(cycle, out_pins)] on change."""
    check_schedule(sched)
    prog = (words + [HALT_WORD] * PROG_WORDS)[:PROG_WORDS]
    dflt = dict(pc=0, div=1, set_base=0, out_base=0, side_base=0, x=0, y=0,
                osr=0, delay=0, cnt=0, halted=False)
    th = [SimpleNamespace(**{**dflt, **c, "txf": list(c.get("txf", []))}) for c in threads]
    pins = dirs = 0
    wave = [(0, 0)]
    for t in range(cycles):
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
            pins = put(pins, h.side_base, 3, (w >> 16) & 7)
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
                take = bool((pins_in(t) >> p) & 1) == (c == 3)
            if take:
                nxt = opr & 511
        elif op == 1:  # wait
            done = ((pins_in(t) >> (opr & 15)) & 1) == ((opr >> 4) & 1)
        elif op == 2:  # set
            d, imm = opr >> 13, opr & 255
            if d == 0:
                pins = put(pins, h.set_base, 5, imm)
            elif d == 1:
                dirs = put(dirs, h.set_base, 5, imm)
            elif d == 2:
                h.x = imm
            else:
                h.y = imm
        elif op == 3:  # out
            d, n = opr >> 13, opr & 63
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
                h.osr = h.txf.pop(0)
            else:
                done = False
        elif op == 5:  # halt
            h.halted, done = True, False
        else:
            raise ValueError(f"illegal opcode {op} at pc {h.pc}")
        if done:
            h.pc, h.delay = nxt, delay
        if pins != wave[-1][1]:
            wave.append((t, pins))
    return wave


def at(wave, t):
    return [p for c, p in wave if c <= t][-1]


def selftest():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "programs", "uart_tx.asm")
    words = assemble(open(path).read())
    byte = 0xA5
    wave = run(words, [dict(txf=[byte])], [0, None, None, None], 3000)
    s = next(cur[0] for prev, cur in zip(wave, wave[1:]) if prev[1] & 1 and not cur[1] & 1)
    assert at(wave, s + 215) & 1 == 0 and at(wave, s + 216) & 1 == 1, "bit time is not 216 cycles"
    nominal = 25e6 / 115200  # a real receiver samples mid-bit at the nominal baud
    bits = [at(wave, int(s + (k + 0.5) * nominal)) & 1 for k in range(10)]
    got = sum(bits[1 + i] << i for i in range(8))
    assert bits[0] == 0 and bits[9] == 1 and got == byte, f"bad frame {bits}, byte {got:#x}"
    for bad, exc in (("bogus", KeyError), ("set pins, 99", ValueError)):
        try:
            assemble(bad)
        except (ValueError, KeyError):
            pass
        else:
            raise AssertionError(f"'{bad}' should not assemble")
    try:
        run(words, [dict()], [0, 0, None, None], 10)
    except AssertionError:
        pass
    else:
        raise AssertionError("schedule rule not enforced")
    print(f"selftest OK: {len(words)} words, start edge at cycle {s}, decoded {got:#04x}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        for w in assemble(open(sys.argv[1]).read()):
            print(f"{w:08x}")
    else:
        selftest()
