"""The host driver (tools/pbhost.py) against the RTL, through the chip's real pins: the same UART
loopback as test.py, but every SPI frame comes from pbhost's frame lists, and a soft reset is checked
at the end. So the driver is tested against the RTL, not against a copy of the host logic."""
import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import pbhost  # noqa: E402
import pbsim  # noqa: E402

HALF = 8          # clocks per SCK half period: SCK = clk / 16, the host interface limit
CS_HIGH = 0b100   # ui[2] = CS_N, ui[1] = MOSI, ui[0] = SCK


async def spi_xfer(dut, cmd, data=0):
    """One 56-clock frame (16 command, 8 dummy, 32 data bits), as in test.py. Returns the 32 bits read."""
    bits = ([(cmd >> (15 - i)) & 1 for i in range(16)] + [0] * 8
            + [(data >> (31 - i)) & 1 for i in range(32)])
    dut.ui_in.value = 0
    await ClockCycles(dut.clk, HALF)
    rx = 0
    for b in bits:
        dut.ui_in.value = b << 1
        await ClockCycles(dut.clk, HALF)
        rx = (rx << 1) | ((int(dut.uo_out.value) >> 7) & 1)   # MISO, sampled before SCK rises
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


async def pads(dut, trace):
    """Emulate the board: uio pins idle high (pull-ups), driven pins read back."""
    while True:
        await RisingEdge(dut.clk)
        try:
            oe, out = int(dut.uio_oe.value), int(dut.uio_out.value)
        except ValueError:      # X before reset
            continue
        pad = (out & oe) | (0xFF & ~oe)
        dut.uio_in.value = pad
        trace.append(pad & 1)


@cocotb.test()
async def host_driver_uart_loopback(dut):
    tx = pbsim.load("uart_tx.asm")
    rx = pbsim.load("uart_rx.asm", origin=len(tx))

    cocotb.start_soon(Clock(dut.clk, 40, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = CS_HIGH
    dut.uio_in.value = 0xFF
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    trace = []
    cocotb.start_soon(pads(dut, trace))

    assert await spi_xfer(dut, *pbhost.read_frame(pbhost.IDENT)) == pbhost.CHIP_ID, "ID register"
    await send(dut, pbhost.program_frames(tx + rx))
    await send(dut, pbhost.slot_frames([0, 1, None, None] * 4))
    await send(dut, pbhost.thread_frames(0, {"txf": [0xA5]}) + pbhost.thread_frames(1, {"pc": len(tx)}))
    began = len(trace)
    await send(dut, [pbhost.cfg_frame(pbhost.CTRL, pbhost.RUN)])
    await ClockCycles(dut.clk, 3600)

    # the transmitter on the pad: 8N1, 216 clocks per bit
    line = trace[began:]
    s = next(i for i in range(1, len(line)) if line[i - 1] and not line[i])
    bits = [line[int(s + (k + 0.5) * 216)] for k in range(10)]
    sent = sum(bits[1 + i] << i for i in range(8))
    assert bits[0] == 0 and bits[9] == 1 and sent == 0xA5, f"TX frame {bits}"

    # the receiver, read back over SPI with the driver's read frames
    assert not (await spi_xfer(dut, *pbhost.read_frame(pbhost.STATUS, 1))) & 2, "RX FIFO empty"
    assert await spi_xfer(dut, *pbhost.read_frame(pbhost.RX, 1)) == 0xA5, "received byte"
    assert (await spi_xfer(dut, *pbhost.read_frame(pbhost.STATUS, 1))) & 2, "RX FIFO not empty after the pop"

    # a soft reset stops the chip and releases the pins (the transmitter had driven protocol pin 0)
    assert int(dut.uio_oe.value) & 1, "the transmitter drives pin 0 before the reset"
    await send(dut, [pbhost.cfg_frame(pbhost.CTRL, pbhost.SOFT_RESET)])
    await ClockCycles(dut.clk, 20)
    assert int(dut.uio_oe.value) == 0, "the pins are released after a soft reset"
    assert await spi_xfer(dut, *pbhost.read_frame(pbhost.IDENT)) == pbhost.CHIP_ID, "ID after the reset"
