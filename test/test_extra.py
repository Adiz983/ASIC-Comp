"""The extra scenarios of tools/pbscen_ext.py on the RTL: SPI master in all four modes, JTAG
(IDCODE and BYPASS), I2C at 400 kHz and in standard mode with the parameterised program. Same
runner as test_peers.py: the peer reacts to the RTL's own pins every cycle and the checks are the ones
the model passes. They compare protocol results (bytes, bit times, setup and hold times), not
cycle-exact waveforms, because the RTL's pipeline latency shifts closed-loop behaviour by a few cycles.

Each scenario is its own cocotb test, so one failure does not hide the others."""
import os
import sys

import cocotb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbasm  # noqa: E402
import pbscen_ext  # noqa: E402
import pbsim  # noqa: E402
from pbtb import (CTRL, cfg, configure_thread, load_program, reset,  # noqa: E402
                  run_peer, set_slots, start_clock)


async def run_scenario(dut, sc):
    start_clock(dut)
    words = pbasm.load(sc["asm"], defines=sc.get("defines"))
    await reset(dut)
    dut.pins_in.value = 0
    await load_program(dut, words)
    for thread, c in enumerate(sc["threads"]):
        await configure_thread(dut, thread, c)
    sched = sc.get("sched", pbsim.SCHED)
    await set_slots(dut, sched * (16 // len(sched)))
    await cfg(dut, CTRL, 1)
    wave, rxf = await run_peer(dut, sc["peer"], sc["cycles"], len(sc["threads"]))
    try:
        sc["check"](dict(wave=wave, rxf=rxf))
    except AssertionError as e:
        raise AssertionError(f"scenario {sc['name']}: {e}") from None


def make_test(factory):
    async def test(dut):
        await run_scenario(dut, factory())
    test.__name__ = test.__qualname__ = f"extra_{factory().get('name', 'scenario')}"   # the CI summary shows the qualname
    return cocotb.test()(test)


for _f in pbscen_ext.EXTRA_FACTORIES:
    globals()[f"test_{_f().get('name')}"] = make_test(_f)
