# Verification

Plain Verilog, simulated with Icarus Verilog and cocotb. No FPGA was available,
so everything before silicon is simulation: RTL, then the gate-level netlist.

## Approach

1. **Executable specification.** `tools/pbsim.py` is an assembler plus a
   cycle-level model of the core. `tools/pbscen.py` holds peer models and the
   protocol checks: a UART sender at the nominal baud rate, a mode 0 SPI slave
   that shifts MISO on falling edges, an I2C slave that ACKs, NACKs, stretches
   the clock, answers reads, and checks standard-mode timing (SCL low and high
   times, START hold, STOP setup), a PS/2 device, a pulse generator, and decoders
   for WS2812 bit timing and pulse trains. Nine programs are checked this way.
2. **Mutation checks on the tests.** Each protocol test was run against
   deliberately broken programs (wrong bit time, sampling at the wrong moment,
   7 clocks instead of 8, ignoring clock stretching, short setup and hold times,
   unchecked NACK). Every mutant is caught; one apparent miss turned out to be a
   too-lenient slave model, which was fixed.
3. **RTL against the model, two ways.** `test/test_core.py` runs programs on the
   RTL (`pb_core` with the real SRAM behavioural model) and compares the pin
   waveform with the model: same values, same spacing, one constant offset for
   the fixed pipeline latency. It covers a single UART and three concurrent UARTs
   at two baud rates. `test/test_peers.py` runs the peer scenarios on the RTL:
   the peers react to the RTL's own pins every cycle and the checks are the same
   ones the model passes (bytes, bit times, setup and hold times), not
   cycle-exact waveforms, because the pipeline latency shifts closed-loop
   behaviour by a few cycles.
4. **Constrained-random programs.** `tools/pbrand.py` generates programs for 1 to
   4 threads (random per-thread configuration, legal slot tables, constant input
   vectors). `test/test_random.py` compares pins and pin directions with the
   model. Seeds are fixed so every failure is reproducible
   (`PB_RANDOM_CASES=200` for a longer run).
5. **Chip level over the real pins.** `test/test.py` programs the chip over SPI,
   runs a UART transmitter and receiver (loopback on one pad), decodes the
   transmitted frame, and reads the received byte back over SPI. The Tiny Tapeout
   flow runs it on the gate-level netlist as well.
6. **Host interface.** The SPI frame logic was cross-checked with a line-for-line
   Python port of `pb_host.v` driven by the same master code as the test.

## Commands

```
bash scripts/check.sh                       # everything below, with a summary
python3 tools/pbsim.py                      # model self-checks
cd test && make -B -f Makefile.core         # core RTL against the model
cd test && make -B                          # chip over SPI, RTL
cd test && make -B GATES=yes                # chip over SPI, gate level (after a GDS run)
```

## Status

Fill this table from `scripts/check.sh` and the GitHub Actions run.

| Check | Result |
|-------|--------|
| Model self-checks | |
| Core RTL against the model (UART, 3 UARTs, 25 random cases) | |
| Peer scenarios on the RTL (10 scenarios) | |
| Random cases at 200 | |
| Chip over SPI, RTL | |
| Chip over SPI, gate level (CI `gl_test`) | |
| Precheck (CI) | |

## Not done

- Formal verification (no properties written yet).
- Cycle-exact RTL-vs-model comparison covers programs without changing inputs.
  For programs that read changing pins, the RTL is checked at protocol level
  (see above), because the RTL samples pins two cycles after the model.
- Gate-level results depend on the CI run.

## AI use

See `ai_usage.md`. In short: Claude wrote the first version of the model, RTL and
tests; we ran every check ourselves and the tests, not the author, decide.
