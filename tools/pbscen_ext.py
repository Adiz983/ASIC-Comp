"""Extra peers and scenarios (stdlib only): SPI master in all four modes, a JTAG master against a
TAP model, an I2C master at 400 kHz, and a UART at other clocks, baud rates and frame formats.

Same conventions as tools/pbscen.py: a scenario is a dict (program, thread config, peer, check),
a peer is a callable (t, out_pins, dirs) -> input vector, and the same scenario can run on the
model (python3 tools/pbscen_ext.py) and on the RTL (test/test_extra.py). A scenario here may
also carry `defines`, the -D parameters for tools/pbasm.py.
"""
import pbasm
import pbscen
import pbsim
from pbsim import SCHED, at

# ---------------------------------------------------------------- SPI, all four modes


class SpiSlaveModes:
    """SPI slave for CPOL / CPHA. It reads MOSI (pin 0), SCK (pin 1) and CS_N (pin 2) from the chip's
    output pins; its MISO is input pin 0. CPHA = 0: bit 7 is on MISO once CS_N falls, MOSI is sampled on
    the leading edge and MISO moves on the trailing edge. CPHA = 1: MISO moves on the leading edge and
    MOSI is sampled on the trailing edge. It records violations instead of stopping: SCK not at CPOL while
    idle, MOSI changing less than `margin` cycles before or after its sampling edge, a frame that does
    not have exactly 8 clocks."""

    def __init__(self, reply, cpol, cpha, margin=12, cs_margin=16, start=4):
        self.reply, self.cpol, self.cpha, self.margin, self.start = reply, cpol, cpha, margin, start
        self.cs_margin = cs_margin
        self.prev_sck, self.prev_cs, self.prev_mosi = cpol, 1, 0
        self.idx = self.cur = self.miso = self.nframes = 0
        self.rx, self.leading, self.violations = [], [], []
        self.last_change, self.sample_t, self.cs_fall, self.last_edge = -10**9, None, None, None

    def _bit(self, i):
        return (self.reply >> (7 - i)) & 1 if i < 8 else 0

    def _sample(self, t, mosi):
        if t - self.last_change < self.margin:
            self.violations.append(f"MOSI changed {t - self.last_change} cycles before the sampling edge at {t}")
        self.cur, self.idx, self.sample_t = (self.cur << 1) | mosi, self.idx + 1, t
        if self.idx == 8:
            self.rx.append(self.cur)

    def __call__(self, t, pins, dirs):
        pad = (pins & dirs) | (~dirs & 0xFFFF)               # a pin the chip does not drive is pulled up on the board
        mosi, sck, cs = pad & 1, (pad >> 1) & 1, (pad >> 2) & 1
        if t < self.start:                                   # the program is still setting the pins up
            self.prev_sck, self.prev_cs, self.prev_mosi = self.cpol, 1, mosi
            return 0
        if mosi != self.prev_mosi:
            self.last_change = t
            if self.sample_t is not None and t - self.sample_t < self.margin and not cs:
                self.violations.append(f"MOSI changed {t - self.sample_t} cycles after the sampling edge at {t}")
        if cs:
            if sck != self.cpol and dirs & 2:
                self.violations.append(f"SCK is driven to {sck} while idle, CPOL is {self.cpol} (cycle {t})")
            if not self.prev_cs:
                if self.idx != 8:
                    self.violations.append(f"frame had {self.idx} sampled bits")
                if self.last_edge is not None and t - self.last_edge < self.cs_margin:
                    self.violations.append(f"CS_N rose only {t - self.last_edge} cycles after the last clock edge")
                self.nframes += 1
        elif self.prev_cs:                                   # CS_N falls: a frame starts
            if dirs & 7 != 7:
                self.violations.append(f"MOSI, SCK and CS_N are not all driven (dirs {dirs & 7:03b})")
            self.idx = self.cur = 0
            self.cs_fall, self.last_edge = t, None
            self.miso = self._bit(0) if self.cpha == 0 else 0
        else:
            leading = sck != self.cpol and self.prev_sck == self.cpol
            trailing = sck == self.cpol and self.prev_sck != self.cpol
            if sck != self.prev_sck:
                self.last_edge = t
            if leading:
                if self.idx == 0 and t - self.cs_fall < self.cs_margin:
                    self.violations.append(f"first clock edge only {t - self.cs_fall} cycles after CS_N fell")
                self.leading.append(t)
                if self.cpha == 0:
                    self._sample(t, mosi)
                else:
                    self.miso = self._bit(self.idx)
            elif trailing:
                if self.cpha == 0:
                    self.miso = self._bit(self.idx)
                else:
                    self._sample(t, mosi)
        self.prev_sck, self.prev_cs, self.prev_mosi = sck, cs, mosi
        return self.miso


def spi_modes(cpol, cpha, slave_cpol=None, slave_cpha=None, half=5, tx=0xA6, rx=0x59):
    """The master program in mode (cpol, cpha) against a slave in (slave_cpol, slave_cpha), which
    default to the same mode."""
    slave = SpiSlaveModes(rx, cpol if slave_cpol is None else slave_cpol,
                          cpha if slave_cpha is None else slave_cpha)

    def check(res):
        wave = res["wave"]
        assert not slave.violations, slave.violations[0]
        assert slave.rx == [tx], f"slave got {[hex(b) for b in slave.rx]}"
        assert res["rxf"][0] == [rx], f"master got {[hex(b) for b in res['rxf'][0]]}"
        assert slave.nframes == 1 and len(slave.leading) == 8, f"{slave.nframes} frames, {len(slave.leading)} clocks"
        period = 8 * half
        assert all(b - a == period for a, b in zip(slave.leading, slave.leading[1:])), \
            f"SCK period is not {period} cycles: {slave.leading}"
        last = wave[-1][1]
        assert last & 4 and (last >> 1) & 1 == cpol, "CS_N not high or SCK not idle at the end"
    return dict(name=f"spi_cpol{cpol}_cpha{cpha}", asm="spi_master_modes.asm",
                defines=dict(CPOL=cpol, CPHA=cpha, HALF=half), cycles=3000, peer=slave, check=check,
                threads=[dict(txf=[tx], msb=True, word_bits=8, side_base=1)])


# ---------------------------------------------------------------- JTAG

_TAP = {"TLR": ("RTI", "TLR"), "RTI": ("RTI", "SDR"), "SDR": ("CDR", "SIR"), "CDR": ("SHDR", "E1DR"),
        "SHDR": ("SHDR", "E1DR"), "E1DR": ("PDR", "UDR"), "PDR": ("PDR", "E2DR"), "E2DR": ("SHDR", "UDR"),
        "UDR": ("RTI", "SDR"), "SIR": ("CIR", "TLR"), "CIR": ("SHIR", "E1IR"), "SHIR": ("SHIR", "E1IR"),
        "E1IR": ("PIR", "UIR"), "PIR": ("PIR", "E2IR"), "E2IR": ("SHIR", "UIR"), "UIR": ("RTI", "SDR")}


class JtagTap:
    """An IEEE 1149.1 TAP: the 16-state machine, a 4-bit instruction register (IDCODE = 0001 after reset,
    anything else selects the 1-bit BYPASS register) and a 32-bit IDCODE register. TMS and TDI are sampled
    on the rising edge of TCK, TDO changes on the falling edge, and the instruction register updates on the
    falling edge in Update-IR. It records a violation when TMS or TDI change less than `margin` cycles
    before or after a rising edge. Pins on the chip side: TMS = 0, TDI = 1, TCK = 2; TDO is input pin 3."""

    IDCODE_OP, IRLEN = 0b0001, 4

    def __init__(self, idcode, margin=8):
        self.idcode, self.margin = idcode, margin
        self.state, self.ir, self.ir_shift, self.dr_shift, self.drlen = "TLR", self.IDCODE_OP, 0, 0, 1
        self.tdo, self.prev_tck, self.prev_in, self.rise_t, self.change_t = 1, 0, 0, None, -10**9
        self.clocks, self.dr_in, self.ir_in, self.violations, self.states = 0, [], [], [], []
        self.rises = []

    def __call__(self, t, pins, dirs):
        tms, tdi, tck = pins & 1, (pins >> 1) & 1, (pins >> 2) & 1
        if (tms, tdi) != self.prev_in:
            if self.rise_t is not None and t - self.rise_t < self.margin:
                self.violations.append(f"TMS/TDI changed {t - self.rise_t} cycles after TCK rose (cycle {t})")
            self.change_t = t
        self.prev_in = (tms, tdi)
        if tck and not self.prev_tck:                        # rising edge
            if t - self.change_t < self.margin:
                self.violations.append(f"TMS/TDI changed {t - self.change_t} cycles before TCK rose (cycle {t})")
            if dirs & 7 != 7:
                self.violations.append(f"TMS, TDI and TCK are not all driven (dirs {dirs & 7:03b})")
            self.rise_t = t
            self.rises.append(t)
            self.clocks += 1
            s = self.state
            if s == "CDR":
                self.dr_shift, self.drlen = (self.idcode, 32) if self.ir == self.IDCODE_OP else (0, 1)
            elif s == "CIR":
                self.ir_shift = 0b0001
            elif s == "SHDR":
                self.dr_in.append(tdi)
                self.dr_shift = (self.dr_shift >> 1) | (tdi << (self.drlen - 1))
            elif s == "SHIR":
                self.ir_in.append(tdi)
                self.ir_shift = (self.ir_shift >> 1) | (tdi << (self.IRLEN - 1))
            self.state = _TAP[s][tms]
            if self.state == "TLR":
                self.ir = self.IDCODE_OP
            self.states.append(self.state)
        elif not tck and self.prev_tck:                      # falling edge
            if self.state == "UIR":
                self.ir = self.ir_shift
            self.tdo = (self.dr_shift & 1 if self.state == "SHDR" else
                        self.ir_shift & 1 if self.state == "SHIR" else 1)
        self.prev_tck = tck
        return self.tdo << 3


def check_tck(tap, period=20, chunks=4):
    """TCK rises every `period` cycles, except where the thread fetches the next host word (once per chunk)."""
    gaps = [b - a for a, b in zip(tap.rises, tap.rises[1:])]
    assert min(gaps) == period, f"TCK period {min(gaps)} cycles, expected {period}"
    odd = [g for g in gaps if g != period]
    assert len(odd) <= chunks - 1, f"{len(odd)} irregular TCK periods: {odd}"


def jtag_words(seq):
    """Pack [(tms, tdi), ...] into the words jtag_master.asm reads: up to 14 clocks per word."""
    words = []
    for i in range(0, len(seq), 14):
        chunk = seq[i:i + 14]
        w = len(chunk) - 1
        for k, (tms, tdi) in enumerate(chunk):
            w |= tms << (4 + 2 * k) | tdi << (5 + 2 * k)
        words.append(w)
    return words


def jtag_samples(rxf, seq):
    """The TDO bit sampled at each clock, from the words the thread pushed."""
    bits = []
    for i, w in enumerate(rxf):
        n = min(14, len(seq) - 14 * i)
        bits += [(w >> k) & 1 for k in range(n)]
    return bits


JTAG_CFG = dict(out_base=0, side_base=2, side_count=1, in_base=3, set_count=3)


def jtag_idcode(idcode=0x1BA00477):
    seq = [(1, 0)] * 5 + [(0, 0)] + [(1, 0), (0, 0), (0, 0)]       # reset, idle, Select-DR, Capture-DR, Shift-DR
    seq += [(0, 0)] * 31 + [(1, 0)]                                 # 32 data clocks, the last leaves Shift-DR
    seq += [(1, 0), (0, 0)]                                         # Update-DR, back to Run-Test/Idle
    tap = JtagTap(idcode)

    def check(res):
        assert not tap.violations, tap.violations[0]
        assert tap.clocks == len(seq) == 43 and tap.state == "RTI", f"{tap.clocks} clocks, state {tap.state}"
        check_tck(tap, 20, 4)
        bits = jtag_samples(res["rxf"][0], seq)
        assert len(bits) == len(seq), f"{len(bits)} samples"
        got = sum(bits[9 + k] << k for k in range(32))
        assert got == idcode, f"IDCODE {got:#010x}, want {idcode:#010x}"
    return dict(name="jtag_idcode", asm="jtag_master.asm", cycles=2500, peer=tap, check=check,
                threads=[dict(JTAG_CFG, txf=jtag_words(seq))])


def jtag_bypass(data=(1, 0, 1, 1, 0, 1, 1, 1, 0, 0, 1, 0)):
    seq = [(1, 0)] * 5 + [(0, 0)]                                   # reset, Run-Test/Idle           6
    seq += [(1, 0), (1, 0), (0, 0), (0, 0)]                         # Select-DR, Select-IR, Capture-IR, Shift-IR  4
    seq += [(0, 1)] * 3 + [(1, 1)]                                  # shift 1111 (BYPASS)              4
    seq += [(1, 0), (0, 0)]                                         # Update-IR, Run-Test/Idle         2
    seq += [(1, 0), (0, 0), (0, 0)]                                 # Select-DR, Capture-DR, Shift-DR  3
    n = len(data)
    seq += [(1 if k == n - 1 else 0, d) for k, d in enumerate(data)]
    seq += [(1, 0), (0, 0)]                                         # Update-DR, Run-Test/Idle
    tap = JtagTap(0x1BA00477)

    def check(res):
        assert not tap.violations, tap.violations[0]
        assert tap.ir == 0b1111 and tap.state == "RTI", f"ir {tap.ir:04b}, state {tap.state}"
        check_tck(tap, 20, 3)
        assert tap.ir_in == [1, 1, 1, 1] and tap.dr_in == list(data), f"TDI saw {tap.ir_in} / {tap.dr_in}"
        bits = jtag_samples(res["rxf"][0], seq)
        assert bits[10:14] == [1, 0, 0, 0], f"IR capture came back as {bits[10:14]}"      # 0001, LSB first
        want = [0] + list(data[:-1])                                # the 1-bit bypass delays TDI by one clock
        assert bits[19:19 + n] == want, f"bypass returned {bits[19:19 + n]}, want {want}"
    return dict(name="jtag_bypass", asm="jtag_master.asm", cycles=2500, peer=tap, check=check,
                threads=[dict(JTAG_CFG, txf=jtag_words(seq))])


# ---------------------------------------------------------------- I2C at 400 kHz


def i2c_timing_fast(sl, clk=25_000_000):
    """Fast mode: SCL low >= 1.3 us, high >= 0.6 us, period >= 2.5 us, START hold >= 0.6 us,
    STOP setup >= 0.6 us, bus free (STOP to the next START) >= 1.3 us."""
    cyc = lambda us: -(-us * clk // 1_000_000) if isinstance(us, int) else int(us * clk / 1e6 + 0.999999)
    e = sl.edges
    lows = [b[0] - a[0] for a, b in zip(e, e[1:]) if a[1] == 0]
    highs = [b[0] - a[0] for a, b in zip(e, e[1:]) if a[1] == 1]
    rises = [t for t, v in e if v == 1]
    periods = [b - a for a, b in zip(rises, rises[1:]) if b - a < 4 * cyc(2.5)]
    assert min(lows) >= cyc(1.3), f"SCL low {min(lows)} cycles, need {cyc(1.3)}"
    assert min(highs) >= cyc(0.6), f"SCL high {min(highs)} cycles, need {cyc(0.6)}"
    assert periods and min(periods) >= cyc(2.5), f"SCL period {min(periods)} cycles, need {cyc(2.5)}"
    for s in sl.starts:
        fall = next(t for t, v in e if v == 0 and t > s)
        assert fall - s >= cyc(0.6), f"START hold {fall - s} cycles, need {cyc(0.6)}"
    for p in sl.stops:
        rise = max(t for t, v in e if v == 1 and t < p)
        assert p - rise >= cyc(0.6), f"STOP setup {p - rise} cycles, need {cyc(0.6)}"
    for p, s in zip(sl.stops, sl.starts[1:]):
        assert s - p >= cyc(1.3), f"bus free time {s - p} cycles, need {cyc(1.3)}"


def i2c_write_fast():
    addr, data = 0x3A, (0x5A, 0xC3)
    sl = pbscen.I2CSlave(addr)

    def check(res):
        assert sl.rx == list(data), f"slave got {[hex(b) for b in sl.rx]}"
        assert res["rxf"][0] == [0, 0, 0, 0], f"host saw acks {res['rxf'][0]}"
        assert len(sl.starts) == 2 and len(sl.stops) == 2, f"{len(sl.starts)} STARTs, {len(sl.stops)} STOPs"
        i2c_timing_fast(sl)
        period = [b - a for a, b in zip([t for t, v in sl.edges if v], [t for t, v in sl.edges if v][1:])]
        assert min(period) >= 63 and 1e6 / (min(period) / 25) <= 400e3, "faster than 400 kHz"
    return dict(name="i2c_write_400k", asm="i2c_master_write_fast.asm", defines=dict(FAST=1), cycles=6000,
                peer=sl, check=check,
                threads=[dict(txf=[addr << 1, data[0], addr << 1, data[1]], msb=True, word_bits=8, side_base=1)])


def i2c_write_std_param():
    """The same program with FAST = 0 must meet the standard-mode checks of the original scenario,
    including a 600-cycle clock stretch."""
    addr, data, stretch = 0x3A, 0x5A, 600
    sl = pbscen.I2CSlave(addr, stretch=stretch)

    def check(res):
        assert sl.rx == [data] and res["rxf"][0] == [0, 0], f"{sl.rx}, acks {res['rxf'][0]}"
        pbscen.i2c_timing(sl, stretch)
    return dict(name="i2c_write_std_param", asm="i2c_master_write_fast.asm", defines=dict(FAST=0), cycles=12000,
                peer=sl, check=check,
                threads=[dict(txf=[addr << 1, data], msb=True, word_bits=8, side_base=1)])


def i2c_write_fast_nack():
    sl = pbscen.I2CSlave(0x11)

    def check(res):
        assert res["rxf"][0] == [1, 1] and sl.rx == [] and len(sl.stops) == 2, f"nack case {res['rxf'][0]}"
    return dict(name="i2c_write_400k_nack", asm="i2c_master_write_fast.asm", defines=dict(FAST=1), cycles=6000,
                peer=sl, check=check,
                threads=[dict(txf=[0x3A << 1, 0x5A], msb=True, word_bits=8, side_base=1)])


# ---------------------------------------------------------------- UART: any clock, baud rate and format

# (clock Hz, baud, thread divider, data bits, parity 0/1 odd/2 even, stop bits)
UART_CASES = [(25_000_000, 115200, 1, 8, 0, 1), (24_000_000, 115200, 1, 8, 0, 1),
              (24_000_000, 9600, 4, 8, 0, 1), (25_000_000, 9600, 4, 7, 2, 1),
              (25_000_000, 19200, 2, 8, 1, 2), (30_000_000, 57600, 1, 5, 0, 1),
              (25_000_000, 38400, 2, 8, 2, 1), (24_000_000, 230400, 1, 8, 1, 1),
              (25_000_000, 115200, 1, 8, 0, 2)]


def uart_defines(clk, baud, div, nbits, parity, stop):
    return dict(CLK_HZ=clk, BAUD=baud, DIV=div, DATABITS=nbits, PARITY=parity, STOPBITS=stop)


def decode_uart(wave, nominal, nbits, parity, stop, after=0):
    """The first frame on pin 0 whose start edge is at or after cycle `after`, decoded like a receiver at
    `nominal` cycles per bit: returns (data, parity ok, start edge). Data bits fall too, so a caller that
    wants the next frame must pass `after` = the middle of the previous frame's last stop bit."""
    starts = [cur[0] for prev, cur in zip(wave, wave[1:]) if prev[1] & 1 and not cur[1] & 1 and cur[0] >= after]
    assert starts, f"no start edge after cycle {after}"
    s = starts[0]
    n = 1 + nbits + (1 if parity else 0) + stop
    bits = [at(wave, int(s + (k + 0.5) * nominal)) & 1 for k in range(n)]
    assert bits[0] == 0, "no start bit"
    assert all(b == 1 for b in bits[n - stop:]), f"stop bit(s) wrong: {bits}"
    data = sum(bits[1 + i] << i for i in range(nbits))
    ok = True
    if parity:
        ones = bin(data).count("1") + bits[1 + nbits]
        ok = ones % 2 == (1 if parity == 1 else 0)
    return data, ok, s


def run_uart_case(case, byte, byte2=0x01):
    """Two frames back to back. Returns the baud error measured on the wire: the start bit (data bit 0 = 1
    in both bytes) is exactly one bit time wide."""
    clk, baud, div, nbits, parity, stop = case
    words = pbasm.load("uart_tx_param.asm", defines=uart_defines(*case))
    nominal = clk / baud
    nframe = 1 + nbits + (1 if parity else 0) + stop
    cycles = int(nominal * (2 * nframe + 6)) + 400
    wave, _ = pbsim.run(words, [dict(txf=[byte, byte2], set_count=1, div=div)], SCHED, cycles)
    mask = (1 << nbits) - 1
    got, after = [], 0
    for i, b in enumerate((byte, byte2)):
        data, ok, s = decode_uart(wave, nominal, nbits, parity, stop, after)
        assert data == b & mask, f"{case}: frame {i} sent {b & mask:#x}, decoded {data:#x}"
        assert ok, f"{case}: frame {i} parity error"
        got.append(s)
        after = int(s + (nframe - 0.5) * nominal)
    rise = next(c for c, p in wave if c > got[0] and p & 1)
    err = clk / (rise - got[0]) / baud - 1                     # the start bit, measured on the wire
    assert abs(err) < 0.01, f"{case}: baud error {err:+.2%}"
    bit = rise - got[0]                                        # one bit time, as the program really makes it
    assert got[1] - got[0] >= nframe * bit, \
        f"{case}: the next frame starts after {got[1] - got[0]} cycles, a frame needs {nframe * bit} (stop bits too short)"
    return err


# ---------------------------------------------------------------- registry and runner

EXTRA_FACTORIES = [lambda c=c: spi_modes(*c) for c in ((0, 0), (0, 1), (1, 0), (1, 1))]
EXTRA_FACTORIES += [jtag_idcode, jtag_bypass, i2c_write_fast, i2c_write_std_param, i2c_write_fast_nack]


def run_model(sc):
    words = pbasm.load(sc["asm"], defines=sc.get("defines"))
    wave, th = pbsim.run(words, sc["threads"], sc.get("sched", SCHED), sc["cycles"], sc["peer"] or (lambda t, p, d: 0))
    sc["check"](dict(wave=wave, rxf=[h.rxf for h in th]))


def with_output_delay(sc, d):
    """The same scenario with the peer seeing the chip's pins and directions d cycles late (zeros before).
    The RTL shows its pin changes 4 cycles after the model, and its pins are all 0 until the program has run
    its first instructions, so a peer that is only right when the pins are already set at cycle 0 passes on the
    model and fails on the RTL. test_extra.py found exactly that in the first SPI peer."""
    hist, inner = [], sc["peer"]

    def peer(t, pins, dirs):
        hist.append((pins, dirs))
        p, dr = hist[t - d] if t >= d else (0, 0)
        return inner(t, p, dr)
    out = dict(sc)
    out["peer"] = peer
    return out


def detects(sc):
    """True when the scenario's checks reject this run (used for the mismatch tests)."""
    try:
        run_model(sc)
    except AssertionError:
        return True
    return False


def selftest():
    for make in EXTRA_FACTORIES:
        sc = make()
        try:
            run_model(sc)
        except AssertionError as e:
            raise AssertionError(f"scenario {sc['name']}: {e}") from None
        print("OK:", sc["name"])
    # the same scenarios with the RTL's output latency: the peers must not depend on the pins being set at cycle 0
    for d in (4, 6):
        for make in EXTRA_FACTORIES:
            sc = make()
            try:
                run_model(with_output_delay(sc, d))
            except AssertionError as e:
                raise AssertionError(f"scenario {sc['name']} with the peer {d} cycles late: {e}") from None
    print("OK: every extra scenario also passes with the peer seeing the pins 4 and 6 cycles late (RTL latency)")
    # the checks must be able to fail: a master in one SPI mode against a slave in another
    modes = [(0, 0), (0, 1), (1, 0), (1, 1)]
    missed = [(m, s) for m in modes for s in modes if m != s and not detects(spi_modes(*m, *s))]
    assert not missed, f"SPI mode mismatches the checks did not notice: {missed}"
    print("OK: spi mode mismatch (12 wrong pairings, all rejected)")
    for case in UART_CASES:
        errs = [run_uart_case(case, b) for b in (0x35, 0x7B, 0xFF)]
        clk, baud, div, nbits, parity, stop = case
        print(f"OK: uart {clk / 1e6:g} MHz {baud} baud div {div} {nbits}{'NOE'[parity]}{stop}: "
              f"error {errs[0]:+.2%}")


if __name__ == "__main__":
    selftest()
    print("pbscen_ext selftest passed")
