<!---
This file is used to generate your project datasheet. Please fill in the information below and delete any unused sections.
-->

## How it works

A hardware-multithreaded ("barrel") protocol emulator. One shared execution pipeline is time-multiplexed across four threads, each with its own program counter and registers, so several protocols (UART, SPI, I2C and more) can be bit-banged at once with deterministic timing. This is a work in progress, and the current design is a placeholder counter used to test the flow.

## How to test

Run the cocotb tests in `test/` with `make -B`. More detail will be added as the design develops.

## External hardware

None yet. Pull-ups for I2C and any level shifting will be documented here when needed.
