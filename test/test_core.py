"""pb_core (RTL) against tools/pbsim.py (the reference model)."""
import os
import sys

import cocotb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbsim  # noqa: E402
from pbtb import (CTRL, compare, configure_thread, cfg, load_program, push_tx,  # noqa: E402
                  record, reset, set_slots, start_clock)


@cocotb.test()
async def uart_tx_matches_model(dut):
    """One thread, one slot in four."""
    words = pbsim.load("uart_tx.asm")
    cycles = 3000
    wave, _ = pbsim.run(words, [dict(txf=[0xA5])], pbsim.SCHED, cycles + 20)

    start_clock(dut)
    await reset(dut)
    await load_program(dut, words)
    await set_slots(dut, [0, None, None, None] * 4)
    await push_tx(dut, 0xA5)
    await cfg(dut, CTRL, 1)
    pins, _ = await record(dut, cycles)
    k = compare(pins, wave, cycles)
    dut._log.info(f"{len(pins)} pin changes match the model, RTL lags it by {k} cycles")


@cocotb.test()
async def three_uarts_match_model(dut):
    """The same program on three threads: pins 0, 1, 2; thread 2 at half the baud rate."""
    words = pbsim.load("uart_tx.asm")
    cycles = 6000
    sched = [0, 1, 2, None] * 4
    cfgs = [dict(set_count=1, txf=[0xA5]),
            dict(set_count=1, txf=[0x3C], set_base=1, out_base=1),
            dict(set_count=1, txf=[0x5A], set_base=2, out_base=2, div=2)]
    wave, _ = pbsim.run(words, cfgs, sched, cycles + 20)

    start_clock(dut)
    await reset(dut)
    await load_program(dut, words)
    for thread, c in enumerate(cfgs):
        await configure_thread(dut, thread, c)
    await set_slots(dut, sched)
    await cfg(dut, CTRL, 1)
    pins, _ = await record(dut, cycles)
    k = compare(pins, wave, cycles)
    dut._log.info(f"3 concurrent UARTs: {len(pins)} pin changes match the model, offset {k} cycles")
