"""The protocol scenarios of tools/pbscen.py on the RTL: UART RX, SPI, I2C write and
read (with clock stretching and NACKs), WS2812, PS/2, pulse-width capture, pulse
train. The peers react to the RTL's own pins every cycle, and the checks are the
same ones the model has to pass. They compare protocol results (bytes, bit times,
setup and hold times), not cycle-exact waveforms, because the RTL's pipeline
latency shifts closed-loop behaviour by a few cycles."""
import os
import sys

import cocotb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbscen  # noqa: E402
import pbsim  # noqa: E402
from pbtb import (CTRL, cfg, configure_thread, load_program, reset,  # noqa: E402
                  run_peer, set_slots, start_clock)


@cocotb.test()
async def scenarios_pass_on_rtl(dut):
    start_clock(dut)
    for make in pbscen.FACTORIES:
        sc = make()
        if not sc.get("rtl", True):  # e.g. messages longer than the 4-word TX FIFO
            continue
        words = pbsim.load(sc["asm"])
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
        dut._log.info(f"scenario {sc['name']}: ok")
