"""Host driver for the chip's SPI port (frame format and register map: design/isa.md).

It runs on a PC (it only builds frames) and on the demo board's RP2350 under MicroPython.

A frame is 56 SPI clocks with CS_N low (mode 0, MSB first): 16 command bits, 8 dummy clocks and
32 data bits, which is exactly 7 bytes: the command (2 bytes), 0x00, the data (4 bytes). A read
returns its data in the last 4 bytes. SCK must not be faster than the chip clock / 16.

On the board (use the GPIOs that are wired to ui[0] SCK, ui[1] MOSI, ui[2] CS_N and uo[7] MISO):

    from machine import Pin, SoftSPI
    import pbhost
    spi = SoftSPI(baudrate=500000, polarity=0, phase=0, sck=Pin(SCK), mosi=Pin(MOSI), miso=Pin(MISO))
    host = pbhost.PbHost(pbhost.SpiXfer(spi, Pin(CS, Pin.OUT)))
    host.check_id()
    host.load_program(pbhost.words_from_hex(open("uart_tx.hex").read()))   # python3 tools/pbsim.py
    host.set_slots([0, None, None, None] * 4)                               #   uart_tx.asm > uart_tx.hex
    host.configure_thread(0, txf=[0x55])
    host.run()

The chip loses its state whenever it is deselected: load the program again. A soft reset clears the
FIFOs, the pins and every thread's state, including its start address (write it again); it keeps
the other configuration and the slot table.
"""

WRITE = 0x8000
# spaces (command bits 14:12)
CFG, PROG, TX, RX, STATUS, IDENT = 0, 1, 2, 3, 4, 5
# configuration registers (command bits 7:4)
CTRL, OD, SLOT, DIV, BASES, COUNTS, SHIFT, PC, CRC_POLY, CRC_CFG, IRQ = 0, 1, 2, 4, 5, 6, 7, 8, 9, 10, 11
RUN, SOFT_RESET = 1, 2
IDLE = 8                      # slot table value for "nobody issues in this slot"
CHIP_ID = 0x50424D31          # "PBM1"


def frame(cmd, data=0):
    """The 7 bytes to shift out for one frame."""
    return bytes([cmd >> 8, cmd & 0xFF, 0]) + (data & 0xFFFFFFFF).to_bytes(4, "big")


def unframe(rx):
    """The 32-bit read value from the 7 bytes shifted in."""
    return int.from_bytes(bytes(rx[3:7]), "big")


def words_from_hex(text):
    """Instruction words from the output of `python3 tools/pbsim.py prog.asm [origin]`."""
    return [int(w, 16) for w in text.split()]


# --- frame lists: [(command, data)], for any transport (also used by the cocotb tests) ---

def cfg_frame(reg, value, thread=0):
    return (WRITE | reg << 4 | thread, value)


def program_frames(words, origin=0):
    return [(WRITE | PROG << 12 | (origin + i), w) for i, w in enumerate(words)]


def tx_frames(thread, words):
    return [(WRITE | TX << 12 | thread, w) for w in words]


def slot_frames(table, clear=True):
    """table: 16 entries, a thread number or None. With clear, None entries are written as idle
    (the table keeps its old contents otherwise)."""
    out = []
    for index, thread in enumerate(table):
        if thread is not None:
            out.append(cfg_frame(SLOT, index << 4 | thread))
        elif clear:
            out.append(cfg_frame(SLOT, index << 4 | IDLE))
    return out


def thread_frames(thread, c):
    """Configuration of one thread; c has the keys of the thread dicts of tools/pbsim.py: set_count,
    side_count, set_base, out_base, side_base, in_base, div, msb, word_bits, pc, crc_poly, crc_width,
    crc_ref, txf (words for the TX FIFO)."""
    out = [
        cfg_frame(COUNTS, c.get("set_count", 5) | c.get("side_count", 3) << 3, thread),
        cfg_frame(BASES, c.get("set_base", 0) | c.get("out_base", 0) << 4
                  | c.get("side_base", 0) << 8 | c.get("in_base", 0) << 12, thread),
        cfg_frame(DIV, c.get("div", 1), thread),
        cfg_frame(SHIFT, int(c.get("msb", False)) | c.get("word_bits", 32) << 8, thread),
        cfg_frame(PC, c.get("pc", 0), thread),
        cfg_frame(CRC_POLY, c.get("crc_poly", 0), thread),
        cfg_frame(CRC_CFG, c.get("crc_width", 16) | int(c.get("crc_ref", False)) << 8, thread),
    ]
    return out + tx_frames(thread, c.get("txf", []))


def read_frame(space, thread=0):
    return (space << 12 | thread, 0)


class PbHost:
    """xfer(command, data) performs one frame and returns the 32 bits it read."""

    def __init__(self, xfer):
        self.xfer = xfer

    def send(self, frames):
        for cmd, data in frames:
            self.xfer(cmd, data)

    def chip_id(self):
        return self.xfer(IDENT << 12, 0)

    def check_id(self):
        got = self.chip_id()
        if got != CHIP_ID:
            raise ValueError("chip id %08x, expected %08x" % (got, CHIP_ID))

    def load_program(self, words, origin=0):
        self.send(program_frames(words, origin))        # only while the chip is stopped

    def set_slots(self, table, clear=True):
        self.send(slot_frames(table, clear))

    def configure_thread(self, thread, **c):
        self.send(thread_frames(thread, c))

    def push_tx(self, thread, words):
        self.send(tx_frames(thread, words))

    def set_od(self, mask):
        self.send([cfg_frame(OD, mask)])

    def set_irq(self, flags):
        self.send([cfg_frame(IRQ, flags)])

    def run(self):
        self.send([cfg_frame(CTRL, RUN)])

    def stop(self):
        self.send([cfg_frame(CTRL, 0)])

    def soft_reset(self):
        self.send([cfg_frame(CTRL, SOFT_RESET)])

    def status(self, thread):
        v = self.xfer(STATUS << 12 | thread, 0)
        return {"tx_full": bool(v & 1), "rx_empty": bool(v & 2)}

    def pop_rx(self, thread):
        return self.xfer(RX << 12 | thread, 0)

    def drain_rx(self, thread):
        words = []
        while not self.status(thread)["rx_empty"]:
            words.append(self.pop_rx(thread))
        return words


class SpiXfer:
    """xfer for MicroPython: spi is a machine.SPI or machine.SoftSPI (mode 0, MSB first), cs a Pin."""

    def __init__(self, spi, cs):
        self.spi, self.cs = spi, cs
        cs.value(1)

    def __call__(self, cmd, data=0):
        rx = bytearray(7)
        self.cs.value(0)
        self.spi.write_readinto(frame(cmd, data), rx)
        self.cs.value(1)
        return unframe(rx)


def selftest():
    # frame() is the bit stream test/test.py shifts out: 16 command bits, 8 dummy clocks, 32 data bits
    for cmd, data in ((IDENT << 12, 0), (WRITE | PROG << 12 | 7, 0xDEADBEEF), (WRITE | TX << 12 | 3, 0xA5),
                      (RX << 12 | 1, 0)):
        bits = [(cmd >> (15 - i)) & 1 for i in range(16)] + [0] * 8 + [(data >> (31 - i)) & 1 for i in range(32)]
        ref = bytes(sum(b << (7 - j) for j, b in enumerate(bits[k:k + 8])) for k in range(0, 56, 8))
        assert frame(cmd, data) == ref, (hex(cmd), hex(data))
    assert unframe(bytes([0, 0, 0, 0x50, 0x42, 0x4D, 0x31])) == CHIP_ID
    assert words_from_hex("0000002a\nf0000000\n") == [0x2A, 0xF0000000]
    # register images worked out by hand from the register map in design/isa.md
    assert thread_frames(1, {"set_count": 1, "out_base": 3, "word_bits": 8, "msb": True, "pc": 9, "txf": [0x33]}) == [
        (0x8061, 25),         # COUNTS: set_count 1 | side_count 3 << 3
        (0x8051, 0x30),       # BASES: out_base 3 << 4
        (0x8041, 1),          # DIV
        (0x8071, 0x0801),     # SHIFT: msb | word_bits 8 << 8
        (0x8081, 9),          # PC
        (0x8091, 0),          # CRC_POLY
        (0x80A1, 16),         # CRC_CFG: width 16
        (0xA001, 0x33)]       # TX FIFO of thread 1
    assert slot_frames([0, None]) == [(0x8020, 0x00), (0x8020, 0x18)]
    assert slot_frames([0, None], clear=False) == [(0x8020, 0x00)]
    assert program_frames([5, 6], origin=10) == [(0x900A, 5), (0x900B, 6)]
    assert read_frame(RX, 1) == (0x3001, 0) and read_frame(STATUS, 1) == (0x4001, 0) and read_frame(IDENT) == (0x5000, 0)
    # the driver class, against a recording transport
    sent = []

    def xfer(cmd, data=0):
        sent.append((cmd, data))
        return CHIP_ID if cmd == IDENT << 12 else 0b10
    host = PbHost(xfer)
    host.check_id()
    host.run()
    host.soft_reset()
    assert sent[-2:] == [(0x8000, 1), (0x8000, 2)], sent
    assert host.status(1) == {"tx_full": False, "rx_empty": True} and host.drain_rx(1) == []
    print("selftest passed")


if __name__ == "__main__":
    selftest()
