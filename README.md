# Barrel-threaded protocol emulator (Tiny Tapeout IHP SG13CMOS5L, 8x4 tiles)

A reprogrammable protocol emulator: eight hardware threads share one pipeline and
one instruction SRAM, scheduled by a host-written slot table. Firmware bit-bangs
UART, SPI, I2C and other protocols with cycle-exact timing, no interrupts.
Entry for the Jane Street protocol emulator ASIC competition.

| Path | What |
|------|------|
| `design/isa.md` | instruction set, timing rules, host interface, pin map, register map |
| `design/verification.md` | how it is verified, and the current status |
| `design/decisions.md`, `design/ai_usage.md` | design decision log, how AI tools were used |
| `tools/pbsim.py` | assembler and cycle-level reference model with protocol self-checks |
| `tools/pbrand.py` | constrained-random program generator |
| `tools/pbscen.py` | peer models (UART, SPI, I2C, PS/2, ...) and protocol checks, shared by the model and RTL tests |
| `programs/` | example programs: UART TX/RX, SPI master, I2C master write and read, WS2812 LEDs, PS/2 receive, pulse-width capture, pulse-train generator |
| `src/` | RTL: `pb_exec` (instruction logic), `pb_core` (threads, pipeline), `pb_host` (SPI), `project.v` (top) |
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
