# SPDX-FileCopyrightText: © 2026 Adiz Fazilov, Jason Evans
# SPDX-License-Identifier: Apache-2.0
#
# Tests for the barrel-threaded protocol emulator. Everything goes through the
# chip's pads: the host SPI port loads programs and configures threads (using
# tools/pbhost.py), and the protocol pins are watched and driven cycle by cycle.
# The expected behaviour comes from the reference model in tools/pbsim.py, so
# these tests also run unchanged on the gate-level netlist.

import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbhost as H  # noqa: E402
import pbsim  # noqa: E402

GATES = os.environ.get("GATES") == "yes"
SCHED = pbsim.SCHED
BAUD = pbsim.BAUD_CYCLES


class Bench:
    """Owns the DUT pins. A background monitor samples the protocol pins every
    cycle (building a waveform) and applies the current input stimulus."""

    def __init__(self, dut):
        self.dut = dut
        self.sck, self.mosi, self.cs = 0, 0, 1
        self.pin_vec = 0          # the 13 protocol input pins (P0..P12)
        self.stim = None          # function (t, pins, oe) -> input vector
        self.t = 0
        self.wave = []            # (t, protocol output pins P0..P14) on change
        self.oe = 0
        self.cs_rise_t = 0
        self.xlog = []            # (cycle, signal, value) whenever an output is X or Z after reset
        self.rst_done = False
        self.ref = None           # cycle at which the slot machine was started

    def apply(self):
        d = self.dut
        d.ui_in.value = self.sck | self.mosi << 1 | self.cs << 2 | ((self.pin_vec >> 8) & 0x1F) << 3
        d.uio_in.value = self.pin_vec & 0xFF

    def _int(self, sig):
        try:
            return sig.value.to_unsigned()
        except ValueError:  # X or Z: remember it, a design must never drive one after reset
            if self.rst_done:
                self.xlog.append((self.t, sig._name, str(sig.value)))
            return 0

    def pads(self):
        uo = self._int(self.dut.uo_out)
        return self._int(self.dut.uio_out) | (uo & 0x7F) << 8, self._int(self.dut.uio_oe), uo >> 7

    async def monitor(self):
        last = None
        while True:
            await RisingEdge(self.dut.clk)
            pins, oe, _ = self.pads()
            if self.xlog:
                raise AssertionError(f"an output went X/Z after reset: {self.xlog[:3]}")
            self.oe = oe
            if pins != last:
                self.wave.append((self.t, pins))
                last = pins
            if self.stim is not None:
                self.pin_vec = self.stim(self.t, pins, oe) & 0x1FFF
            self.apply()
            self.t += 1

    async def start(self):
        self.stim = None
        self.ref = None
        self.pin_vec = 0
        self.sck, self.mosi, self.cs = 0, 0, 1
        if getattr(self, "_mon", None) is None:
            cocotb.start_soon(Clock(self.dut.clk, 40, unit="ns").start())   # 25 MHz
            self.dut.ena.value = 1
            self.dut.rst_n.value = 0
            self.apply()
            await ClockCycles(self.dut.clk, 10)
            self._mon = cocotb.start_soon(self.monitor())
        else:
            self.dut.rst_n.value = 0
            await ClockCycles(self.dut.clk, 10)
        self.dut.rst_n.value = 1
        await ClockCycles(self.dut.clk, 3)
        self.wave = []
        self.xlog = []
        self.rst_done = True

    def reset_wave(self):
        self.wave = []

    async def cycles(self, n):
        await ClockCycles(self.dut.clk, n)

    async def xfer(self, tx):
        """One 48-clock host transaction, SCK = clk/12 for writes and clk/10 for reads."""
        half = 3 if tx[0] & 0x80 else 5
        rx = 0
        self.cs, self.sck, self.mosi = 0, 0, 0
        self.apply()
        await ClockCycles(self.dut.clk, 3)
        for byte in tx:
            for i in range(8):
                self.mosi = (byte >> (7 - i)) & 1
                self.apply()
                await ClockCycles(self.dut.clk, half)
                rx = (rx << 1) | self.pads()[2]          # the host samples MISO before SCK rises
                self.sck = 1
                self.apply()
                await ClockCycles(self.dut.clk, half)
                self.sck = 0
                self.apply()
        await ClockCycles(self.dut.clk, half)
        self.cs = 1
        self.apply()
        self.cs_rise_t = self.t
        await ClockCycles(self.dut.clk, 4)
        return rx.to_bytes(len(tx), "big")




class Chip:
    """Async twin of tools/pbhost.PBHost: the same frames, sent through the bench pads."""

    def __init__(self, bench):
        self.b = bench

    async def read(self, addr):
        return H.parse(await self.b.xfer(H.frame(addr)))

    async def write(self, addr, data):
        await self.b.xfer(H.frame(addr, data, write=True))

    async def check_id(self):
        assert await self.read(H.CHIP_ID) == H.ID_VALUE

    async def load_program(self, words, start=0, verify=False):
        await self.write(H.PROG_ADDR, start)
        for w in words:
            await self.write(H.PROG_DATA, w)
        if verify:
            await self.write(H.PROG_ADDR, start)
            for i, w in enumerate(words):
                got = await self.read(H.PROG_DATA)
                assert got == w, f"program word {start + i}: wrote {w:#x}, read {got:#x}"
        await self.write(H.PROG_LEN, start + len(words))

    async def config_thread(self, t, pc=0, div=1, set_base=0, out_base=0, side_base=0, in_base=0,
                            msb=False, word_bits=32):
        await self.write(H.treg(t, H.T_CTRL), H.RESET | H.FLUSH_TX | H.FLUSH_RX)
        await self.write(H.treg(t, H.T_PC), pc)
        await self.write(H.treg(t, H.T_DIV), div)
        await self.write(H.treg(t, H.T_PINCFG), H.pincfg(set_base, out_base, side_base, in_base))
        await self.write(H.treg(t, H.T_MODE), int(msb) | word_bits << 1)

    async def tx_push(self, t, word):
        await self.write(H.treg(t, H.T_TXF), word)

    async def tx_count(self, t):
        return (await self.read(H.treg(t, H.T_CTRL)) >> 1) & 7

    async def rx_count(self, t):
        return (await self.read(H.treg(t, H.T_CTRL)) >> 4) & 7

    async def rx_drain(self, t):
        return [await self.read(H.treg(t, H.T_RXF)) for _ in range(await self.rx_count(t))]

    async def start_thread(self, t):
        await self.write(H.treg(t, H.T_CTRL), H.RUN)

    async def thread_state(self, t):
        xy = await self.read(H.treg(t, H.T_XY))
        return dict(pc=await self.read(H.treg(t, H.T_PC)), x=xy & 0xFFFF, y=xy >> 16,
                    running=bool(await self.read(H.treg(t, H.T_CTRL)) & 1))

    async def set_slots(self, sched):
        tbl = 0
        for i, s in enumerate(sched):
            if s is not None:
                tbl |= (8 | s) << (4 * i)
        await self.write(H.SLOT_LEN, len(sched) - 1)
        await self.write(H.SLOT_LO, tbl & 0xFFFFFFFF)
        await self.write(H.SLOT_HI, tbl >> 32)

    async def run(self, on=True):
        await self.write(H.CTRL, int(on))


async def setup(dut):
    bench = Bench(dut)
    await bench.start()
    return bench, Chip(bench)


async def run_asm(bench, chip, program, threads, sched, od=0):
    """Load `program`, configure `threads` ({n: dict(config..., txf=[...])}), then start
    every thread and finally the slot machine."""
    await chip.load_program(program)
    for n, cfg in threads.items():
        cfg = dict(cfg)
        txf = cfg.pop("txf", [])
        await chip.config_thread(n, **cfg)
        for w in txf:
            await chip.tx_push(n, w)
    await chip.set_slots(sched)
    await chip.write(H.OD, od)
    for n in threads:
        await chip.start_thread(n)
    bench.ref = None
    await chip.run(True)
    bench.ref = bench.cs_rise_t     # the slot machine starts a fixed few cycles after this


# ---- wave helpers -------------------------------------------------------------------

def bit(wave, t, pin):
    return (pbsim.at(wave, t) >> pin) & 1


def falls(wave, pin):
    return [c[0] for p, c in zip(wave, wave[1:]) if (p[1] >> pin) & 1 and not (c[1] >> pin) & 1]


def rises(wave, pin):
    return [c[0] for p, c in zip(wave, wave[1:]) if not (p[1] >> pin) & 1 and (c[1] >> pin) & 1]


def edge_gaps(wave, pin):
    """Time between successive edges on a pin. The pins start low, so a baseline
    (0, 0) entry is added so that the first edge counts."""
    wave = [(0, 0)] + list(wave)
    t = [c[0] for p, c in zip(wave, wave[1:]) if (p[1] ^ c[1]) >> pin & 1]
    return [b - a for a, b in zip(t, t[1:])]


def uart_frame(wave, pin, start):
    """Decode one 8N1 frame whose start edge is at `start`, like a 115200-baud receiver."""
    bits = [bit(wave, int(start + (k + 0.5) * BAUD), pin) for k in range(10)]
    assert bits[0] == 0 and bits[9] == 1, f"bad frame {bits}"
    return sum(bits[1 + i] << i for i in range(8))


# ---- tests -----------------------------------------------------------------------------

@cocotb.test()
async def test_id_and_registers(dut):
    bench, chip = await setup(dut)
    await chip.check_id()
    await chip.write(H.OD, 0xA5C3)
    assert await chip.read(H.OD) == 0xA5C3
    await chip.set_slots([0, 1, 2, None, 3])
    assert await chip.read(H.SLOT_LEN) == 4
    assert await chip.read(H.SLOT_LO) == 8 | (9 << 4) | (10 << 8) | (11 << 16)
    await chip.write(H.treg(5, H.T_DIV), 0x1234)
    assert await chip.read(H.treg(5, H.T_DIV)) == 0x1234
    await chip.write(H.treg(5, H.T_PINCFG), 0xABCD)
    assert await chip.read(H.treg(5, H.T_PINCFG)) == 0xABCD
    await chip.write(H.treg(5, H.T_MODE), 1 | 8 << 1)
    assert await chip.read(H.treg(5, H.T_MODE)) == 17
    assert await chip.read(H.STATUS) == 0, "threads halted and FIFOs empty after reset"
    await chip.tx_push(2, 0xDEADBEEF)
    assert await chip.tx_count(2) == 1
    await chip.write(H.treg(2, H.T_CTRL), H.FLUSH_TX)
    assert await chip.tx_count(2) == 0


@cocotb.test()
async def test_program_memory(dut):
    bench, chip = await setup(dut)
    rng = random.Random(7)
    words = [rng.getrandbits(32) for _ in range(40)]
    await chip.load_program(words, start=100, verify=True)
    # accesses are ignored while the slot machine runs
    await chip.run(True)
    await chip.write(H.PROG_ADDR, 100)
    await chip.write(H.PROG_DATA, 0)
    await chip.run(False)
    await chip.write(H.PROG_ADDR, 100)
    assert await chip.read(H.PROG_DATA) == words[0]


@cocotb.test()
async def test_uart_tx(dut):
    bench, chip = await setup(dut)
    byte = 0xA5
    await run_asm(bench, chip, pbsim.load("uart_tx.asm"), {0: dict(txf=[byte])}, SCHED)
    await bench.cycles(2500)
    wave = bench.wave
    s = falls(wave, 0)[0]
    assert bit(wave, s + 215, 0) == 0 and bit(wave, s + 216, 0) == 1, "bit time is not 216 cycles"
    assert uart_frame(wave, 0, s) == byte
    mwave, _ = pbsim.run(pbsim.load("uart_tx.asm"), [dict(txf=[byte])], SCHED, 2500)
    assert edge_gaps(wave, 0) == edge_gaps(mwave, 0), "edges differ from the model"


# ---- peers and protocol tests ---------------------------------------------------------

def uart_line(sent, start):
    """A 115200-baud sender: the stimulus for the line level at time t."""
    def line(t):
        n = (t - start) / BAUD
        if n < 0 or n >= 10 * len(sent):
            return 1
        frame, k = divmod(int(n), 10)
        return 1 if k == 9 else 0 if k == 0 else (sent[frame] >> (k - 1)) & 1
    return line


@cocotb.test()
async def test_uart_rx(dut):
    bench, chip = await setup(dut)
    sent = [0x5A, 0xC3]
    line = uart_line(sent, 1003)     # relative to the start of the run; not on a slot boundary
    bench.stim = lambda t, pins, oe: line(t - bench.ref) if bench.ref is not None else 1
    await run_asm(bench, chip, pbsim.load("uart_rx.asm"), {0: dict()}, SCHED)
    await bench.cycles(6500)
    await chip.run(False)
    assert await chip.rx_drain(0) == sent


@cocotb.test()
async def test_spi_master(dut):
    """Mode 0 SPI master. MISO is on ui[3] (P8), so in_base = 8, which is also how it
    would be wired on the board (P0 is the MOSI output)."""
    bench, chip = await setup(dut)
    tx, rx = 0x3C, 0xA5
    state = dict(prev_sck=0, bitn=0, miso=(rx >> 7) & 1)

    def slave(t, pins, oe):
        sck, cs = (pins >> 1) & 1, (pins >> 2) & 1
        if state["prev_sck"] and not sck and not cs:       # falling SCK edge: next bit
            state["bitn"] += 1
            state["miso"] = (rx >> (7 - state["bitn"])) & 1 if state["bitn"] < 8 else 0
        if cs:
            state["bitn"], state["miso"] = 0, (rx >> 7) & 1
        state["prev_sck"] = sck
        return state["miso"] << 8
    bench.stim = slave
    cfg = dict(txf=[tx], msb=True, word_bits=8, side_base=1, in_base=8)
    await run_asm(bench, chip, pbsim.load("spi_master.asm"), {0: cfg}, SCHED)
    await bench.cycles(3500)
    wave = bench.wave
    r = rises(wave, 1)
    assert len(r) == 8, f"SCK rises {r}"
    assert r[1] - r[0] == 40, "SCK period is not 40 cycles (625 kHz)"
    assert all(not bit(wave, e - 1, 2) for e in r), "CS_N not low during the transfer"
    assert sum(bit(wave, e - 1, 0) << (7 - i) for i, e in enumerate(r)) == tx, "MOSI bits wrong"
    assert bit(wave, bench.t, 2) == 1, "CS_N not back high"
    await chip.run(False)
    assert await chip.rx_drain(0) == [rx]


@cocotb.test()
async def test_i2c_master(dut):
    """The same clock-stretching slave as the model test, on the real pads
    (SDA = P0, SCL = P1, open drain). Checks data, ACKs and the 100 kHz timing."""
    bench, chip = await setup(dut)
    addr, data, stretch = 0x3A, 0x5A, 600
    sl = pbsim.I2CSlave(addr, stretch=stretch)
    bench.stim = lambda t, pins, oe: sl(t, pins, oe)
    cfg = dict(txf=[addr << 1, data], msb=True, word_bits=8, side_base=1)
    await run_asm(bench, chip, pbsim.load("i2c_master_write.asm"), {0: cfg}, SCHED, od=3)
    await bench.cycles(12500)
    assert sl.rx == [data], f"slave got {[hex(b) for b in sl.rx]}"
    await chip.run(False)
    assert await chip.rx_drain(0) == [0, 0], "ACKs"
    assert len(sl.starts) == 1 and len(sl.stops) == 1
    lows = [b[0] - a[0] for a, b in zip(sl.edges, sl.edges[1:]) if a[1] == 0]
    highs = [b[0] - a[0] for a, b in zip(sl.edges, sl.edges[1:]) if a[1] == 1]
    assert min(lows) >= 118 and min(highs) >= 100, f"SCL low {min(lows)}, high {min(highs)} cycles"
    assert max(lows) >= stretch, "clock stretch not seen"
    first_fall = next(t for t, v in sl.edges if v == 0 and t > sl.starts[0])
    last_rise = max(t for t, v in sl.edges if v == 1 and t < sl.stops[0])
    assert first_fall - sl.starts[0] >= 100 and sl.stops[0] - last_rise >= 100

    # Wrong address: NACK then STOP. The host queues only the address and pushes the data
    # word after it has seen an ACK, because a queued word would start a second
    # transaction as soon as the STOP is done (the thread cannot be flushed in time).
    await bench.start()
    wrong = pbsim.I2CSlave(0x11)
    bench.stim = lambda t, pins, oe: wrong(t, pins, oe)
    await run_asm(bench, chip, pbsim.load("i2c_master_write.asm"), {0: dict(cfg, txf=[addr << 1])}, SCHED, od=3)
    await bench.cycles(5000)
    await chip.run(False)
    assert await chip.rx_drain(0) == [1] and wrong.rx == [] and len(wrong.stops) == 1


@cocotb.test()
async def test_concurrent_uarts_and_loopback(dut):
    """Two UART transmitters on different pins plus a receiver listening to the first
    one's line, all running from one program memory at the same time."""
    bench, chip = await setup(dut)
    # P0 and P2 are driven by threads 0 and 1; thread 2 receives P0 (a pulled-up line)
    bench.stim = lambda t, pins, oe: (pins & 1 if oe & 1 else 1) | 0b100 * 0
    prog_tx, prog_rx = pbsim.load("uart_tx.asm"), pbsim.load("uart_rx.asm")
    rx_base = len(prog_tx)
    prog_rx = [w if (w >> 28) != 0 else (w & ~0x1FF) | ((w & 0x1FF) + rx_base) for w in prog_rx]
    sched = [0, 1, 2, None]
    cfgs = {
        0: dict(txf=[0x5A, 0xC3]),
        1: dict(txf=[0x81], set_base=2, out_base=2),
        2: dict(pc=rx_base),
    }
    await run_asm(bench, chip, prog_tx + prog_rx, cfgs, sched)
    await bench.cycles(6000)
    wave = bench.wave
    s0 = falls(wave, 0)
    assert uart_frame(wave, 0, s0[0]) == 0x5A
    assert uart_frame(wave, 2, falls(wave, 2)[0]) == 0x81
    await chip.run(False)
    assert await chip.rx_drain(2) == [0x5A, 0xC3], "loopback receiver"
    mwave, _ = pbsim.run(prog_tx + prog_rx, [dict(txf=[0x5A, 0xC3]), dict(txf=[0x81], set_base=2, out_base=2), dict(pc=rx_base)],
                         sched, 6000, lambda t, p, d: 1)
    assert edge_gaps(wave, 2) == edge_gaps(mwave, 2), "thread 1 timing differs from the model"


@cocotb.test()
async def test_bubbles_in_hardware(dut):
    """A slot table that breaks the once-per-4-slots rule wastes the slot but must not
    change what the thread does."""
    bench, chip = await setup(dut)
    byte = 0x96
    ref = None
    for sched in ([0, None, None, None], [0, 0, None, None], [0, 0, 0, 0], [0, 0, None, None, 0, 0, None, None]):
        await bench.start()
        await run_asm(bench, chip, pbsim.load("uart_tx.asm"), {0: dict(txf=[byte])}, sched)
        await bench.cycles(2600)
        g = edge_gaps(bench.wave, 0)
        assert uart_frame(bench.wave, 0, falls(bench.wave, 0)[0]) == byte
        if ref is None:
            ref = g
        assert g == ref, f"{sched}: edges differ"


@cocotb.test()
async def test_fifo_backpressure_and_illegal_opcode(dut):
    bench, chip = await setup(dut)
    # push stalls with a full RX FIFO; each host pop lets exactly one more push through
    await run_asm(bench, chip, pbsim.assemble("again: push\n jmp again"), {0: dict()}, SCHED)
    await bench.cycles(300)
    await chip.run(False)
    assert await chip.rx_count(0) == H.FIFO_DEPTH
    await chip.run(True)
    await chip.read(H.treg(0, H.T_RXF))
    await bench.cycles(300)
    await chip.run(False)
    assert await chip.rx_count(0) == H.FIFO_DEPTH
    # an illegal opcode halts the thread
    await bench.start()
    await run_asm(bench, chip, [0x8 << 28], {0: dict()}, SCHED)
    await bench.cycles(100)
    await chip.run(False)
    assert not (await chip.thread_state(0))["running"]
    # pull on an empty TX FIFO waits, then continues when the host writes a word
    await bench.start()
    await run_asm(bench, chip, pbsim.assemble("pull\n out x, 8\n halt"), {0: dict()}, SCHED)
    await bench.cycles(200)
    assert (await chip.thread_state(0))["pc"] == 0
    await chip.tx_push(0, 0x2A)
    await bench.cycles(200)
    st = await chip.thread_state(0)
    assert st["x"] == 0x2A and not st["running"]


# ---- random programs against the reference model ---------------------------------------
#
# Random programs, thread configurations, slot tables (including ones that force
# bubbles) and pin stimulus run on the RTL, and everything visible from outside is
# compared with tools/pbsim.py: the pin waveform, the output enables, and (after the
# slot machine is stopped) every thread's pc, X, Y, run flag, RX FIFO contents and TX
# FIFO fill level. Pin timing is compared exactly; the only free constants are the pad
# latencies L_OUT (grant to pin change) and D_IN (pin to the cycle the model samples it),
# which are measured by test_latency and then required to hold for every random case.

L_OUT = 9     # model cycle t appears on the pads at run start + t + L_OUT (measured by test_latency)
D_IN = 5      # the model sees at cycle t what the pad had at run start + t + D_IN (measured)


def rand_case(seed):
    rng = random.Random(seed)
    nthr = rng.randint(1, 4)
    n = rng.randint(8, 40)
    msb_wb = []
    cfgs = []
    for i in range(nthr):
        msb = rng.random() < 0.5
        wb = rng.choice([8, 16, 32]) if msb else rng.choice([8, 32])
        if msb:
            msb_wb.append(wb)
        cfgs.append(dict(pc=rng.randrange(n), div=rng.choice([1, 1, 1, 2, 3]), set_base=rng.randrange(16),
                         out_base=rng.randrange(16), side_base=rng.randrange(16), in_base=rng.randrange(16),
                         msb=msb, word_bits=wb, txf=[rng.getrandbits(32) for _ in range(rng.randint(0, 4))]))
    nmax = min(msb_wb + [32])
    words = []
    for _ in range(n):
        op = rng.choices([0, 1, 2, 3, 4, 6, 7, 5, 8], [6, 4, 6, 6, 3, 5, 3, 1, 0.3])[0]
        delay = rng.choice([0, 0, 0, 1, 2, 3, 7, rng.randrange(40)])
        side = (8 | rng.randrange(8)) if rng.random() < 0.4 else 0
        if op == 0:
            cond = rng.randrange(8)
            opr = rng.randrange(16) << 12 | cond << 9 | rng.randrange(n)
        elif op == 1:
            opr = rng.randrange(2) << 4 | rng.randrange(16)
        elif op == 2:
            d = rng.randrange(4)
            opr = d << 13 | rng.randrange(32 if d < 2 else 256)
        elif op == 3:
            opr = rng.randrange(5) << 13 | rng.randint(1, nmax)
        elif op == 6:
            opr = rng.randrange(4) << 13 | rng.randint(1, 32)
        else:
            opr = 0
        words.append(op << 28 | delay << 20 | side << 16 | opr)
    sched = [rng.choice(list(range(nthr)) + [None] * 2) for _ in range(rng.randint(1, 16))]
    if all(x is None for x in sched):
        sched[0] = 0
    # random stimulus on the 13 input pins: piecewise constant, so both sides can look it up
    times, vals, t = [0], [rng.getrandbits(13)], 0
    for _ in range(400):
        t += rng.randint(3, 60)
        times.append(t)
        vals.append(rng.getrandbits(13))
    import bisect
    stim = lambda r: vals[bisect.bisect_right(times, r) - 1] if r >= 0 else vals[0]
    return dict(seed=seed, words=words, cfgs=cfgs, sched=sched, od=rng.getrandbits(16), stim=stim,
                cycles=rng.randint(200, 1200))


async def run_rtl(bench, chip, c, trace=None):
    await bench.start()
    if trace is not None:
        cocotb.start_soon(rtl_exec_trace(bench, trace))
    bench.stim = lambda t, pins, oe: c["stim"](t - bench.ref) if bench.ref is not None else 0
    await chip.load_program(c["words"])
    for n, cfg in enumerate(c["cfgs"]):
        cfg = dict(cfg)
        txf = cfg.pop("txf")
        await chip.config_thread(n, **cfg)
        for w in txf:
            await chip.tx_push(n, w)
    await chip.set_slots(c["sched"])
    await chip.write(H.OD, c["od"])
    for n in range(len(c["cfgs"])):
        await chip.start_thread(n)
    bench.reset_wave()
    bench.ref = None
    await chip.run(True)
    t_on = bench.ref = bench.cs_rise_t
    await bench.cycles(c["cycles"])
    await chip.run(False)
    n_cycles = bench.cs_rise_t - t_on
    await bench.cycles(20)
    out = dict(wave=[(t - t_on, p) for t, p in bench.wave], oe=bench.oe, n=n_cycles, th=[], x=list(bench.xlog))
    for n in range(len(c["cfgs"])):
        st = await chip.thread_state(n)
        st["tx_left"] = await chip.tx_count(n)
        st["rx"] = await chip.rx_drain(n)
        out["th"].append(st)
    return out


def run_model(c, n, d_in, trace=None):
    final = {}
    wave, th = pbsim.run(c["words"], [dict(cfg) for cfg in c["cfgs"]], c["sched"], n,
                         lambda t, pins, dirs: c["stim"](t + d_in), final, trace)
    return wave, th, final


DISASM = {0: "jmp", 1: "wait", 2: "set", 3: "out", 4: "pull", 5: "halt", 6: "in", 7: "push"}


def dis(w):
    return f"{DISASM.get(w >> 28, 'ill')} d={(w >> 20) & 255} side={(w >> 16) & 15:#x} opr={w & 0xFFFF:#06x}"


async def rtl_exec_trace(bench, trace):
    """RTL simulation only: log every instruction as it reaches the execute stage."""
    core = bench.dut.user_project.core
    while True:
        await RisingEdge(bench.dut.clk)
        if bench.ref is not None and core.p3_v.value == 1:
            trace.append((bench.t - bench.ref, int(core.p3_t.value), int(core.instr_q.value)))


def compare(c, rtl, l_out, d_in):
    if rtl["x"]:
        return f"outputs went X/Z after reset: {rtl['x'][:3]}"
    wave, th, final = run_model(c, rtl["n"], d_in)
    exp, last = [], 0
    for t, p in wave[1:]:
        p &= 0x7FFF
        if p != last:
            exp.append((t + l_out, p))
            last = p
    if exp != rtl["wave"]:
        return f"pin waveform differs: model {exp[:6]}.. vs rtl {rtl['wave'][:6]}.."
    p, d, od = final["pins"], final["dirs"], c["od"]
    exp_oe = ((od & d & ~p) | (~od & d)) & 0xFF
    if rtl["oe"] != exp_oe:
        return f"uio_oe {rtl['oe']:#x} != model {exp_oe:#x}"
    for i, (h, m) in enumerate(zip(rtl["th"], th)):
        got = (h["pc"], h["x"], h["y"], h["running"], h["rx"], h["tx_left"])
        want = (m.pc, m.x, m.y, not m.halted, m.rxf, len(m.txf))
        if got != want:
            return f"thread {i}: rtl {got} != model {want}"
    return None


@cocotb.test()
async def test_latency(dut):
    """Measure how the pads line up with the model, and print the constants."""
    bench, chip = await setup(dut)
    await run_asm(bench, chip, pbsim.assemble("set pins, 1"), {0: dict()}, SCHED)
    await bench.cycles(100)
    first = bench.wave[0][0] - bench.ref
    dut._log.info(f"output latency: pin change at run start + {first} for a grant at model cycle 0")
    assert first == L_OUT, f"L_OUT is {first}, not {L_OUT}"
    # input latency: a `wait` on a pin that rises at a known cycle; sweep the rise
    # time across one slot period to find the exact sampling cycle
    seen = {}
    for r0 in range(40, 48):
        await bench.start()
        bench.stim = lambda t, pins, oe: (1 << 5) if bench.ref is not None and t - bench.ref >= r0 else 0
        await run_asm(bench, chip, pbsim.assemble("wait 1, 5\n set pins, 1"), {0: dict()}, SCHED)
        await bench.cycles(120)
        seen[r0] = bench.wave[0][0] - bench.ref
    dut._log.info(f"pin rise at r0 -> output at: {seen}")
    for r0, t_out in seen.items():
        # the model's wait completes at the first grant t (a multiple of 4) with t + D_IN >= r0;
        # the `set` that follows runs one grant (4 cycles) later
        t_wait = -(-(r0 - D_IN) // 4) * 4
        assert t_out == t_wait + 4 + L_OUT, f"r0={r0}: rtl {t_out} vs model {t_wait + 4 + L_OUT}"


@cocotb.test()
async def test_random_vs_model(dut):
    bench, chip = await setup(dut)
    if os.environ.get("TRACE_CASE"):      # debugging: first divergence of one case
        c = rand_case(int(os.environ["TRACE_CASE"]))
        rt = []
        rtl = await run_rtl(bench, chip, c, rt)
        mt = []
        run_model(c, rtl["n"], D_IN, mt)
        dut._log.info("program:\n" + "\n".join(f"  {i:2d}: {dis(w)}" for i, w in enumerate(c["words"])))
        dut._log.info(f"cfgs {c['cfgs']}\nsched {c['sched']} od {c['od']:#x}")
        for k, (m, r) in enumerate(zip(mt, rt)):
            ok = (m[1], m[3]) == (r[1], r[2]) and r[0] - m[0] == L_OUT
            dut._log.info(f"{'  ' if ok else '!!'} #{k} model t={m[0]} thr{m[1]} pc{m[2]} {dis(m[3])} done={m[4]} | rtl t={r[0]} thr{r[1]} {dis(r[2])}")
            if not ok and k > 3:
                break
        wave, th, final = run_model(c, rtl["n"], D_IN)
        exp, last = [], 0
        for t, p in wave[1:]:
            p &= 0x7FFF
            if p != last:
                exp.append((t + L_OUT, p))
                last = p
        dut._log.info(f"n={rtl['n']} model events {exp}")
        dut._log.info(f"rtl   events {rtl['wave']}")
        dut._log.info(f"final: {compare(c, rtl, L_OUT, D_IN)}")
        return
    n_cases = int(os.environ.get("RANDOM_CASES", "2" if GATES else "24"))   # gate level is much slower
    seed0 = int(os.environ.get("RANDOM_SEED", "1000"))
    bad = []
    for k in range(n_cases):
        c = rand_case(seed0 + k)
        rtl = await run_rtl(bench, chip, c)
        err = compare(c, rtl, L_OUT, D_IN)
        dut._log.info(f"case seed {c['seed']}: {len(c['cfgs'])} threads, sched {c['sched']}, "
                      f"{rtl['n']} cycles, {len(rtl['wave'])} pin events -> {'OK' if not err else err}")
        if err:
            bad.append((c["seed"], err))
    assert not bad, f"{len(bad)} of {n_cases} random cases differ from the model: {bad[:3]}"
