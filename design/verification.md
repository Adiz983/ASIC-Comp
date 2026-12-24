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
   for WS2812 bit timing and pulse trains. `python3 tools/pbsim.py` runs all 27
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
   concurrent UARTs at two baud rates. `test/test_peers.py` runs 23 of the 27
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
10. **Changing inputs and FIFOs.** `test/test_inputs.py` repeats the random programs with input
    pins that change at random times and compares cycle by cycle. The RTL looks at the pins a
    fixed number of cycles after the model does, so the model is given the same inputs shifted
    by that amount; the shift is searched for in every case, and one shift has to fit all of
    them. `test/test_fifo.py` tests the 4-word FIFOs directly on the RTL: a full RX FIFO stalls
    `push` and nothing is lost, words come out in order whatever the drain timing, two threads'
    FIFOs are independent, and the TX FIFO feeds `pull` in order.
11. **Host driver.** `tools/pbhost.py` builds the SPI frames. Its self-test (`python3
    tools/pbhost.py`) checks them against the bit stream `test/test.py` shifts out and against
    register images worked out by hand from the register map. `test/test_host.py` then runs the
    UART loopback through the chip's pins using only the driver's frames, and checks a soft reset,
    so the driver is tested against the RTL, not against a copy of the host logic.

12. **Formal, bounded** (`formal/`, SymbiYosys; the `formal` workflow). `pb_fifo` against a scoreboard up to 12 clocks; `pb_exec` (combinational, one step covers every instruction and thread state): a stalled instruction changes nothing but the side-set pins, FIFO strobes only from a completed pull or push, `halt` for opcode 5 and 12 to 15, pin and direction writes stay inside their window, the delay field passes through. Four tasks, all pass.
13. **Mutation testing** (`tools/pbmutate.py`): 50 model mutants, all killed (the `model` workflow); 26 RTL mutants for local runs (not run yet). Two gaps in our own tests were found and closed.
14. **ISA conformance** (`tools/pbisa.py`): 13 directed tests with hand-worked expected values.
15. **Extra scenarios and `push`** (`tools/pbscen_ext.py`, `test/test_extra.py`, `test/test_random_push.py`): SPI modes 0 to 3, a JTAG master against a TAP model, I2C at 400 kHz, and random programs with `push` against a model with a bounded RX FIFO (`rxf_depth`). The scenarios also run on the model with the peer seeing the pins 4 and 6 cycles late, which is how an SPI peer bug that only the RTL run exposed was reproduced.
16. **Open drain at the pads** (`test/test_od.py`), on the RTL and the gate-level netlist.

## Commands

```
bash scripts/check.sh                       # everything below, with a summary
python3 tools/pbsim.py                      # model self-checks and the 27 scenarios
cd test && make -B -f Makefile.core         # core RTL against the model
cd test && make -B                          # chip over SPI, RTL
cd test && make -B GATES=yes                # chip over SPI, gate level (after a GDS run)
```

## Status

Commit `6f256ee` (branch `isa-v1`), `scripts/check.sh` and the GitHub Actions run. `src/` has not changed since that commit: the hardening numbers below are from it, and the later rows (core, formal, mutation, `test_od`, hardening with the LibreLane pin) are from the GitHub Actions runs on the final commit.

| Check | Result |
|-------|--------|
| Model self-checks (27 scenarios) | pass |
| Core RTL against the model, and FIFO checks (UART, 3 UARTs, 25 random cases, 40 random cases with changing inputs, FIFO tests, 23 peer scenarios) | 9 of 9 tests pass |
| Random cases at 300 (RTL against the model) | pass |
| Chip over SPI, RTL | pass |
| Host driver frames over the chip's pins, RTL (`test_host.py`) and driver self-test | pass |
| Chip over SPI, gate level (CI `gl_test`): `test`, `test_host`, `test_od` | pass |
| Precheck (CI) | 10 of 10 pass |
| Core RTL tests in CI (`core` workflow, `Makefile.core`) | 19 of 19 pass |
| Formal, bounded (`formal` workflow: `pb_fifo` and `pb_exec`, bmc and cover) | 4 of 4 pass |
| Mutation testing, model (`model` workflow) | 50 of 50 killed |
| Hardening with `librelane-version: 3.1.0.dev4` (`gds`, `precheck`, `gl_test`) | green, LVS clean |
| Hardening (CI `gds`) | pass, 24,420 cells, 32.7 % utilisation, 2 h 59 min |
| Setup slack, slow / typical / fast corner | +4.0 / +14.3 / +20.3 ns |
| Hold slack, slow / typical / fast corner | +0.61 / +0.28 / +0.10 ns |

## Not done

- Unbounded formal proofs: the `formal/` runs are bounded model checks (`pb_fifo` to 12 clocks).
- Programs with changing inputs are compared cycle by cycle at core level only. The chip adds a
  two-cycle input synchroniser that only the chip-level test sees, so closed-loop peers are
  checked at protocol level.
- The main random programs do not use `push` (`test_random_push.py` does, item 15). FIFO behaviour is also tested directly on the RTL (item 10),
  and the model has an optional bounded RX FIFO (`rxf_depth`).
- The gate-level run covers only the chip-level SPI test.
- I2C repeated START and multi-byte transfers.

## AI use

See `ai_usage.md`. In short: Claude wrote the first version of the model, RTL and
tests, and helped read the hardening logs; we ran every check ourselves and the
tests, not the author, decide.
