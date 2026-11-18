"""Shared cocotb helpers for the core-level tests (tb_core)."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

# host register addresses (see src/pb_core.v)
CTRL, OD, SLOT, DIV, BASES, COUNTS, SHIFT, PC, CRC_POLY, CRC_CFG, IRQ = 0, 1, 2, 4, 5, 6, 7, 8, 9, 10, 11
IDLE = 8


def start_clock(dut):
    cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())


async def reset(dut):
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)


async def cfg(dut, addr, data, thread=0):
    dut.thread_sel.value = thread
    dut.cfg_addr.value = addr
    dut.cfg_data.value = data
    dut.cfg_we.value = 1
    await ClockCycles(dut.clk, 1)
    dut.cfg_we.value = 0


async def load_program(dut, words):
    for addr, word in enumerate(words):
        dut.prog_addr.value = addr
        dut.prog_data.value = word
        dut.prog_we.value = 1
        await ClockCycles(dut.clk, 1)
    dut.prog_we.value = 0
    await ClockCycles(dut.clk, 3)  # let the last write land


async def push_tx(dut, word, thread=0):
    dut.thread_sel.value = thread
    dut.txf_din.value = word
    dut.txf_push.value = 1
    await ClockCycles(dut.clk, 1)
    dut.txf_push.value = 0


async def set_slots(dut, table):
    """table: 16 entries, a thread number or None for idle (idle is the reset value)."""
    for index, thread in enumerate(table):
        if thread is not None:
            await cfg(dut, SLOT, (index << 4) | thread)


async def configure_thread(dut, thread, c):
    """c uses the same keys as the thread dicts of pbsim.run()."""
    await cfg(dut, COUNTS, c.get("set_count", 5) | (c.get("side_count", 3) << 3), thread)
    await cfg(dut, BASES, c.get("set_base", 0) | (c.get("out_base", 0) << 4)
              | (c.get("side_base", 0) << 8) | (c.get("in_base", 0) << 12), thread)
    await cfg(dut, DIV, c.get("div", 1), thread)
    await cfg(dut, SHIFT, int(c.get("msb", False)) | (c.get("word_bits", 32) << 8), thread)
    await cfg(dut, PC, c.get("pc", 0), thread)
    await cfg(dut, CRC_POLY, c.get("crc_poly", 0), thread)
    await cfg(dut, CRC_CFG, c.get("crc_width", 16) | (int(c.get("crc_ref", False)) << 8), thread)
    for word in c.get("txf", []):
        await push_tx(dut, word, thread)


async def record(dut, cycles):
    """Returns ([(cycle, pins)], [(cycle, dirs)]) for every change."""
    pins_ch, dirs_ch, lp, ld = [], [], 0, 0
    for c in range(cycles):
        await ClockCycles(dut.clk, 1)
        p, d = int(dut.pins_out.value), int(dut.dirs_out.value)
        if p != lp:
            pins_ch.append((c, p))
            lp = p
        if d != ld:
            dirs_ch.append((c, d))
            ld = d
    return pins_ch, dirs_ch


def compare(got, wave, cycles, what="pins"):
    """The RTL has a fixed pipeline latency the model does not: require the same
    values at the same spacing, shifted by one constant k. The RTL was watched for
    `cycles` cycles; the model ran longer, so only model events that land inside
    that window (event cycle + k < cycles) are compared. Returns k."""
    exp = wave[1:]  # drop the model's initial (0, 0) entry
    if not got:
        late = [e for e in exp if e[0] < cycles - 10]
        assert not late, f"{what}: RTL never changed but the model did at cycle {late[0][0]}"
        return None
    assert exp, f"{what}: RTL changed at cycle {got[0][0]} but the model never did"
    k = got[0][0] - exp[0][0]
    exp = [e for e in exp if e[0] + k < cycles]
    assert len(got) == len(exp), f"{what}: RTL has {len(got)} changes, model has {len(exp)} in the same window"
    for (gt, gv), (et, ev) in zip(got, exp):
        assert gv == ev and gt - et == k, \
            f"{what}: RTL cycle {gt} value {gv:#06x}; model cycle {et} value {ev:#06x}; expected offset {k}"
    return k


async def run_peer(dut, peer, cycles, threads=1):
    """Run with a per-cycle peer model driving pins_in (peer(t, pins_out, dirs_out) -> vector, or
    None for constant 0). The RX FIFOs of `threads` threads are drained through the host port as
    it goes, so programs may push more than the 4-word FIFO holds. Returns (the pin waveform
    [(cycle, pins)] starting with (0, 0), one list of received words per thread)."""
    wave, last = [(0, 0)], 0
    rxf = [[] for _ in range(threads)]
    ts, popping = 0, False
    dut.thread_sel.value = 0
    for c in range(cycles + 40):  # the last 40 cycles only drain
        dut.pins_in.value = peer(c, int(dut.pins_out.value), int(dut.dirs_out.value)) if peer else 0
        await ClockCycles(dut.clk, 1)
        p = int(dut.pins_out.value)
        if c < cycles and p != last:
            wave.append((c, p))
            last = p
        if popping:                      # the pop strobe lasted one clock: move to the next thread
            dut.rxf_pop.value = 0
            popping = False
            ts = (ts + 1) % threads
            dut.thread_sel.value = ts
        elif not int(dut.rxf_empty.value):
            rxf[ts].append(int(dut.rxf_dout.value))
            dut.rxf_pop.value = 1
            popping = True
        else:
            ts = (ts + 1) % threads
            dut.thread_sel.value = ts
    return wave, rxf


async def pop_rx(dut, thread):
    """Read and pop everything in a thread's RX FIFO through the host port."""
    words = []
    dut.thread_sel.value = thread
    await ClockCycles(dut.clk, 2)
    while not int(dut.rxf_empty.value):
        words.append(int(dut.rxf_dout.value))
        dut.rxf_pop.value = 1
        await ClockCycles(dut.clk, 1)
        dut.rxf_pop.value = 0
        await ClockCycles(dut.clk, 1)
    return words
