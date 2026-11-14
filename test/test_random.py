"""Constrained-random programs, 1 to 4 threads, RTL against the model.
Compares the pin and pin-direction waveforms. Seeds are fixed, so a failure
names a seed that reproduces it (tools/pbrand.py case(seed))."""
import os
import sys

import cocotb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbrand  # noqa: E402
import pbsim  # noqa: E402
from pbtb import (CTRL, compare, configure_thread, cfg, load_program, record,  # noqa: E402
                  reset, set_slots, start_clock)

CASES = int(os.environ.get("PB_RANDOM_CASES", "25"))
CYCLES = 1200


@cocotb.test()
async def random_programs_match_model(dut):
    start_clock(dut)
    active = 0
    for seed in range(CASES):
        c = pbrand.case(seed)
        const = c["pins_in"]
        dwave = [(0, 0)]
        wave, _ = pbsim.run(c["words"], c["threads"], c["sched"], CYCLES + 20,
                            lambda t, p, d, v=const: v, dwave=dwave)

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
    dut._log.info(f"{CASES} random cases match the model ({active} with pin activity)")
