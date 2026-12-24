![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg)

# Barrel-threaded protocol emulator (Tiny Tapeout IHP SG13CMOS5L, 8x4 tiles)

A reprogrammable protocol emulator: four hardware threads share one pipeline and
one instruction SRAM, scheduled by a host-written slot table. Firmware bit-bangs
UART, SPI, I2C and other protocols with cycle-exact timing, no interrupts. The
instruction set has a programmable-polynomial CRC unit, `mov` and ALU
operations, and IRQ flags for thread-to-thread signalling.
Entry for the Jane Street protocol emulator ASIC competition
(https://blog.janestreet.com/protocol-emulator-asic-competition/).

Hardened at 25 MHz with timing met in all three corners (worst setup slack +4.0 ns,
slow corner); details in `design/isa.md` and `flow_log.md`.

**Start with `WRITEUP.md`**: what the chip is and can do, how it was verified and hardened, and how AI was used.

## Architecture

```mermaid
flowchart LR
    host["Host (RP2350 on the demo board)"] -->|"SPI, mode 0"| hostif["pb_host: 56-clock frames"]
    hostif --> regs["Per-thread registers, slot table, TX/RX FIFOs"]
    hostif --> sram["Instruction SRAM, 512 x 32 (IHP macro)"]
    regs --> issue["Issue: the slot table picks a thread"]
    issue -->|"pc"| sram
    sram -->|"instruction"| ir["Instruction register"]
    ir --> exec["Execute (pb_exec): ALU, shifter, CRC unit"]
    regs -->|"thread state"| exec
    exec -->|"results"| regs
    exec --> pins["Pin values, directions, open-drain mask"]
    pins --> outpads["Protocol pads: uio[7:0], uo[6:0]"]
    inpads["Protocol input pads: uio[7:0], ui[7:3]"] --> sync["Two-flop synchroniser"]
    sync --> exec
```

One slot-table entry per clock picks the thread that issues. A thread may issue at most once in
four clocks, so the pipeline needs no hazard logic and every thread runs with exact timing. The
chip is built with four threads. Details: `design/isa.md`.

## Repository layout

| Path | What |
|------|------|
| `design/isa.md` | instruction set, CRC unit, timing rules, pipeline, host interface, pin map, register map |
| `design/verification.md` | how it is verified, and the current status |
| `design/decisions.md`, `design/ai_usage.md` | design decision log, how AI tools were used |
| `flow_log.md` | every hardening run: cells, utilisation, timing, precheck |
| `tools/pbsim.py` | assembler and cycle-level reference model with protocol self-checks |
| `tools/pbrand.py` | constrained-random program generator |
| `tools/pbinputs.py` | input timelines and the shift search for the changing-input random test |
| `tools/pbhost.py` | host driver for the SPI port: builds the frames, driver class for the board (MicroPython) |
| `tools/pbscen.py` | peer models (UART, SPI, I2C, PS/2, ...) and protocol checks, shared by the model and RTL tests |
| `programs/` | example programs: UART TX/RX, SPI master and slave, I2C master write and read, I2C target, 1-Wire master, WS2812 LEDs, PS/2 receive, pulse-width capture, pulse-train generator, CRC over bytes, ALU demo, IRQ hand-over between two threads |
| `src/` | RTL: `pb_exec` (instruction logic), `pb_core` (threads, pipeline), `pb_fifo`, `pb_host` (SPI), `project.v` (top) |
| `test/` | cocotb tests: core against the model (UART, random programs with constant and changing inputs, protocol scenarios), FIFO behaviour, chip over SPI and gate level; see `test/README.md` |
| `docs/info.md` | datasheet text |

## Putting a program on the chip

1. Assemble it. `python3 tools/pbsim.py programs/uart_tx.asm` prints one 32-bit word per line;
   `python3 tools/pbsim.py prog.asm 64` places the program at word 64, so several programs can
   share the instruction memory.
2. Send it over the host SPI port (frame format and register map in `design/isa.md`): write the
   words to program memory while `run` is 0, fill the slot table, set each thread's
   configuration and start address, queue words in the TX FIFOs, then set `run`.
   `tools/pbhost.py` builds the frames and has a small driver class for the board's MicroPython
   (`host.load_program(...)`, `host.set_slots(...)`, `host.configure_thread(...)`, `host.run()`);
   `test/test_host.py` runs its frames against the RTL through the chip's pins (a UART
   transmitter and a receiver).
3. The chip loses its state whenever the design is deselected, so load the program again after
   it is selected.

## Quick start

```
python3 tools/pbsim.py                    # model self-checks (stdlib only)
python3 tools/pbsim.py programs/uart_tx.asm   # assemble: one 32-bit hex word per line
bash scripts/check.sh                     # every simulation test (needs cocotb + Icarus Verilog)
```

## Tools and checks added in December 2026

| Path | What |
|------|------|
| `tools/pbasm.py` | preprocessor for the assembler: constants, expressions, `.if`, `-D`, clock-aware timing helpers |
| `tools/pbscen_ext.py` | peers and scenarios: SPI modes 0 to 3, JTAG, I2C at 400 kHz, UART formats and clocks |
| `tools/pbisa.py` | directed ISA conformance tests |
| `tools/pbmutate.py` | mutation testing: 50 model mutants (all killed), 26 RTL mutants |
| `formal/` | SymbiYosys: `pb_fifo` against a scoreboard, `pb_exec` stall and window properties (bounded) |
| `test/test_extra.py`, `test_random_push.py`, `test_od.py` | the extra scenarios, random programs with `push` and the open-drain pads on the RTL |
| `design/extensions.md`, `design/vs_pio.md` | what was added and how to run it; how the design differs from the RP2040 PIO |

## Credits

The SRAM integration (power-stripe step, macro configuration, simulation model)
is adapted from the Tiny Tapeout `ttihp-cmos5l-sram-example` and Ken Pettit's
`ihp-um-janestreet-prism` (both Apache-2.0).
