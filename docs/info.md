<!---
This file is used to generate your project datasheet.
-->

## How it works

A hardware-multithreaded ("barrel") protocol emulator for bit-banging protocols with
exact timing, reprogrammable after fabrication.

- **Eight threads, one pipeline.** Each thread has its own program counter, X/Y
  registers, 32-bit input and output shift registers, 4-word TX and RX FIFOs, clock
  divider and pin window. A host-written **slot table** (up to 16 entries) names the
  thread that issues in each cycle. A thread can issue at most once per 4 cycles
  (clock / 4 at most); the hardware inserts a bubble if the table asks for more, so
  no hazard logic is needed.
- **A PIO-style instruction set** (`jmp`, `wait`, `set`, `out`, `in`, `pull`, `push`,
  `halt`), every instruction with a delay of up to 255 ticks and a 3-bit side-set.
  Delays give exact bit timing without counting loops. See `design/isa.md`.
- **Program memory** is one 512 x 32 IHP SRAM macro, loaded by the host.
- **Open-drain mask** on the bidirectional pins (so I2C needs no direction juggling).
- **Host port**: SPI mode 0 on `ui[0..2]` and `uo[7]`. Every register read or write is
  one 48-clock transaction (`design/host_interface.md`). `tools/pbhost.py` is the
  matching host driver for MicroPython or a PC.

Protocols implemented and tested on the RTL against independent peer models: UART TX
and RX (115200 baud at 25 MHz), SPI master mode 0, I2C master write at 100 kHz with
clock stretching and NACK, all from the assembly files in `programs/`, and several at
the same time on different threads. Assembler: `python3 tools/pbsim.py prog.asm`.

## Pins

| Pin | Function |
|-----|----------|
| `ui[0]`, `ui[1]`, `ui[2]` | host SCK, MOSI, CS_N |
| `uo[7]` | host MISO |
| `uio[0..7]` | protocol pins P0..P7 (bidirectional; open-drain mask applies) |
| `ui[3..7]` | protocol inputs P8..P12 |
| `uo[0..6]` | protocol outputs P8..P14 |

## How to test

```sh
pip install -r test/requirements.txt     # needs iverilog as well
python3 tools/pbsim.py                   # reference model self-checks
cd test && make                          # RTL tests, about 80 s
```

On hardware: set the clock to 25 MHz, reset the design, and use `tools/pbhost.py`
(`PBHost`) from the RP2350. Reload the program and thread setup after every reset or
whenever the design is deselected (all state is lost). Start with `check_id()` and
the UART TX example.

## External hardware

- **I2C** needs pull-up resistors on SDA (P0) and SCL (P1) to 3.3 V. Use a Pmod or the
  board's own pull-ups, and set the open-drain mask `OD = 0b11`.
- **SPI master** needs MISO on an input-only pin: wire it to ui[3] (P8) and set
  `in_base = 8` (P0 is the MOSI output).
- UART, SPI and I2C are 3.3 V logic. Level shifting or transceivers (RS-232, RS-485,
  USB, Ethernet PHY) go on a Pmod.
