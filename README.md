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

| Path | What |
|------|------|
| `design/isa.md` | instruction set, CRC unit, timing rules, pipeline, host interface, pin map, register map |
| `design/verification.md` | how it is verified, and the current status |
| `design/decisions.md`, `design/ai_usage.md` | design decision log, how AI tools were used |
| `flow_log.md` | every hardening run: cells, utilisation, timing, precheck |
| `tools/pbsim.py` | assembler and cycle-level reference model with protocol self-checks |
| `tools/pbrand.py` | constrained-random program generator |
| `tools/pbscen.py` | peer models (UART, SPI, I2C, PS/2, ...) and protocol checks, shared by the model and RTL tests |
| `programs/` | example programs: UART TX/RX, SPI master and slave, I2C master write and read, I2C target, 1-Wire master, WS2812 LEDs, PS/2 receive, pulse-width capture, pulse-train generator, CRC over bytes, ALU demo, IRQ hand-over between two threads |
| `src/` | RTL: `pb_exec` (instruction logic), `pb_core` (threads, pipeline), `pb_fifo`, `pb_host` (SPI), `project.v` (top) |
| `test/` | cocotb tests: core against the model, chip over SPI |
| `docs/info.md` | datasheet text |

## Quick start

```
python3 tools/pbsim.py                    # model self-checks (stdlib only)
python3 tools/pbsim.py programs/uart_tx.asm   # assemble: one 32-bit hex word per line
bash scripts/check.sh                     # every simulation test (needs cocotb + Icarus Verilog)
```

## Credits

The SRAM integration (power-stripe step, macro configuration, simulation model)
is adapted from the Tiny Tapeout `ttihp-cmos5l-sram-example` and Ken Pettit's
`ihp-um-janestreet-prism` (both Apache-2.0).
