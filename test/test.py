import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles


@cocotb.test()
async def test_counter(dut):
    clock = Clock(dut.clk, 40, unit="ns")
    cocotb.start_soon(clock.start())

    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 1)

    prev = int(dut.uo_out.value)
    for _ in range(10):
        await ClockCycles(dut.clk, 1)
        cur = int(dut.uo_out.value)
        assert cur == (prev + 1) & 0xFF, f"expected {(prev + 1) & 0xFF}, got {cur}"
        prev = cur
