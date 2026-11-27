"""Peers and scenarios (stdlib only).

A scenario is a program, a peer (what sits on the other end of the wires) and
the checks. The same scenarios run on the model (python3 tools/pbsim.py) and on
the RTL (test/test_peers.py), so both are held to the same protocol checks.

A peer is a callable (t, out_pins, dirs) -> 16-bit input vector, called once per
cycle in order, so it may keep state. out_pins and dirs are the chip's outputs.
"""
import pbsim
from pbsim import BAUD_CYCLES, SCHED, at


# ---------------------------------------------------------------- peers

class UartSender:
    """Open loop: back-to-back 8N1 frames on one input pin at the nominal baud rate."""

    def __init__(self, data, start, pin=0, cyc=BAUD_CYCLES):
        self.data, self.start, self.pin, self.cyc = data, start, pin, cyc

    def __call__(self, t, pins, dirs):
        n = (t - self.start) / self.cyc
        if n < 0 or n >= 10 * len(self.data):
            return 1 << self.pin
        frame, k = divmod(int(n), 10)
        bit = 1 if k == 9 else 0 if k == 0 else (self.data[frame] >> (k - 1)) & 1
        return bit << self.pin


class SpiSlave:
    """Mode 0 slave. Reads the master's MOSI/SCK/CS_N from its output pins; its MISO
    is input pin 0. Bit 7 is valid once CS_N falls, then MISO shifts on falling SCK."""

    def __init__(self, reply, mosi=0, sck=1, cs=2):
        self.reply, self.mosi, self.sck, self.cs = reply, mosi, sck, cs
        self.prev_sck, self.prev_cs, self.idx, self.cur, self.miso, self.rx = 0, 1, 0, 0, 0, []

    def __call__(self, t, pins, dirs):
        sck, cs, mosi = (pins >> self.sck) & 1, (pins >> self.cs) & 1, (pins >> self.mosi) & 1
        if not cs:
            if self.prev_cs:
                self.idx, self.cur, self.miso = 0, 0, (self.reply >> 7) & 1
            elif sck > self.prev_sck:
                self.cur, self.idx = (self.cur << 1) | mosi, self.idx + 1
                if self.idx == 8:
                    self.rx.append(self.cur)
            elif sck < self.prev_sck:
                self.miso = (self.reply >> (7 - self.idx)) & 1 if self.idx < 8 else 0
        self.prev_sck, self.prev_cs = sck, cs
        return self.miso


class SpiMaster:
    """Mode 0 master for a slave thread. It drives MOSI (input pin 0), SCK (pin 1) and
    CS_N (pin 2) and reads the slave's MISO from output pin 3. Every frame: CS_N low,
    `setup` cycles, 8 clocks of `period` cycles (MOSI changes on the falling edge, MISO is
    sampled on the rising edge), CS_N high for `gap` cycles. It also records the cycles in
    which MISO changes while SCK is high, and in which the slave still drives MISO well
    after CS_N went high (a slave on a shared bus must let go of the line)."""

    def __init__(self, frames, start=200, period=160, setup=100, gap=200, miso=3):
        self.frames, self.start, self.period, self.setup, self.miso = frames, start, period, setup, miso
        self.length = setup + 8 * period + 40 + gap
        self.rx, self.cur, self.nbits, self.rise_bit, self.glitch, self.stray = [], 0, 0, 0, [], []

    def __call__(self, t, pins, dirs):
        idle = 1 << 2                                    # CS_N high, SCK low, MOSI low
        driven = (dirs >> self.miso) & 1
        if t < self.start:
            if driven:
                self.stray.append(t)
            return idle
        n, r = divmod(t - self.start, self.length)
        frame_end = self.setup + 8 * self.period + 40
        if n >= len(self.frames) or r >= frame_end:
            if driven and (n >= len(self.frames) or r >= frame_end + 80):
                self.stray.append(t)
            return idle
        w = r - self.setup                               # cycles since the first clock window
        if w < 0:
            return (self.frames[n] >> 7) & 1             # CS_N low, first MOSI bit ready
        if w >= 8 * self.period:
            return 0                                     # CS_N still low, SCK low
        i, phase = divmod(w, self.period)
        sck = int(phase >= self.period // 2)
        miso = (pins >> self.miso) & 1
        if phase == self.period // 2:                    # rising edge: sample MISO
            self.cur, self.nbits, self.rise_bit = (self.cur << 1) | miso, self.nbits + 1, miso
            if self.nbits == 8:
                self.rx.append(self.cur)
                self.cur = self.nbits = 0
        elif sck and miso != self.rise_bit:
            self.glitch.append(t)
        return ((self.frames[n] >> (7 - i)) & 1) | sck << 1


class I2CSlave:
    """Open-drain bus: SDA = pin 0, SCL = pin 1 (od = pins that are open-drain).
    ACKs its address and data bytes, can stretch SCL after the address ACK, and
    answers reads from `reply` (it sends bytes until the master NACKs)."""

    def __init__(self, addr, od=3, stretch=0, reply=()):
        self.addr, self.od, self.stretch, self.reply = addr, od, stretch, list(reply)
        self.sda = self.scl = 1  # bus levels in the previous cycle
        self.drive_sda = self.drive_scl = 1  # 0 = the slave pulls the line low
        self.hold = self.bits = self.byte = self.txbit = self.tx = 0
        self.mode, self.first, self.ack, self.read, self.master_nack = "idle", True, False, False, False
        self.rx, self.edges, self.starts, self.stops = [], [], [], []

    def _next_byte(self):
        self.tx = self.reply.pop(0) if self.reply else 0xFF
        self.txbit, self.mode = 0, "tx"
        self.drive_sda = (self.tx >> 7) & 1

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
            self.mode, self.drive_sda = "idle", 1
            self.stops.append(t)
        elif rise and self.mode == "rx" and self.bits < 8:
            self.byte, self.bits = (self.byte << 1) | sda, self.bits + 1
        elif rise and self.mode == "mack":  # the master's ACK/NACK for a byte we sent
            self.master_nack = bool(sda)
        elif fall and self.mode == "rx" and self.bits == 8:  # 9th clock: ACK slot
            if self.first:
                self.ack, self.read = (self.byte >> 1) == self.addr, bool(self.byte & 1)
            else:
                self.ack = True
                self.rx.append(self.byte)
            self.drive_sda = 0 if self.ack else 1
            if self.first and self.ack and self.stretch:
                self.drive_scl, self.hold = 0, self.stretch
            self.mode = "ack"
        elif fall and self.mode == "ack":  # end of the ACK clock
            self.drive_sda = 1
            if not self.ack:
                self.mode = "idle"
            elif self.read:
                self._next_byte()
            else:
                self.mode, self.bits, self.byte, self.first = "rx", 0, 0, False
        elif fall and self.mode == "tx":
            self.txbit += 1
            if self.txbit < 8:
                self.drive_sda = (self.tx >> (7 - self.txbit)) & 1
            else:
                self.drive_sda, self.mode = 1, "mack"
        elif fall and self.mode == "mack":
            if self.master_nack:
                self.mode = "idle"
            else:
                self._next_byte()
        if self.hold:
            self.hold -= 1
            self.drive_scl = 0 if self.hold else 1
        self.sda, self.scl = sda, scl
        return sda | scl << 1


class I2CMaster:
    """Standard-mode (100 kHz at 25 MHz) master for a target thread. SDA is input pin 0, SCL is
    input pin 1. The chip's SDA is open drain on output pin 0 and pulls the line low when
    dirs & ~pins has bit 0 set; the bus is the AND of the master and the chip.
    steps: ('w', addr, [bytes]) a write, ('a', addr) an address byte only, ('r', addr, n) a
    read of n bytes (the master ACKs all but the last). Steps are joined by STOP and START;
    `restart` lists the step numbers that follow a repeated START instead. Records the ACK bits, the bytes read, and any
    cycle in which the chip changed SDA while SCL was high."""

    P = 250                                              # cycles per SCL period (10 us)

    def __init__(self, steps, restart=()):
        self.sda, self.scl, self.samples = [], [], {}
        self.acks, self.rx, self.glitch, self.cur, self.nbits = [], [], [], 0, 0
        self.prev_low = 0
        h = self.P // 2

        def hold(n, sda, scl):
            self.sda.extend([sda] * n)
            self.scl.extend([scl] * n)

        def bit(master_bit, kind):                       # one clock; kind: None, 'ack' or 'data'
            hold(h, master_bit, 0)
            if kind:
                self.samples[len(self.sda) + h // 2] = kind
            hold(h, master_bit, 1)

        hold(300, 1, 1)                                  # bus free
        for i, step in enumerate(steps):
            if i in restart:                             # repeated START
                hold(h, 1, 0)
                hold(h, 1, 1)
            hold(h, 0, 1)                                # START: SDA falls while SCL is high
            kind, addr = step[0], step[1]
            byte = addr << 1 | (kind == 'r')
            for k in range(8):
                bit((byte >> (7 - k)) & 1, None)
            bit(1, 'ack')                                # the target ACKs the address
            if kind == 'w':
                for b in step[2]:
                    for k in range(8):
                        bit((b >> (7 - k)) & 1, None)
                    bit(1, 'ack')
            elif kind == 'r':
                for j in range(step[2]):
                    for k in range(8):
                        bit(1, 'data')                   # the target drives SDA
                    bit(0 if j < step[2] - 1 else 1, None)
            if i + 1 not in restart:                     # STOP
                hold(h, 0, 0)
                hold(h, 0, 1)
                hold(h, 1, 1)
                hold(300, 1, 1)

    def __call__(self, t, pins, dirs):
        m_sda, m_scl = (self.sda[t], self.scl[t]) if t < len(self.sda) else (1, 1)
        low = (dirs & ~pins) & 1                         # the chip pulls SDA low
        if low != self.prev_low and m_scl:
            self.glitch.append(t)
        self.prev_low = low
        bus = m_sda & (0 if low else 1)
        kind = self.samples.get(t)
        if kind == 'ack':
            self.acks.append(bus)
        elif kind == 'data':
            self.cur, self.nbits = (self.cur << 1) | bus, self.nbits + 1
            if self.nbits == 8:
                self.rx.append(self.cur)
                self.cur = self.nbits = 0
        self.last_low = low
        return bus | m_scl << 1


def crc8_maxim(data):
    """Dallas/Maxim CRC-8 (polynomial 0x31, reflected 0x8C), bit by bit."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8C if crc & 1 else crc >> 1
    return crc


assert crc8_maxim(b"123456789") == 0xA1                  # catalogue check value of CRC-8/MAXIM-DOW


class OneWireDevice:
    """A 1-Wire device on DQ: input pin 0, open drain on output pin 0 (the chip pulls the line low
    when dirs & ~pins has bit 0 set). It answers a reset with a presence pulse (30 us after the
    release, 120 us long), reads a command byte (sampling 30 us after each falling edge) and, for
    Read ROM (0x33), sends `rom` LSB first (a 0 is a 30 us low pulse from the falling edge).
    present=False models a bus with only a pull-up. It records timing violations of the master:
    reset low under 480 us, write-1 or read low pulse outside 1-15 us, write-0 low outside 60-120 us,
    a slot shorter than 60 us."""

    US = 25                                              # cycles per microsecond at 25 MHz

    def __init__(self, rom, present=True):
        self.present = present
        self.bits = [(b >> i) & 1 for b in rom for i in range(8)]
        self.prev_low, self.fall, self.prev_fall = 0, None, None
        self.drive_until, self.presence_at, self.sample_at = -1, None, None
        self.state, self.cmd, self.nbits, self.pos = "idle", 0, 0, 0
        self.resets, self.cmds, self.violations = 0, [], []
        self.slot_low = self.slot_bit = self.pending_state = None

    def check_write(self, t):
        # a write slot is judged once both its low time and the sampled bit are known
        if self.slot_low is None or self.slot_bit is None:
            return
        ok = 1 <= self.slot_low <= 15 if self.slot_bit == 1 else 60 <= self.slot_low <= 120
        if not ok:
            self.violations.append(f"write-{self.slot_bit} low pulse of {self.slot_low:.1f} us at cycle {t}")
        self.slot_low = self.slot_bit = None

    def __call__(self, t, pins, dirs):
        us = self.US
        m_low = (dirs & ~pins) & 1
        bus = 0 if (m_low or t < self.drive_until) else 1
        if not self.present:
            return bus
        if m_low and not self.prev_low:                  # the master pulls DQ low
            if self.prev_fall is not None and t - self.prev_fall < 60 * us and self.state in ("cmd", "rom"):
                self.violations.append(f"slot of {(t - self.prev_fall) / us:.1f} us at cycle {t}")
            self.fall = t
            if self.state == "cmd":
                self.sample_at = t + 30 * us
                self.slot_low = self.slot_bit = None
            elif self.state == "rom" and self.pos < len(self.bits):
                bit = self.bits[self.pos]
                self.pos += 1
                if bit == 0:
                    self.drive_until = t + 30 * us
        elif not m_low and self.prev_low:                # the master releases DQ
            low = (t - self.fall) / us
            if low >= 400:                               # reset pulse
                if low < 480:
                    self.violations.append(f"reset low only {low:.0f} us")
                self.resets += 1
                self.presence_at = t + 30 * us
                self.state, self.cmd, self.nbits, self.pos, self.prev_fall = "cmd", 0, 0, 0, None
                self.pending_state = None
            elif self.state == "rom":
                if not 1 <= low <= 15:
                    self.violations.append(f"read slot low pulse of {low:.1f} us at cycle {t}")
            elif self.state == "cmd":
                self.slot_low = low
                self.check_write(t)
                if self.pending_state:
                    self.state, self.pending_state = self.pending_state, None
        if self.presence_at is not None and t == self.presence_at:
            self.drive_until, self.presence_at = t + 120 * us, None
        if self.sample_at is not None and t == self.sample_at:
            bit = bus                                    # the device is not driving here
            self.slot_bit = bit
            self.check_write(t)
            self.cmd |= bit << self.nbits
            self.nbits += 1
            self.sample_at = None
            if self.nbits == 8:
                self.cmds.append(self.cmd)
                self.pos = 0
                nxt = "rom" if self.cmd == 0x33 else "idle"
                if m_low:
                    self.pending_state = nxt             # the last write slot is still running
                else:
                    self.state = nxt
        if m_low and not self.prev_low:
            self.prev_fall = t
        self.prev_low = m_low
        return bus


class Ps2Device:
    """Open loop PS/2 device: clock = input pin 1, data = input pin 0. Data changes
    while the clock is high; the host samples on the falling edge."""

    def __init__(self, data, start, half=750, clk=1, dat=0):
        self.bits = []
        for b in data:
            parity = (bin(b).count("1") + 1) & 1  # odd parity over the data bits
            self.bits += [0] + [(b >> i) & 1 for i in range(8)] + [parity, 1]
        self.start, self.half, self.clk, self.dat = start, half, clk, dat

    def __call__(self, t, pins, dirs):
        n = (t - self.start) // (2 * self.half)
        if t < self.start or n >= len(self.bits):
            return 1 << self.clk | 1 << self.dat
        clk = 1 if (t - self.start) % (2 * self.half) < self.half else 0
        return self.bits[n] << self.dat | clk << self.clk


class PulseGen:
    """Open loop: high pulses (start, width) in cycles on one input pin."""

    def __init__(self, pulses, pin=0):
        self.pulses, self.pin = pulses, pin

    def __call__(self, t, pins, dirs):
        return int(any(s <= t < s + w for s, w in self.pulses)) << self.pin


# ---------------------------------------------------------------- decoders

def pulses(wave, pin):
    """[(rise cycle, high width, cycles to the next rise or None)] for each complete
    high pulse on `pin` of a waveform [(cycle, pins)]. Widths are in cycles."""
    edges, last = [], (wave[0][1] >> pin) & 1
    for c, p in wave[1:]:
        v = (p >> pin) & 1
        if v != last:
            edges.append((c, v))
            last = v
    rises = [c for c, v in edges if v]
    falls = [c for c, v in edges if not v]
    out = []
    for i, r in enumerate(rises):
        f = next((x for x in falls if x > r), None)
        if f is None:
            break
        out.append((r, f - r, rises[i + 1] - r if i + 1 < len(rises) else None))
    return out


def i2c_timing(sl, stretch=0):
    """Standard mode at 25 MHz: SCL low >= 4.7 us (118 cycles), high >= 4.0 us (100),
    START hold and STOP setup >= 4.0 us."""
    lows = [b[0] - a[0] for a, b in zip(sl.edges, sl.edges[1:]) if a[1] == 0]
    highs = [b[0] - a[0] for a, b in zip(sl.edges, sl.edges[1:]) if a[1] == 1]
    assert min(lows) >= 118 and min(highs) >= 100, f"SCL low {min(lows)}, high {min(highs)} cycles"
    if stretch:
        assert max(lows) >= stretch, "the slave's clock stretch never showed on the bus"
    first_fall = next(t for t, v in sl.edges if v == 0 and t > sl.starts[0])
    last_rise = max(t for t, v in sl.edges if v == 1 and t < sl.stops[0])
    assert first_fall - sl.starts[0] >= 100, "START hold under 4 us"
    assert sl.stops[0] - last_rise >= 100, "STOP setup under 4 us"


# ---------------------------------------------------------------- scenarios

def uart_rx():
    sent = [0x5A, 0xC3]

    def check(res):
        assert res["rxf"][0] == sent, f"rx got {[hex(b) for b in res['rxf'][0]]}"
    return dict(name="uart_rx", asm="uart_rx.asm", threads=[dict()], cycles=6000,
                peer=UartSender(sent, start=1003), check=check)


def spi():
    tx, rx = 0x3C, 0xA5
    slave = SpiSlave(rx)

    def check(res):
        wave = res["wave"]
        rises = [cur[0] for prev, cur in zip(wave, wave[1:]) if not prev[1] & 2 and cur[1] & 2]
        assert len(rises) == 8 and all(b - a == 40 for a, b in zip(rises, rises[1:])), f"SCK rises {rises}"
        assert all(not at(wave, e) & 4 for e in rises), "CS_N not low during the transfer"
        assert sum((at(wave, e) & 1) << (7 - i) for i, e in enumerate(rises)) == tx, "MOSI bits wrong"
        assert wave[-1][1] & 4, "CS_N not back high"
        assert slave.rx == [tx], f"slave got {slave.rx}"
        assert res["rxf"][0] == [rx], f"master got {res['rxf'][0]}"
    return dict(name="spi_mode0", asm="spi_master.asm", cycles=3000, peer=slave, check=check,
                threads=[dict(txf=[tx], msb=True, word_bits=8, side_base=1)])


def i2c_write():
    addr, data, stretch = 0x3A, 0x5A, 600
    sl = I2CSlave(addr, stretch=stretch)

    def check(res):
        assert sl.rx == [data], f"slave got {[hex(b) for b in sl.rx]}"
        assert res["rxf"][0] == [0, 0], f"host saw acks {res['rxf'][0]}"
        assert len(sl.starts) == 1 and len(sl.stops) == 1, "need exactly one START and one STOP"
        i2c_timing(sl, stretch)
    return dict(name="i2c_write_stretch", asm="i2c_master_write.asm", cycles=12000, peer=sl, check=check,
                threads=[dict(txf=[addr << 1, data], msb=True, word_bits=8, side_base=1)])


def i2c_write_nack():
    sl = I2CSlave(0x11)  # nobody home at 0x3a

    def check(res):
        # the data word is still queued after the abort, so it starts a second
        # transaction (address 0x2d, also NACKed): the host flushes after a NACK
        assert res["rxf"][0] == [1, 1] and sl.rx == [] and len(sl.stops) == 2, f"nack case {res['rxf'][0]}"
    return dict(name="i2c_write_nack", asm="i2c_master_write.asm", cycles=12000, peer=sl, check=check,
                threads=[dict(txf=[0x3A << 1, 0x5A], msb=True, word_bits=8, side_base=1)])


def i2c_read():
    addr, byte = 0x3A, 0xC3
    sl = I2CSlave(addr, reply=[byte])

    def check(res):
        assert res["rxf"][0] == [0, byte], f"host got {[hex(b) for b in res['rxf'][0]]}"
        assert sl.master_nack, "the master must NACK the single byte"
        assert len(sl.starts) == 1 and len(sl.stops) == 1, "need exactly one START and one STOP"
        i2c_timing(sl)
    return dict(name="i2c_read", asm="i2c_master_read.asm", cycles=12000, peer=sl, check=check,
                threads=[dict(txf=[(addr << 1) | 1], msb=True, word_bits=8, side_base=1)])


def i2c_read_nack():
    sl = I2CSlave(0x11, reply=[0x99])

    def check(res):
        assert res["rxf"][0] == [1] and len(sl.stops) == 1, f"nack case {res['rxf'][0]}"
    return dict(name="i2c_read_nack", asm="i2c_master_read.asm", cycles=12000, peer=sl, check=check,
                threads=[dict(txf=[(0x3A << 1) | 1], msb=True, word_bits=8, side_base=1)])


def ws2812():
    words = [0xFF0080, 0x123456]

    def check(res):
        pl = pulses(res["wave"], 0)
        assert len(pl) == 48, f"{len(pl)} pulses, want 48"
        bits = []
        for i, (rise, high, period) in enumerate(pl):
            bit = high > 15  # 25 MHz: T0H 0.25-0.55 us = 7-13 cycles, T1H 0.65-0.95 us = 17-23
            assert (17 <= high <= 23) if bit else (7 <= high <= 13), f"pulse {i}: high {high} cycles"
            if period is not None and i % 24 != 23:
                assert 24 <= period <= 38, f"pulse {i}: bit period {period} cycles"
            bits.append(bit)
        got = [int("".join("1" if b else "0" for b in bits[i:i + 24]), 2) for i in (0, 24)]
        assert got == words, f"decoded {[hex(w) for w in got]}"
    return dict(name="ws2812", asm="ws2812.asm", cycles=3000, peer=None, check=check,
                threads=[dict(txf=words, msb=True, word_bits=24, side_base=0, side_count=1, set_count=1)])


def ps2():
    sent = [0x1C, 0xF0]

    def frame(b):
        return (b << 1) | (((bin(b).count("1") + 1) & 1) << 9) | (1 << 10)

    def check(res):
        want = [frame(b) for b in sent]
        assert res["rxf"][0] == want, f"got {[hex(w) for w in res['rxf'][0]]}, want {[hex(w) for w in want]}"
    return dict(name="ps2_rx", asm="ps2_rx.asm", threads=[dict()], cycles=40000,
                peer=Ps2Device(sent, start=500), check=check)


def pulse_width():
    widths = [100, 777, 3000]
    gen = PulseGen([(500, 100), (2000, 777), (6000, 3000)])

    def check(res):
        got = [8 * ((-x) & 0xFFFF) for x in res["rxf"][0]]  # 8 cycles per loop pass
        assert len(got) == 3 and all(abs(g - w) <= 24 for g, w in zip(got, widths)), \
            f"measured {got}, pulses were {widths}"
    return dict(name="pulse_width", asm="pulse_width.asm", threads=[dict()], cycles=12000, peer=gen, check=check)


def pulse_train():
    train = [(10, 20), (3, 7)]

    def check(res):
        pl = pulses(res["wave"], 0)
        assert len(pl) == 2, f"{len(pl)} pulses"
        for (rise, high, period), (h, l) in zip(pl, train):
            assert high == 4 * (h + 2), f"high {high}, want {4 * (h + 2)}"
        assert pl[0][2] == 4 * (train[0][0] + 2) + 4 * (train[0][1] + 6), f"period {pl[0][2]}"
    return dict(name="pulse_train", asm="pulse_train.asm", cycles=800, peer=None, check=check,
                threads=[dict(set_count=1, txf=[h | (l << 16) for h, l in train])])


# ---- CRC: the catalogue definition (Rocksoft model) as an independent reference

def reflect(v, bits):
    return int(format(v, f"0{bits}b")[::-1], 2)


def crc_catalog(data, poly, width, ref, init, xorout):
    """Bit by bit, straight from the catalogue definition; poly in normal form."""
    mask = (1 << width) - 1
    crc = init
    for byte in data:
        if ref:
            byte = reflect(byte, 8)
        for i in range(7, -1, -1):
            fb = ((crc >> (width - 1)) & 1) ^ ((byte >> i) & 1)
            crc = ((crc << 1) & mask) ^ (poly if fb else 0)
    if ref:
        crc = reflect(crc, width)
    return crc ^ xorout


# name, polynomial, width, reflected, catalogue check value for b"123456789"
CRC_ALGOS = [("crc32", 0x04C11DB7, 32, True, 0xCBF43926),
             ("crc16_usb", 0x8005, 16, True, 0xB4C8),
             ("crc5_usb", 0x05, 5, True, 0x19),
             ("crc16_genibus", 0x1021, 16, False, 0xD64E)]
for _name, _poly, _w, _ref, _check in CRC_ALGOS:  # the reference itself must match the catalogue
    assert crc_catalog(b"123456789", _poly, _w, _ref, (1 << _w) - 1, (1 << _w) - 1) == _check, _name


def crc_scenario(name, poly, width, ref, data, rtl):
    mask = (1 << width) - 1
    want = crc_catalog(data, poly, width, ref, mask, mask)
    cfg = dict(crc_poly=reflect(poly, width) if ref else poly, crc_width=width, crc_ref=ref,
               txf=[len(data) - 1] + list(data))
    if not ref:  # MSB-first CRC: bits go in MSB first, so the byte must sit at the top of an 8-bit word
        cfg.update(msb=True, word_bits=8)

    def check(res):
        got = res["rxf"][0]
        assert got == [want], f"{name}: got {[hex(g) for g in got]}, want {want:#x}"
    return dict(name=name, asm="crc_bytes.asm", threads=[cfg], cycles=800, peer=None, check=check, rtl=rtl)


def _crc_factory(algo, data, rtl):
    name, poly, width, ref, _ = algo
    label = "catalogue" if len(data) == 9 else "short"
    return lambda: crc_scenario(f"{name}_{label}", poly, width, ref, data, rtl)


def alu_demo():
    a, b, M = 0x1234, 0x00F7, 0xFFFF

    def rev32(v):
        return reflect(v, 32)
    r0, r1 = a, (a + b) & M
    r2 = (r1 - 2 * b) & M
    r3 = r2 ^ b
    r4 = r3 | 0x81
    r5 = (r4 << 4) & M
    x = r5 >> 2
    want = [r0, r1, r2, r3, r4, r5, ~x & 0xFFFFFFFF, rev32(x), 7]

    def check(res):
        assert res["rxf"][0] == want, f"got {[hex(g) for g in res['rxf'][0]]}, want {[hex(w) for w in want]}"
    return dict(name="alu_mov_jmp", asm="alu_demo.asm", cycles=1500, peer=None, check=check,
                threads=[dict(txf=[a | b << 16])])


def irq_sync():
    def check(res):
        wave = res["wave"]
        rise0 = next((c for c, p in wave if p & 1), None)
        rise1 = next((c for c, p in wave if p & 2), None)
        assert rise0 is not None and rise1 is not None, "a thread never raised its pin"
        fall0 = next((c for c, p in wave if c > rise0 and not p & 1), None)
        assert fall0 is not None, "thread 0 never finished"
        # thread 0 raises pin 0, signals 10 ticks later; thread 1 raises pin 1 as soon as it takes the signal
        assert 40 <= rise1 - rise0 <= 64, f"thread 1 rose {rise1 - rise0} cycles after thread 0 (the signal is 10 ticks away)"
        # thread 0 may only go on once thread 1 has taken the signal, then it waits 5 more ticks
        assert fall0 - rise1 >= 12, f"thread 0 fell only {fall0 - rise1} cycles after thread 1 took the signal"
    return dict(name="irq_sync", asm="irq_sync.asm", cycles=400, peer=None, check=check, sched=[0, 1, None, None],
                threads=[dict(set_count=1), dict(set_count=1, set_base=1, pc=5)])


def spi_slave():
    sent, reply = [0x3C, 0xA5, 0x96], [0xC3, 0x5A, 0x81]
    master = SpiMaster(sent)

    def check(res):
        assert res["rxf"][0] == sent, f"slave received {[hex(b) for b in res['rxf'][0]]}"
        assert master.rx == reply, f"master received {[hex(b) for b in master.rx]}"
        assert not master.glitch, f"MISO changed while SCK was high, cycle {master.glitch[0]}"
        assert not master.stray, f"MISO driven while CS_N was high, cycle {master.stray[0]}"
    return dict(name="spi_slave", asm="spi_slave.asm", cycles=5600, peer=master, check=check,
                threads=[dict(txf=reply, msb=True, word_bits=8, set_base=3, out_base=3, set_count=1)])


def _i2c_target(name, steps, check_extra, txf=(), restart=()):
    master = I2CMaster(steps, restart)
    cycles = len(master.sda) + 100

    def check(res):
        check_extra(master, res)
        assert not master.glitch, f"the target changed SDA while SCL was high, cycle {master.glitch[0]}"
        assert not master.last_low, "the target still holds SDA low at the end"
    return dict(name=name, asm="i2c_target.asm", cycles=cycles, peer=master, check=check,
                threads=[dict(txf=list(txf), msb=True, word_bits=8, set_count=1)])


def i2c_target_write():
    def extra(m, res):
        assert res["rxf"][0] == [0x12, 0xAB], f"target received {[hex(b) for b in res['rxf'][0]]}"
        assert m.acks == [0, 0, 0], f"ACK bits {m.acks}"
    return _i2c_target("i2c_target_write", [('w', 0x3A, [0x12, 0xAB])], extra)


def i2c_target_read():
    def extra(m, res):
        assert res["rxf"][0] == [0x05, 0x66], f"target received {[hex(b) for b in res['rxf'][0]]}"
        assert m.rx == [0xC3, 0x5A], f"master read {[hex(b) for b in m.rx]}"
        assert m.acks == [0, 0, 0, 0, 0], f"ACK bits {m.acks}"
    # write, repeated START, read two bytes (NACK on the last), STOP, then another write
    return _i2c_target("i2c_target_read", [('w', 0x3A, [0x05]), ('r', 0x3A, 2), ('w', 0x3A, [0x66])], extra,
                       txf=[0xC3, 0x5A], restart={1})


def i2c_target_nack():
    def extra(m, res):
        assert res["rxf"][0] == [0x77], f"target received {[hex(b) for b in res['rxf'][0]]}"
        assert m.acks == [1, 0, 0], f"ACK bits {m.acks}"
    return _i2c_target("i2c_target_nack", [('a', 0x11), ('w', 0x3A, [0x77])], extra)


def _onewire(name, rom, present, check_extra, cycles):
    dev = OneWireDevice(rom, present)

    def check(res):
        check_extra(dev, res)
        assert not dev.violations, f"1-Wire timing: {dev.violations[0]}"
    return dict(name=name, asm="onewire_master.asm", cycles=cycles, peer=dev, check=check,
                threads=[dict(txf=[0x33, 8], word_bits=8, set_count=1, crc_poly=0x8C, crc_width=8, crc_ref=True)])


_ROM7 = [0x28, 0x4C, 0x10, 0x7B, 0x05, 0x00, 0x00]


def onewire_read_rom():
    rom = _ROM7 + [crc8_maxim(_ROM7)]

    def extra(d, res):
        assert d.resets == 1 and d.cmds == [0x33], f"device saw {d.resets} resets, commands {d.cmds}"
        assert res["rxf"][0] == rom + [0], f"host got {[hex(b) for b in res['rxf'][0]]}"
    return _onewire("onewire_read_rom", rom, True, extra, 150000)


def onewire_bad_crc():
    rom = _ROM7 + [crc8_maxim(_ROM7) ^ 0x10]             # one bit of the CRC byte is wrong

    def extra(d, res):
        assert res["rxf"][0] == rom + [crc8_maxim(rom)], f"host got {[hex(b) for b in res['rxf'][0]]}"
        assert crc8_maxim(rom) != 0
    return _onewire("onewire_bad_crc", rom, True, extra, 150000)


def onewire_absent():
    def extra(d, res):
        assert res["rxf"][0] == [0xFFFFFFFF], f"host got {[hex(b) for b in res['rxf'][0]]}"
        assert d.resets == 0
    return _onewire("onewire_absent", _ROM7 + [0], False, extra, 40000)


FACTORIES = [uart_rx, spi, i2c_write, i2c_write_nack, i2c_read, i2c_read_nack,
             ws2812, ps2, pulse_width, pulse_train, alu_demo, irq_sync, spi_slave,
             i2c_target_write, i2c_target_read, i2c_target_nack,
             onewire_read_rom, onewire_bad_crc, onewire_absent]
FACTORIES += [_crc_factory(algo, b"123456789", rtl=False) for algo in CRC_ALGOS]  # the TX FIFO is 4 deep on the chip
FACTORIES += [_crc_factory(algo, bytes([0x12, 0xAB, 0xFF]), rtl=True) for algo in CRC_ALGOS]


def run_model(sc):
    words = pbsim.load(sc["asm"])
    wave, th = pbsim.run(words, sc["threads"], sc.get("sched", SCHED), sc["cycles"], sc["peer"] or (lambda t, p, d: 0))
    sc["check"](dict(wave=wave, rxf=[h.rxf for h in th]))


def run_all():
    for make in FACTORIES:
        sc = make()
        try:
            run_model(sc)
        except AssertionError as e:
            raise AssertionError(f"scenario {sc['name']}: {e}") from None
        print("OK:", sc["name"])
