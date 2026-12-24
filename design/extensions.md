# Extensions after ISA v1: toolchain, protocols, verification

Everything here is firmware, tools, tests and documents. **No file in `src/` changed**, so the hardened
design (commit `6f256ee`) is untouched and nothing needs hardening again.

## What was added

| Area | Files | What it gives |
|------|-------|---------------|
| Assembler front end | `tools/pbasm.py` | `.equ`, `{expr}`, `.if`/`.else`/`.endif`, `.assert`, `-D` overrides and clock-aware helpers (`us()`, `us_min()`, `baud_ticks()`). `pbsim.py`'s assembler is unchanged; the 15 old programs pass through byte for byte. |
| UART, any clock and format | `programs/uart_tx_param.asm` | 5 to 8 data bits, none/odd/even parity, 1 or 2 stop bits, any baud rate, any clock. At its defaults it assembles to exactly the words of `uart_tx.asm`. |
| SPI master, all four modes | `programs/spi_master_modes.asm` | One source for CPOL/CPHA 0 to 3. Mode 0 assembles to exactly the words of `spi_master.asm`. |
| JTAG master | `programs/jtag_master.asm` | TMS/TDI sequencer that reads TDO; reads an IDCODE and shifts through a BYPASS register. |
| I2C at 400 kHz | `programs/i2c_master_write_fast.asm` | Fast-mode timing computed from the clock; `-D FAST=0` gives standard mode. |
| Peers and scenarios | `tools/pbscen_ext.py` | SPI slave for any mode, a 16-state JTAG TAP, UART frame decoder, fast-mode I2C timing checks. |
| ISA conformance | `tools/pbisa.py` | 13 directed tests with hand-worked expected values, independent of the model code. |
| Bounded RX FIFO in the model | `tools/pbsim.py` (`rxf_depth=`), `tools/pbrand.py` (`case(seed, push=True)`) | Lets random programs use `push` and compares the stall with the RTL. Default behaviour unchanged: seeds 0 to 1999 generate identical programs. |
| Mutation testing | `tools/pbmutate.py` | 50 model mutants and 26 RTL mutants; reports a mutation score. |
| Formal | `formal/*.v`, `formal/*.sby` | `pb_fifo` against a scoreboard, `pb_exec` window and stall properties. |
| RTL tests | `test/test_extra.py`, `test/test_random_push.py`, `test/test_od.py` | The new scenarios, random programs with `push`, and the open-drain pads. |
| CI | `.github/workflows/model.yaml`, `formal.yaml` | Python checks and the formal jobs, separate from the GDS flow. |

## Results so far

Run on the Python model in an environment with no Verilog simulator:

- the original 27 scenarios, `pbisa` (13 tests), the `pbasm` self-test, 9 extra scenarios (4 SPI modes, 2 JTAG,
  3 I2C), the 12 wrong SPI mode pairings (all rejected) and 9 UART clock/format cases pass;
- **50 of 50 model mutants are killed**;
- UART baud error against nominal: 25 MHz / 115200 +0.47 %, 24 MHz / 115200 +0.16 %,
  24 MHz / 9600 (div 4) +0.16 %, 25 MHz / 9600 (div 4) -0.15 %, 30 MHz / 57600 +0.16 %,
  24 MHz / 230400 +0.16 %.

**Since then, in GitHub Actions:** all 19 core RTL tests pass (`core` workflow: the original 9, the nine extra scenarios and `test_random_push`), `test_od` passes on the RTL and the gate-level netlist, the four formal tasks pass (bounded), and `gds`, `precheck` and `gl_test` are green with LibreLane 3.1.0.dev4. **Still not run:** the 26 RTL mutants (one simulation each).


## What the new checks found

- The model's `mov isr` did not need to reset the ISR count for any existing test to pass. No program in
  `programs/` depends on it in LSB-first mode. A directed test now pins it (mutant M25).
- **The open-drain path was untested on the RTL.** The core tests resolve the bus inside the peer model
  with a hard-coded mask; the chip tests only use push-pull pins. `test_od.py` is the first test of host
  register 1 and of `uio_oe` in `project.v`.
- A shortened first stop bit goes unnoticed when parity adds idle time before the next frame: an 8N2 case
  was added (mutant P18).
- Three bugs in our own new checks, fixed before they could hide a real failure: a UART decoder that took a
  data-bit edge for a frame start, an open-drain monitor that started after the thread did, and (found by the
  first CI run of `test_extra` on the RTL) an SPI slave peer that read raw pin values: in the RTL the pin
  register is 0 for the first few cycles, so the peer saw CS_N "fall" before any pin was driven and failed all four
  SPI mode scenarios. The model passed because its program sets the pins in cycle 0. Fix: an undriven pin reads
  as pulled up, as on the board; `pbscen_ext.py` now also runs every scenario with the peer seeing the pins 4 and
  6 cycles late, and the mutant T01 (the old peer) is killed by it.

## Running it

```
python3 tools/pbasm.py --selftest
python3 tools/pbisa.py
python3 tools/pbscen_ext.py
python3 tools/pbmutate.py                       # model mutants, about 20 s
python3 tools/pbmutate.py --profile rtl --check # do the RTL edits still apply to src/?
bash scripts/check.sh                           # everything, including the cocotb suites
FORMAL=1 bash scripts/check.sh                  # plus SymbiYosys
python3 tools/pbmutate.py --profile rtl         # RTL mutants; slow (one simulation each)
```

Assemble a parameterised program:

```
python3 tools/pbasm.py programs/uart_tx_param.asm -D CLK_HZ=24000000 -D BAUD=9600 -D DIV=4 -D PARITY=2
python3 tools/pbasm.py programs/spi_master_modes.asm -D CPOL=1 -D CPHA=1 --listing
python3 tools/pbasm.py programs/i2c_master_write_fast.asm -D CLK_HZ=24000000
```

## Limits

- `RTL mutants` R21 (upper byte of the open-drain mask) and R24 (input pins 8 to 12) are expected to
  survive: no test uses those pins for open drain or input.
- The formal results are bounded model checks (`pb_fifo`: 26 clocks), not unbounded proofs.
- The new RTL scenarios have closed-loop peers: they check protocol results, not cycle-exact waveforms,
  like `test_peers.py`.
- SPI slave in modes 1 to 3, I2C read at 400 kHz and I2C multi-byte transfers are not implemented.
