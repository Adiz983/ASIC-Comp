![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Barrel-Threaded Protocol Emulator

Entry for the [Jane Street protocol emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/)
(Tiny Tapeout, IHP CMOS5L, 8x4 tiles). A programmable chip that bit-bangs UART, SPI,
I2C and more with exact timing, and can be reprogrammed for new protocols after
fabrication.

- **Eight hardware threads share one pipeline**, scheduled by a host-written slot
  table. Each thread has its own PC, registers, shift registers, FIFOs, clock divider
  and pin window.
- **PIO-style instruction set** with per-instruction delays and side-set pins, 512
  words of program memory in an IHP SRAM macro.
- **SPI host port** for loading programs and moving data; `tools/pbhost.py` is the
  driver.
- Documentation: [datasheet](docs/info.md), [ISA](design/isa.md),
  [host interface](design/host_interface.md), [verification](design/verification.md),
  [decisions](design/decisions.md), [AI usage](design/ai_usage.md).

## Status

| Area | State |
|------|-------|
| ISA v0, assembler and reference model (`tools/pbsim.py`) | done |
| RTL (`src/pb_*.v`, `src/project.v`) | done, passes all tests |
| Protocols on the RTL | UART TX/RX, SPI master (mode 0), I2C master write; several at once |
| Verification | directed protocol tests plus random programs compared with the model cycle for cycle |
| Gate-level simulation, timing closure, GDS and precheck | **not yet run** (needs the Tiny Tapeout flow) |
| Stretch goals (low-speed USB, 10BASE-T) | not started; need CRC, NRZI, bit-stuffing and autopush/autopull first |
| I2C read and repeated START, `mov`/ALU, IRQs | planned (see `design/isa.md`) |

Deadline: January 18, 2027.

## Quick start

```sh
pip install -r test/requirements.txt         # also needs iverilog
python3 tools/pbsim.py                       # reference model self-checks
python3 tools/pbsim.py programs/uart_tx.asm  # assemble: one hex word per line
cd test && make                              # RTL simulation, about 80 s
```

On the board, load a program with `tools/pbhost.py`:

```python
chip = PBHost(xfer)            # xfer() clocks 6 bytes through SPI, see pbhost.py
chip.load_program(words)       # also sets PROG_LEN
chip.config_thread(0)
chip.tx_push(0, 0x41)
chip.set_slots([0, None, None, None])
chip.start_thread(0)
chip.run()
```

## Layout

| Path | Contents |
|------|----------|
| `src/` | RTL: `pb_core` (threads, scheduler, registers), `pb_exec` (instruction execution), `pb_fifo`, `pb_host` (SPI to register bus), `project.v` (top, pins, SRAM macro) |
| `programs/` | example assembly: UART TX/RX, SPI master, I2C master write |
| `tools/` | `pbsim.py` assembler and reference model, `pbhost.py` host driver |
| `test/` | cocotb tests, including the random differential test |
| `design/` | ISA, host interface, verification write-up, decisions, AI usage log |

## Tiny Tapeout

[Tiny Tapeout](https://tinytapeout.com) makes it cheap to manufacture small digital
designs. This repository uses its IHP Verilog template; the GitHub actions harden the
design with LibreLane and run the tests.

- [FAQ](https://tinytapeout.com/faq/)
- [Build your design locally](https://www.tinytapeout.com/guides/local-hardening/)
- [Join the community](https://tinytapeout.com/discord)
