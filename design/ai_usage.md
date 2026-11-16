| 2026-11 | ISA v0 draft, assembler/reference model (tools/pbsim.py), UART TX example | Ran the self-check ourselves; compare against RTL once it exists |
| 2026-11 | Model v0.2: in/push, UART RX and SPI master programs, slave and sender test models | Ran self-checks ourselves; mutation-tested the checks |
| 2026-11 | I2C master write program, open-drain slave model with clock stretching, timing checks | Ran self-checks ourselves; mutation-tested (ignoring stretch, short SCL high/START hold/STOP setup, unchecked NACK) |
| 2026-11 | RTL core v0.1 (pb_core, pb_exec, pb_fifo) and the RTL-vs-model test | Run the test ourselves; compared pin waveform against pbsim.py |
| 2026-11 | set_count/side_count, multi-thread RTL core with slot table, concurrent-UART tests (model and RTL) | Ran the model tests and the RTL-vs-model tests ourselves |
| 2026-11 | SPI host interface, chip top level and pin map, pin-level tests, random tests, docs | Ran scripts/check.sh and the CI flow ourselves; model self-checks and RTL-vs-model tests decide, not the author |
| 2026-11 | WS2812, PS/2, pulse-width, pulse-train and I2C-read programs; scenario framework (pbscen.py); RTL peer tests | Ran scripts/check.sh ourselves; mutation-tested every scenario on the model |
