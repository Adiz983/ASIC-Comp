"""Open drain at the chip's pads (tt_um_adiz983, through the real pins).

Nothing else tests this path: the core tests resolve the open-drain bus inside the peer model with a
hard-coded mask, and test.py / test_host.py only use push-pull pins. Yet I2C and 1-Wire depend on
`uio_oe = (od & dirs & ~pins) | (~od & dirs)` in src/project.v and on host register 1 (od).

A thread steps pins 0 and 1 through 11, 10, 01, 00 (pin 1 high first) with both pins driven.
  od = 0b01 (pin 0 open drain, pin 1 push-pull):
      pin 0 is released (oe 0) while it is 1 and pulls low (oe 1, out 0) while it is 0;
      pin 1 is driven (oe 1) all the time.
  od = 0: both pins are driven all the time.
The test watches (uio_oe, uio_out) on pins 1:0 every clock and compares the sequence of distinct
states. It runs on the RTL and on the gate-level netlist (GATES=yes) like test.py.
"""
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbhost  # noqa: E402
import pbsim  # noqa: E402

HALF = 8          # clocks per SCK half period (SCK = clk / 16, the host interface limit)
CS_HIGH = 0b100   # ui[2] = CS_N, ui[1] = MOSI, ui[0] = SCK

PROGRAM = """
    set pins, 3 [5]         ; pins 0 and 1 high, not driven yet
    set pindirs, 3 [20]     ; both driven
    set pins, 2 [20]        ; pin 0 low
    set pins, 1 [20]        ; pin 0 high, pin 1 low
    set pins, 0 [20]        ; both low
    halt
"""


async def spi_xfer(dut, cmd, data=0):
    """One 56-clock frame (16 command, 8 dummy, 32 data bits), as in test_host.py."""
    bits = ([(cmd >> (15 - i)) & 1 for i in range(16)] + [0] * 8
            + [(data >> (31 - i)) & 1 for i in range(32)])
    dut.ui_in.value = 0
    await ClockCycles(dut.clk, HALF)
    rx = 0
    for b in bits:
        dut.ui_in.value = b << 1
        await ClockCycles(dut.clk, HALF)
        rx = (rx << 1) | ((int(dut.uo_out.value) >> 7) & 1)
        dut.ui_in.value = 1 | (b << 1)
        await ClockCycles(dut.clk, HALF)
    dut.ui_in.value = 0
    await ClockCycles(dut.clk, HALF)
    dut.ui_in.value = CS_HIGH
    await ClockCycles(dut.clk, 2 * HALF)
    return rx & 0xFFFFFFFF


async def send(dut, frames):
    for cmd, data in frames:
        await spi_xfer(dut, cmd, data)


async def monitor(dut, seen):
    """Record every distinct (oe, out) state of pins 1:0. It is started before `run` is written, because
    the thread starts a few clocks before the SPI frame that sets `run` has finished."""
    while True:
        await RisingEdge(dut.clk)
        try:
            state = (int(dut.uio_oe.value) & 3, int(dut.uio_out.value) & 3)
        except ValueError:                     # X before the design settles
            continue
        if not seen or seen[-1] != state:
            seen.append(state)


async def run_case(dut, od_mask):
    """Returns the distinct (oe, out) states of pins 1:0, in order."""
    cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = CS_HIGH
    dut.uio_in.value = 0xFF
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    seen = []
    watcher = cocotb.start_soon(monitor(dut, seen))

    await send(dut, pbhost.program_frames(pbsim.assemble(PROGRAM)))
    await send(dut, pbhost.slot_frames([0, None, None, None] * 4))
    await send(dut, pbhost.thread_frames(0, {}) + [pbhost.cfg_frame(pbhost.OD, od_mask)])
    await send(dut, [pbhost.cfg_frame(pbhost.CTRL, pbhost.RUN)])
    await ClockCycles(dut.clk, 700)            # the program takes about 280 clocks
    watcher.cancel()
    return seen


@cocotb.test()
async def open_drain_pin0_push_pull_pin1(dut):
    seen = await run_case(dut, 0b01)
    want = [(0, 0), (0, 3), (2, 3), (3, 2), (2, 1), (3, 0)]
    assert seen == want, (f"(uio_oe, uio_out) on pins 1:0 was {seen}, expected {want}: pin 0 must release "
                          f"(oe 0) while it is 1 and pull low (oe 1) while it is 0, pin 1 is always driven")


@cocotb.test()
async def push_pull_when_od_is_zero(dut):
    seen = await run_case(dut, 0)
    want = [(0, 0), (0, 3), (3, 3), (3, 2), (3, 1), (3, 0)]
    assert seen == want, f"(uio_oe, uio_out) on pins 1:0 was {seen}, expected {want}: push-pull pins always drive"
