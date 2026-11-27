"""FIFO behaviour of the RTL, directly on the core: a full RX FIFO stalls `push` and nothing is lost,
words come out in order whatever the drain timing, two threads' FIFOs are independent, and the TX
FIFO feeds `pull` in order. There is no model comparison here: the model's FIFOs are unbounded."""
import os
import random
import sys

import cocotb
from cocotb.triggers import ClockCycles

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbsim  # noqa: E402
from pbtb import (CTRL, cfg, configure_thread, load_program, push_tx, record,  # noqa: E402
                  reset, set_slots, start_clock)

# Pushes 0, 1, 2, ... into the RX FIFO. After the n-th push has completed the pins show n.
COUNTER = """
    set x, 0
again:
    mov isr, x
    push
    add x, 1
    mov osr, x
    out pins, 5
    jmp again
"""
DEPTH = 4


async def pop_one(dut, thread):
    dut.thread_sel.value = thread
    await ClockCycles(dut.clk, 2)
    assert not int(dut.rxf_empty.value), f"thread {thread}: the RX FIFO is empty, there is nothing to pop"
    word = int(dut.rxf_dout.value)
    dut.rxf_pop.value = 1
    await ClockCycles(dut.clk, 1)
    dut.rxf_pop.value = 0
    return word


def shown(dut, base=0):
    return (int(dut.pins_out.value) >> base) & 0x1F


async def start_counters(dut, threads):
    await reset(dut)
    await load_program(dut, pbsim.assemble(COUNTER))
    for thread, cfg_ in enumerate(threads):
        await configure_thread(dut, thread, cfg_)
    await set_slots(dut, ([0, 1, None, None] if len(threads) == 2 else [0, None, None, None]) * 4)
    await cfg(dut, CTRL, 1)


@cocotb.test()
async def rx_backpressure(dut):
    """The thread fills the FIFO, then stalls in the next push until the host pops a word."""
    start_clock(dut)
    await start_counters(dut, [{}])
    await ClockCycles(dut.clk, 500)
    assert shown(dut) == DEPTH, f"{DEPTH} pushes fit, so the pins should show {DEPTH}, not {shown(dut)}"
    await ClockCycles(dut.clk, 500)
    assert shown(dut) == DEPTH, "the thread moved on although the RX FIFO is full"
    words = []
    for n in range(1, 31):
        words.append(await pop_one(dut, 0))
        await ClockCycles(dut.clk, 150)
        assert shown(dut) == (DEPTH + n) & 0x1F, (
            f"after {n} pops one more push should have completed: pins {shown(dut)}, "
            f"expected {(DEPTH + n) & 0x1F}")
    assert words == list(range(30)), f"words out of order or lost: {words}"


@cocotb.test()
async def rx_random_drain(dut):
    """The host drains at random times, sometimes never for a while: no word is lost or repeated."""
    start_clock(dut)
    await start_counters(dut, [{}])
    rng = random.Random(5)
    words, polls = [], 0
    while len(words) < 80 and polls < 4000:
        polls += 1
        await ClockCycles(dut.clk, rng.choice([1, 1, 2, 10, 40, 200, 400]))
        dut.thread_sel.value = 0
        await ClockCycles(dut.clk, 2)
        if not int(dut.rxf_empty.value):
            words.append(await pop_one(dut, 0))
    assert len(words) == 80, f"only {len(words)} words arrived in {polls} polls"
    assert words == list(range(80)), f"words out of order, lost or repeated: {words}"


@cocotb.test()
async def two_threads_independent(dut):
    """Two threads, two FIFOs: draining one does not release the other."""
    start_clock(dut)
    await start_counters(dut, [{}, {"out_base": 8}])
    await ClockCycles(dut.clk, 800)
    assert shown(dut, 0) == DEPTH and shown(dut, 8) == DEPTH, (
        f"both threads should be stuck at {DEPTH}: {shown(dut, 0)} and {shown(dut, 8)}")
    first = []
    for n in range(1, 11):
        first.append(await pop_one(dut, 0))
        await ClockCycles(dut.clk, 200)
    assert first == list(range(10)), f"thread 0 words: {first}"
    assert shown(dut, 0) == DEPTH + 10 and shown(dut, 8) == DEPTH, (
        f"thread 0 should have moved on to {DEPTH + 10} and thread 1 stayed at {DEPTH}: "
        f"{shown(dut, 0)} and {shown(dut, 8)}")
    second = []
    for n in range(1, 11):
        second.append(await pop_one(dut, 1))
        await ClockCycles(dut.clk, 200)
    assert second == list(range(10)), f"thread 1 words: {second}"
    assert shown(dut, 8) == DEPTH + 10 and shown(dut, 0) == DEPTH + 10, (
        f"{shown(dut, 0)} and {shown(dut, 8)}")


@cocotb.test()
async def tx_order_and_full(dut):
    """The TX FIFO holds 4 words, reports full, and `pull` takes them in the order they were queued."""
    start_clock(dut)
    await reset(dut)
    await load_program(dut, pbsim.assemble("again:\n    pull\n    out pins, 8 [20]\n    jmp again\n"))
    await configure_thread(dut, 0, {})
    for word in (1, 2, 3, 4):
        await push_tx(dut, word, 0)
    dut.thread_sel.value = 0
    await ClockCycles(dut.clk, 2)
    assert int(dut.txf_full.value) == 1, "four queued words should fill the TX FIFO"
    await set_slots(dut, [0, None, None, None] * 4)
    await cfg(dut, CTRL, 1)
    pins, _ = await record(dut, 700)
    assert [value for _, value in pins] == [1, 2, 3, 4], f"pull order: {pins}"
    dut.thread_sel.value = 0
    await ClockCycles(dut.clk, 2)
    assert int(dut.txf_full.value) == 0, "the TX FIFO should have room again"
