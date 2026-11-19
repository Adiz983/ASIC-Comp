#!/usr/bin/env python3
"""Assembler + reference model for the barrel-processor ISA v0 (see design/isa.md).

  python3 tools/pbsim.py prog.asm   -> prints one 32-bit hex word per line
  python3 tools/pbsim.py            -> runs the self-checks (UART TX/RX, SPI, I2C)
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
FIFO_DEPTH = 4  # TX and RX FIFO depth per thread; push stalls while the RX FIFO is full
HALT_WORD = OPS["halt"] << 28
HERE = os.path.dirname(os.path.abspath(__file__))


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
            raise ValueError(f"line {n} '{s}': {e!r}") from None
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
    elif mn in ("out", "in"):
        opr = (DEST[mn][args[0]] << 13) | num(args[1], 1, 32, "bit count")
    else:  # pull, push, halt
        opr = 0
    return (op << 28) | (delay << 20) | (side << 16) | opr


def put(v, base, width, val):
    m = ((1 << width) - 1) << base
    return ((v & ~m) | ((val << base) & m)) & 0xFFFF


def check_schedule(sched):
    """Number of slot table entries that break the once-per-4-slots rule. The
    hardware (and run() below) turns each into a bubble, so this is only a
    diagnostic for slot tables."""
    bad = 0
    for i, a in enumerate(sched):
        bad += sum(a is not None and sched[(i + d) % len(sched)] == a for d in (1, 2, 3))
    return bad


def run(words, threads, sched, cycles, pins_in=lambda t, pins, dirs: 0, final=None, trace=None):
    """One slot per cycle. threads: list of dicts overriding the defaults below
    (txf = words queued by the host). pins_in(t, out_pins, dirs) is called once
    per cycle, in order, and returns the 16-bit input vector (so it may keep
    state, e.g. an I2C slave). Returns (waveform [(cycle, out_pins)] on change,
    thread states). If a dict is passed as `final`, it receives the pins and dirs
    at the end. A list passed as `trace` receives (cycle, thread, pc, word, completed)
    for every instruction attempt. A thread granted a slot within 4 slots of its previous grant
    gets a bubble: the slot is wasted and nothing about the thread changes."""
    prog = (words + [HALT_WORD] * PROG_WORDS)[:PROG_WORDS]
    dflt = dict(pc=0, div=1, set_base=0, out_base=0, side_base=0, in_base=0,
                msb=False, word_bits=32, x=0, y=0, osr=0, isr=0, isr_n=0,
                delay=0, cnt=0, halted=False, last=-4)
    th = [SimpleNamespace(**{**dflt, **c, "txf": list(c.get("txf", [])), "rxf": []}) for c in threads]
    pins = dirs = 0
    wave = [(0, 0)]
    for t in range(cycles):
        inp = pins_in(t, pins, dirs)
        i = sched[t % len(sched)]
        if i is None or th[i].halted:
            continue
        h = th[i]
        if t - h.last < 4:  # bubble
            continue
        h.last = t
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
                take = bool((inp >> p) & 1) == (c == 3)
            if take:
                nxt = opr & 511
        elif op == 1:  # wait
            done = ((inp >> (opr & 15)) & 1) == ((opr >> 4) & 1)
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
        elif op == 7:  # push: stall while the RX FIFO is full
            if len(h.rxf) < FIFO_DEPTH:
                h.rxf.append(h.isr)
                h.isr = h.isr_n = 0
            else:
                done = False
        else:  # illegal opcode: the thread halts
            h.halted, done = True, False
        if trace is not None:
            trace.append((t, i, h.pc, w, done))
        if done:
            h.pc, h.delay = nxt, delay
        if pins != wave[-1][1]:
            wave.append((t, pins))
    if final is not None:
        final.update(pins=pins, dirs=dirs)
    return wave, th


def at(wave, t):
    return [p for c, p in wave if c <= t][-1]


def load(name):
    with open(os.path.join(HERE, "..", "programs", name)) as f:
        return assemble(f.read())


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


def test_uart_rx():
    sent, start = [0x5A, 0xC3], 1003  # back to back; start not on a slot boundary

    def line(t, pins, dirs):
        n = (t - start) / BAUD_CYCLES
        if n < 0 or n >= 10 * len(sent):
            return 1
        frame, k = divmod(int(n), 10)
        return 1 if k == 9 else 0 if k == 0 else (sent[frame] >> (k - 1)) & 1

    _, th = run(load("uart_rx.asm"), [dict()], SCHED, 6000, line)
    assert th[0].rxf == sent, f"rx got {[hex(b) for b in th[0].rxf]}"
    return f"rx got {[hex(b) for b in th[0].rxf]}"


def test_spi():
    tx, rx = 0x3C, 0xA5
    cfg = dict(txf=[tx], msb=True, word_bits=8, side_base=1)
    words = load("spi_master.asm")
    wave, _ = run(words, [cfg], SCHED, 3000)  # pass 1: the master's pins do not depend on MISO
    rises = [cur[0] for prev, cur in zip(wave, wave[1:]) if not prev[1] & 2 and cur[1] & 2]
    assert len(rises) == 8 and rises[1] - rises[0] == 40, f"SCK rises {rises}"
    assert all(not at(wave, e) & 4 for e in rises), "CS_N not low during the transfer"
    assert sum((at(wave, e) & 1) << (7 - i) for i, e in enumerate(rises)) == tx, "MOSI bits wrong"
    assert at(wave, 2999) & 4, "CS_N not back high"
    # mode 0 slave: bit 0 is valid once CS_N falls, then MISO shifts on every falling SCK edge
    falls = [cur[0] for prev, cur in zip(wave, wave[1:]) if prev[1] & 2 and not cur[1] & 2]
    miso = lambda t, pins, dirs: (rx >> (7 - k)) & 1 if (k := sum(e < t for e in falls)) < 8 else 0
    _, th = run(words, [cfg], SCHED, 3000, miso)
    assert th[0].rxf == [rx], f"spi rx got {[hex(b) for b in th[0].rxf]}"
    return f"spi sent {tx:#04x}, got {th[0].rxf[0]:#04x}"


class I2CSlave:
    """Open-drain bus: SDA = pin 0, SCL = pin 1 (od = pins that are open-drain).
    ACKs its address, stores data bytes, can stretch SCL after the address ACK."""

    def __init__(self, addr, od=3, stretch=0):
        self.addr, self.od, self.stretch = addr, od, stretch
        self.sda = self.scl = 1  # bus levels in the previous cycle
        self.drive_sda = self.drive_scl = 1  # 0 = the slave pulls the line low
        self.hold = self.bits = self.byte = 0
        self.mode, self.first, self.ack = "idle", True, False
        self.rx, self.edges, self.starts, self.stops = [], [], [], []

    def __call__(self, t, pins, dirs):
        low = dirs & ~pins & self.od  # lines the master pulls low
        sda = (0 if low & 1 else 1) & self.drive_sda
        scl = (0 if low & 2 else 1) & self.drive_scl
        rise, fall = scl > self.scl, scl < self.scl
        if rise or fall:
            self.edges.append((t, scl))
        if sda < self.sda and scl and self.scl:  # SDA falls while SCL is high
            self.mode, self.bits, self.byte, self.first = "rx", 0, 0, True
            self.starts.append(t)
        elif sda > self.sda and scl and self.scl:  # SDA rises while SCL is high
            self.mode = "idle"
            self.stops.append(t)
        elif rise and self.mode == "rx" and self.bits < 8:
            self.byte, self.bits = (self.byte << 1) | sda, self.bits + 1
        elif fall and self.mode == "rx" and self.bits == 8:  # 9th clock: ACK slot
            self.ack = not self.first or ((self.byte >> 1) == self.addr and not self.byte & 1)
            if not self.first:
                self.rx.append(self.byte)
            self.drive_sda = 0 if self.ack else 1
            if self.first and self.ack and self.stretch:
                self.drive_scl, self.hold = 0, self.stretch
            self.mode = "ack"
        elif fall and self.mode == "ack":
            self.drive_sda = 1
            self.mode, self.bits, self.byte, self.first = ("rx", 0, 0, False) if self.ack else ("idle", 0, 0, True)
        if self.hold:
            self.hold -= 1
            self.drive_scl = 0 if self.hold else 1
        self.sda, self.scl = sda, scl
        return sda | scl << 1


def test_i2c():
    addr, data, stretch = 0x3A, 0x5A, 600
    cfg = dict(txf=[addr << 1, data], msb=True, word_bits=8, side_base=1)
    words = load("i2c_master_write.asm")
    sl = I2CSlave(addr, stretch=stretch)
    _, th = run(words, [cfg], SCHED, 12000, sl)
    assert sl.rx == [data], f"slave got {[hex(b) for b in sl.rx]}"
    assert th[0].rxf == [0, 0], f"host saw acks {th[0].rxf}"
    assert len(sl.starts) == 1 and len(sl.stops) == 1, "need exactly one START and one STOP"
    lows = [b[0] - a[0] for a, b in zip(sl.edges, sl.edges[1:]) if a[1] == 0]
    highs = [b[0] - a[0] for a, b in zip(sl.edges, sl.edges[1:]) if a[1] == 1]
    # 25 MHz: 4.7 us = 118 cycles, 4.0 us = 100 cycles (standard mode, 100 kHz)
    assert min(lows) >= 118 and min(highs) >= 100, f"SCL low {min(lows)}, high {min(highs)} cycles"
    assert max(lows) >= stretch, "the slave's clock stretch never showed on the bus"
    first_fall = next(t for t, v in sl.edges if v == 0 and t > sl.starts[0])
    last_rise = max(t for t, v in sl.edges if v == 1 and t < sl.stops[0])
    assert first_fall - sl.starts[0] >= 100, "START hold under 4 us"
    assert sl.stops[0] - last_rise >= 100, "STOP setup under 4 us"
    wrong = I2CSlave(0x11)  # nobody home at that address: NACK, then STOP
    _, th2 = run(words, [cfg], SCHED, 12000, wrong)
    # The data word is still queued after the abort, so it starts a second
    # transaction (address 0x2d, also NACKed). The host must flush the TX FIFO
    # after a NACK; see design/isa.md.
    assert th2[0].rxf == [1, 1] and wrong.rx == [] and len(wrong.stops) == 2, f"nack case {th2[0].rxf}"
    return f"i2c wrote {sl.rx[0]:#04x} through a {stretch}-cycle stretch, acks {th[0].rxf}; wrong address -> NACK"


def test_bubbles():
    # A slot table that grants a thread twice within 4 slots wastes the extra
    # slot: the waveform must equal the one from a table that obeys the rule.
    byte = 0xA5
    good, _ = run(load("uart_tx.asm"), [dict(txf=[byte])], SCHED, 3000)
    for sched in ([0, 0, None, None], [0, 0, 0, 0], [0, 0, None, None, 0, 0, None, None]):
        wave, _ = run(load("uart_tx.asm"), [dict(txf=[byte])], sched, 3000)
        assert wave == good, f"bubble case {sched} differs"
    assert check_schedule([0, 0, None, None]) > 0 and check_schedule(SCHED) == 0
    # the thread's own slots are what counts: two threads may alternate freely
    _, th = run(load("uart_rx.asm"), [dict(), dict()], [0, 1, None, None], 10)
    return "bubbles leave the waveform unchanged"


def test_fifo_limits():
    _, th = run(assemble("again: push\n jmp again"), [dict()], SCHED, 400)
    assert len(th[0].rxf) == FIFO_DEPTH and not th[0].halted, "push must stall on a full RX FIFO"
    _, th = run([8 << 28], [dict()], SCHED, 20)
    assert th[0].halted, "an illegal opcode halts the thread"
    return f"push stalls at {FIFO_DEPTH} words, illegal opcode halts"


def selftest():
    for bad in ("bogus", "set pins, 99", "in pins, 99"):
        try:
            assemble(bad)
        except (ValueError, KeyError):
            pass
        else:
            raise AssertionError(f"'{bad}' should not assemble")
    for t in (test_bubbles, test_fifo_limits):
        print("OK:", t())
    for t in (test_uart_tx, test_uart_rx, test_spi, test_i2c):
        print("OK:", t())
    print("selftest passed")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        for w in assemble(open(sys.argv[1]).read()):
            print(f"{w:08x}")
    else:
        selftest()
