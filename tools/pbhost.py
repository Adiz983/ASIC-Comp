"""Host-side driver for the barrel protocol emulator (see design/host_interface.md).

PBHost talks to the chip through one function, xfer(tx: bytes) -> bytes, that
clocks 6 bytes through SPI mode 0 (MSB first) with CS_N low for the whole
transfer and returns the 6 bytes read back. On the Tiny Tapeout demo board's
RP2350 (MicroPython) that is:

    spi = machine.SPI(0, baudrate=1_000_000, polarity=0, phase=0, ...)
    def xfer(tx):
        rx = bytearray(6)
        cs.value(0); spi.write_readinto(tx, rx); cs.value(1)
        return bytes(rx)
    chip = PBHost(xfer)

Keep SCK below clk/10 (2.5 MHz at 25 MHz). The module only needs the standard
library, so the same file runs on a PC (spidev, FTDI, ...) and in the tests.
"""

# Global registers
CTRL, SLOT_LEN, SLOT_LO, SLOT_HI, OD, PROG_ADDR, PROG_DATA, STATUS = range(8)
PIN_OUT, PIN_DIR, PIN_IN, CHIP_ID, PROG_LEN = 0x08, 0x09, 0x0A, 0x0B, 0x0C
ID_VALUE = 0x50420001
# Per-thread registers: THREAD_BASE + 8 * thread + register
THREAD_BASE = 0x10
T_CTRL, T_PC, T_DIV, T_PINCFG, T_MODE, T_TXF, T_RXF, T_XY = range(8)
# T_CTRL write bits
RUN, RESET, FLUSH_TX, FLUSH_RX = 1, 2, 4, 8

FIFO_DEPTH = 4
SLOTS = 16
THREADS = 8


def frame(addr, data=0, write=False):
    """The 6 bytes of one transaction: command, turnaround, 32 data bits."""
    return bytes([(0x80 if write else 0) | (addr & 0x7F), 0]) + (data & 0xFFFFFFFF).to_bytes(4, "big")


def parse(rx):
    """The register value out of the 6 bytes a read transaction returned."""
    return int.from_bytes(rx[2:6], "big")


def treg(thread, reg):
    return THREAD_BASE + 8 * thread + reg


def pincfg(set_base=0, out_base=0, side_base=0, in_base=0):
    return set_base | out_base << 4 | side_base << 8 | in_base << 12


class PBHost:
    def __init__(self, xfer):
        self.xfer = xfer

    def read(self, addr):
        return parse(self.xfer(frame(addr)))

    def write(self, addr, data):
        self.xfer(frame(addr, data, write=True))

    def check_id(self):
        got = self.read(CHIP_ID)
        if got != ID_VALUE:
            raise RuntimeError(f"unexpected chip id {got:#010x}")

    # --- program memory (only while the slot machine is stopped) ------------
    def load_program(self, words, start=0, verify=False, set_len=True):
        """Write `words` at `start`. PROG_LEN is set to the end of the program: the SRAM
        powers up with arbitrary contents, so fetches at or beyond PROG_LEN read as halt."""
        self.write(PROG_ADDR, start)
        for w in words:
            self.write(PROG_DATA, w)
        if verify:
            self.write(PROG_ADDR, start)
            for i, w in enumerate(words):
                got = self.read(PROG_DATA)
                if got != w:
                    raise RuntimeError(f"program word {start + i}: wrote {w:#010x}, read {got:#010x}")
        if set_len:
            self.write(PROG_LEN, start + len(words))

    # --- threads ----------------------------------------------------------------
    def config_thread(self, t, pc=0, div=1, set_base=0, out_base=0, side_base=0, in_base=0,
                      msb=False, word_bits=32):
        self.write(treg(t, T_CTRL), RESET | FLUSH_TX | FLUSH_RX)  # stopped, state cleared
        self.write(treg(t, T_PC), pc)
        self.write(treg(t, T_DIV), div)
        self.write(treg(t, T_PINCFG), pincfg(set_base, out_base, side_base, in_base))
        self.write(treg(t, T_MODE), int(msb) | word_bits << 1)

    def tx_push(self, t, word):
        self.write(treg(t, T_TXF), word)

    def tx_count(self, t):
        return (self.read(treg(t, T_CTRL)) >> 1) & 7

    def rx_count(self, t):
        return (self.read(treg(t, T_CTRL)) >> 4) & 7

    def rx_pop(self, t):
        return self.read(treg(t, T_RXF))

    def rx_drain(self, t):
        return [self.rx_pop(t) for _ in range(self.rx_count(t))]

    def start_thread(self, t):
        self.write(treg(t, T_CTRL), RUN)

    def stop_thread(self, t):
        self.write(treg(t, T_CTRL), 0)

    def flush_tx(self, t):
        """After a NACK: drop the words still queued (the thread keeps running)."""
        self.write(treg(t, T_CTRL), RUN | FLUSH_TX)

    def thread_state(self, t):
        xy = self.read(treg(t, T_XY))
        return dict(pc=self.read(treg(t, T_PC)), x=xy & 0xFFFF, y=xy >> 16,
                    running=bool(self.read(treg(t, T_CTRL)) & 1))

    # --- global ---------------------------------------------------------------
    def set_slots(self, sched):
        """sched: list (<= 16) of thread numbers or None, one entry per cycle."""
        assert 1 <= len(sched) <= SLOTS
        tbl = 0
        for i, s in enumerate(sched):
            if s is not None:
                tbl |= (8 | s) << (4 * i)
        self.write(SLOT_LEN, len(sched) - 1)
        self.write(SLOT_LO, tbl & 0xFFFFFFFF)
        self.write(SLOT_HI, tbl >> 32)

    def set_open_drain(self, mask):
        self.write(OD, mask)

    def run(self, on=True):
        self.write(CTRL, int(on))
