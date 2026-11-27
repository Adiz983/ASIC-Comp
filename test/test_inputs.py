"""Constrained-random programs with CHANGING input pins, RTL against the model, cycle by cycle.

The input pins change at random times. The RTL looks at them a fixed number of cycles after the
model does, so the model is given the same inputs shifted by that many cycles. The shift is not
assumed: it is searched for (0 to 8 cycles) in every case, and one shift has to fit all cases.
Compare test_random.py, which uses constant inputs. Seeds are fixed, so a failure names a seed
(tools/pbrand.py case(seed), tools/pbinputs.py timeline(seed, n))."""
import os
import sys

import cocotb
from cocotb.triggers import ClockCycles

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbinputs  # noqa: E402
import pbrand  # noqa: E402
from pbtb import (CTRL, compare, configure_thread, cfg, load_program, reset,  # noqa: E402
                  set_slots, start_clock)

CASES = int(os.environ.get("PB_INPUT_CASES", "40"))
CYCLES = 1200


async def record_inputs(dut, cycles, vec):
    """Drive pins_in from vec[cycle] and return ([(cycle, pins)], [(cycle, dirs)]) for every change."""
    pins_ch, dirs_ch, lp, ld = [], [], 0, 0
    for c in range(cycles):
        dut.pins_in.value = vec[c]
        await ClockCycles(dut.clk, 1)
        p, d = int(dut.pins_out.value), int(dut.dirs_out.value)
        if p != lp:
            pins_ch.append((c, p))
            lp = p
        if d != ld:
            dirs_ch.append((c, d))
            ld = d
    return pins_ch, dirs_ch


@cocotb.test()
async def random_programs_with_changing_inputs(dut):
    start_clock(dut)
    common, informative = set(range(9)), 0
    for seed in range(CASES):
        case = pbrand.case(seed)
        vec = pbinputs.timeline(seed, CYCLES + 100)
        await reset(dut)
        dut.pins_in.value = vec[0]
        await load_program(dut, case["words"])
        for thread, t in enumerate(case["threads"]):
            await configure_thread(dut, thread, t)
        await set_slots(dut, case["sched"])
        await cfg(dut, CTRL, 1)
        pins, dirs = await record_inputs(dut, CYCLES, vec)
        good, last = pbinputs.accepted_shifts(compare, case, vec, pins, dirs, CYCLES)
        assert good, (f"seed {seed}: no input shift from 0 to 8 cycles makes the model match the RTL; "
                      f"last mismatch: {last}")
        informative += len(good) < 9
        common &= set(good)
        assert common, (f"seed {seed}: it needs input shift {good}, but the earlier cases need a "
                        f"shift that is not in that list")
    assert informative >= max(1, CASES // 8), (
        f"only {informative} of {CASES} cases depend on the input timing: this run proves little")
    dut._log.info(f"{CASES} cases with changing inputs match the model; the RTL sees the inputs "
                  f"{sorted(common)} cycles after the model ({informative} cases depend on the timing)")
