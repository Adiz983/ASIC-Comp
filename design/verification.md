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
   for WS2812 bit timing and pulse trains. `python3 tools/pbsim.py` runs all 20
   scenarios on the model: the protocol programs, an ALU/`mov`/jump demo, a
   two-thread IRQ hand-over, and the CRC program against four catalogue
   algorithms.
2. **An independent reference for the CRC unit.** `crc_catalog()` implements
   the catalogue definition bit by bit; at import time it must reproduce the
   published check values for `b"123456789"` (CRC-32 `0xCBF43926`, CRC-16/USB
   `0xB4C8`, CRC-5/USB `0x19`, CRC-16/GENIBUS `0xD64E`) before any test uses it.
3. **Mutation checks on the tests.** Each protocol test was run against
   deliberately broken programs (wrong bit time, sampling at the wrong moment,
   7 clocks instead of 8, ignoring clock stretching, short setup and hold times,
   unchecked NACK); about 30 breakages in all, and every one is caught. One
   apparent miss turned out to be a too-lenient slave model, which was fixed.
4. **RTL against the model, two ways.** `test/test_core.py` runs programs on the
   RTL (`pb_core` with the real SRAM behavioural model) and compares the pin
   waveform with the model: same values, same spacing, one constant offset for
   the fixed pipeline latency (4 cycles). It covers a single UART and three
   concurrent UARTs at two baud rates. `test/test_peers.py` runs 16 of the 20
   scenarios on the RTL (the four 9-byte CRC catalogue runs are model-only,
   because the TX FIFO is 4 words deep; the RTL runs a 3-byte message per
   algorithm against the same reference). The peers react to the RTL's own pins
   every cycle and the checks are the same ones the model passes (bytes, bit
   times, setup and hold times), not cycle-exact waveforms, because the
   pipeline latency shifts closed-loop behaviour by a few cycles.
5. **Constrained-random programs.** `tools/pbrand.py` generates programs for 1 to
   4 threads: random per-thread configuration (including CRC polynomial, width
   and reflection), legal slot tables, constant input vectors, and every
   instruction class except `push`: `jmp` with all conditions, `wait` on pins
   and IRQ flags, `set`, `in`, `out`, `pull`, `mov` (all sources and
   operations), the ALU, `irq`, and `crc` (all sources, 1 to 8 bits). Register
   values are put on the pins (`mov osr, ...` then `out pins`) so a wrong result
   is visible. `test/test_random.py` compares pins and pin directions with the
   model. Seeds are fixed so every failure is reproducible
   (`PB_RANDOM_CASES=200` for a longer run).
6. **The random generator was itself mutation-tested** on the model: breaking
   the CRC polynomial by one bit changes the pin waveform of 83 of 300 random
   programs, and breaking the 32-bit bit reverse changes 42 of 300.
7. **Chip level over the real pins.** `test/test.py` programs the chip over SPI,
   runs a UART transmitter and receiver (loopback on one pad), decodes the
   transmitted frame, and reads the received byte back over SPI. The Tiny Tapeout
   flow runs it on the gate-level netlist as well.
8. **Host interface.** The SPI frame logic was cross-checked with a line-for-line
   Python port of `pb_host.v` driven by the same master code as the test.
9. **Timing sign-off from the flow, in three corners.** The hardening flow
   checks setup and hold in the slow, typical and fast corners, and the CI job
   fails if any of them has a violation. The post-route reports are uploaded as
   an artifact (`timing-reports`) even when the flow fails; the timing numbers in
   `isa.md` come from there.

## Commands

```
bash scripts/check.sh                       # everything below, with a summary
python3 tools/pbsim.py                      # model self-checks and the 20 scenarios
cd test && make -B -f Makefile.core         # core RTL against the model
cd test && make -B                          # chip over SPI, RTL
cd test && make -B GATES=yes                # chip over SPI, gate level (after a GDS run)
```

## Status

Commit `7084150` (branch `isa-v1`), `scripts/check.sh` and the GitHub Actions run.

| Check | Result |
|-------|--------|
| Model self-checks (20 scenarios) | pass |
| Core RTL against the model (UART, 3 UARTs, 25 random cases, 16 peer scenarios) | 4 of 4 tests pass |
| Random cases at 300 (RTL against the model) | pass |
| Chip over SPI, RTL | pass |
| Chip over SPI, gate level (CI `gl_test`) | 1 of 1 passes |
| Precheck (CI) | 10 of 10 pass |
| Hardening (CI `gds`) | pass, 24,407 cells, 32.2 % utilisation, 2 h 30 min |
| Setup slack, slow / typical / fast corner | +4.0 / +14.4 / +20.4 ns |
| Hold slack, slow / typical / fast corner | +0.64 / +0.27 / +0.06 ns |

## Not done

- Formal verification (no properties written yet).
- Cycle-exact RTL-vs-model comparison covers programs without changing inputs.
  For programs that read changing pins, the RTL is checked at protocol level
  (see above), because the RTL samples pins three cycles after the model.
- The random programs do not use `push`, and do not fill or drain the FIFOs
  (the model's FIFOs are unbounded, the RTL's are 4 deep).
- The input pins are not synchronised to the clock.
- The gate-level run covers only the chip-level SPI test.
- I2C repeated START and multi-byte transfers.

## AI use

See `ai_usage.md`. In short: Claude wrote the first version of the model, RTL and
tests, and helped read the hardening logs; we ran every check ourselves and the
tests, not the author, decide.
