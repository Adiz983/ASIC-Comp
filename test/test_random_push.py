"""Constrained-random programs WITH `push`, RTL against the model, cycle by cycle.

The earlier random test leaves out `push`: the model's RX FIFOs used to be unbounded, so a full FIFO
could not be compared. The model now takes rxf_depth=4, like the RTL: `push` stalls while the FIFO is
full and nothing drains it in these tests, so a thread that pushes five times stops, in the model and
in the RTL, at the same cycle. Pin and pin-direction waveforms must match with one constant offset.
Cases come from tools/pbrand.py case(5000 + n, push=True); a failure names the seed.
PB_PUSH_CASES=100 for a longer run."""
import os
import sys

import cocotb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbrand  # noqa: E402
import pbsim  # noqa: E402
from pbtb import (CTRL, compare, configure_thread, cfg, load_program, record,  # noqa: E402
                  reset, set_slots, start_clock)

CASES = int(os.environ.get("PB_PUSH_CASES", "40"))
CYCLES = 1200


@cocotb.test()
async def random_programs_with_push_match_model(dut):
    start_clock(dut)
    active = full = 0
    for n in range(CASES):
        seed = 5000 + n
        c = pbrand.case(seed, push=True)
        const = c["pins_in"]
        dwave = [(0, 0)]
        wave, th = pbsim.run(c["words"], c["threads"], c["sched"], CYCLES + 20,
                             lambda t, p, d, v=const: v, dwave=dwave, rxf_depth=4)
        full += any(len(h.rxf) == 4 for h in th)

        await reset(dut)
        dut.pins_in.value = const
        await load_program(dut, c["words"])
        for thread, t in enumerate(c["threads"]):
            await configure_thread(dut, thread, t)
        await set_slots(dut, c["sched"])
        await cfg(dut, CTRL, 1)
        pins, dirs = await record(dut, CYCLES)
        try:
            k1 = compare(pins, wave, CYCLES, "pins")
            k2 = compare(dirs, dwave, CYCLES, "dirs")
            assert k1 is None or k2 is None or k1 == k2, f"pins offset {k1} but dirs offset {k2}"
        except AssertionError as e:
            raise AssertionError(f"seed {seed}: {e}") from None
        active += bool(pins or dirs)
    assert full >= max(1, CASES // 10), f"only {full} of {CASES} cases fill an RX FIFO: this run proves little"
    dut._log.info(f"{CASES} random cases with push match the model ({active} with pin activity, "
                  f"{full} with a full RX FIFO)")
