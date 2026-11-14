"""pb_core (RTL) against tools/pbsim.py (the reference model).

The RTL has a fixed pipeline latency the model does not, so we compare what
matters: the same pin values at the same spacing, shifted by one constant.
"""
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbsim  # noqa: E402

# host register addresses (see src/pb_core.v)
CTRL, OD, SLOT, DIV, BASES, COUNTS, SHIFT, PC = 0, 1, 2, 4, 5, 6, 7, 8
IDLE = 8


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
    """table: list of 16 thread numbers or None (idle)."""
    for index, thread in enumerate(table):
        await cfg(dut, SLOT, (index << 4) | (IDLE if thread is None else thread))


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)


async def record_pins(dut, cycles):
    changes, last = [], 0
    for c in range(cycles):
        await ClockCycles(dut.clk, 1)
        p = int(dut.pins_out.value)
        if p != last:
            changes.append((c, p))
            last = p
    return changes


def compare(got, wave):
    exp = wave[1:]  # drop the model's initial (0, 0) entry
    assert len(got) == len(exp), f"RTL has {len(got)} pin changes, model has {len(exp)}"
    k = got[0][0] - exp[0][0]
    for (gt, gp), (et, ep) in zip(got, exp):
        assert gp == ep and gt - et == k, \
            f"RTL cycle {gt} pins {gp:#06x}; model cycle {et} pins {ep:#06x}; expected offset {k}"
    return k


@cocotb.test()
async def uart_tx_matches_model(dut):
    """One thread, one slot in four (the v0.1 test)."""
    words = pbsim.load("uart_tx.asm")
    cycles = 3000
    wave, _ = pbsim.run(words, [dict(txf=[0xA5])], pbsim.SCHED, cycles)

    await start(dut)
    await load_program(dut, words)
    await set_slots(dut, [0, None, None, None] * 4)
    await push_tx(dut, 0xA5)
    await cfg(dut, CTRL, 1)  # run
    got = await record_pins(dut, cycles + 20)
    k = compare(got, wave)
    dut._log.info(f"{len(got)} pin changes match the model, RTL lags it by {k} cycles")


@cocotb.test()
async def three_uarts_match_model(dut):
    """The same program on three threads: pins 0, 1, 2; thread 2 at half the baud rate."""
    words = pbsim.load("uart_tx.asm")
    cycles = 6000
    sched = [0, 1, 2, None] * 4
    cfgs = [dict(set_count=1, txf=[0xA5]),
            dict(set_count=1, txf=[0x3C], set_base=1, out_base=1),
            dict(set_count=1, txf=[0x5A], set_base=2, out_base=2, div=2)]
    wave, _ = pbsim.run(words, cfgs, sched, cycles)

    await start(dut)
    await load_program(dut, words)
    for thread, c in enumerate(cfgs):
        await cfg(dut, COUNTS, c["set_count"] | (3 << 3), thread)  # side_count stays 3
        await cfg(dut, BASES, c.get("set_base", 0) | (c.get("out_base", 0) << 4), thread)
        await cfg(dut, DIV, c.get("div", 1), thread)
        await push_tx(dut, c["txf"][0], thread)
    await set_slots(dut, sched)
    await cfg(dut, CTRL, 1)
    got = await record_pins(dut, cycles + 20)
    k = compare(got, wave)
    dut._log.info(f"3 concurrent UARTs: {len(got)} pin changes match the model, offset {k} cycles")
