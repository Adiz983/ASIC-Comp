<!---
This file is used to generate your project datasheet.
-->

## How it works

A hardware-multithreaded ("barrel") processor made for bit-banging protocols. Four thread contexts share one execution pipeline and one 512 x 32 instruction SRAM. A 16-entry **slot table**, written by the host, decides which thread issues in each clock, so every thread runs with exactly predictable timing and no interrupts. Each thread has its own program counter, registers, shift registers, TX/RX FIFOs, clock divider, CRC registers and pin windows, so the same program can run on different pins at different speeds.

Instructions are 32 bits wide: opcode, an 8-bit delay, a side-set field that changes pins in the same cycle, and an operand. One instruction can change a pin, hold an exact time, and branch. Instructions: `jmp` (with conditions on pins, x, y and x != y), `wait` (on a pin or an IRQ flag), `set`, `out`, `in`, `pull`, `push`, `halt`, `mov` (with invert and bit reverse), 16-bit ALU operations, `irq`, and `crc`. The CRC unit has a programmable polynomial, width and bit order, and is checked against CRC-32, CRC-16/USB, CRC-5/USB and CRC-16/GENIBUS. IRQ flags let threads signal each other. Pins can be open-drain (for I2C); `wait` and `jmp pin` follow the real pad level, so clock stretching works.

Example programs in `programs/`: UART transmit and receive, SPI master and slave (mode 0), I2C master write and read with clock stretching and NACK handling, an I2C target (write, read, repeated START), a 1-Wire master that reads a device's ROM code and checks its CRC, a WS2812 LED strip driver, PS/2 receive, a pulse-width capture program (a small logic analyzer), a pulse-train generator for PWM bursts, servos and IR codes, CRC over a byte stream, an ALU demo, and an IRQ hand-over between two threads. Three UARTs at two baud rates run at once from one program. The design is timed for a 25 MHz clock. Full documentation: `design/isa.md`.

## How to test

The host is the demo board's RP2350. It talks to the chip over SPI (mode 0, MSB first, SCK at most clock/16) on `ui[0]` (SCK), `ui[1]` (MOSI), `ui[2]` (CS_N) and `uo[7]` (MISO). Each frame is 56 clocks: a 16-bit command, 8 dummy clocks, and 32 data bits. The host loads a program into the instruction memory, fills the slot table, configures the threads, queues words into the TX FIFOs, and sets `run`. Only threads 0 to 3 exist. Reading the ID register (space 5) returns `0x50424D31`. The state is lost when the design is deselected, so the program has to be loaded again.

`tools/pbsim.py` is the assembler and a cycle-level reference model: `python3 tools/pbsim.py prog.asm [origin]` prints the instruction words to load. `bash scripts/check.sh` runs every simulation test.

## External hardware

- Protocol pins P0 to P7 are the `uio` pins, P8 to P14 are `uo[0..6]` outputs, and P8 to P12 inputs are `ui[3..7]`.
- I2C: connect SDA and SCL to two of `uio[0..7]` with 4.7 kOhm pull-ups to 3.3 V, and set those pins in the open-drain register.
- UART and SPI need nothing more at 3.3 V; use a level shifter or transceiver on a Pmod for other voltages.
