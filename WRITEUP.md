# Barrel-threaded protocol emulator: write-up

Entry for the Jane Street protocol emulator ASIC competition (Tiny Tapeout, IHP SG13CMOS5L, 8x4 tiles).
Authors: Adiz Fazilov, Jason Evans. Repository layout and commands: `README.md`.

## 1. In one page

The chip is a small processor made to bit-bang protocols. **Four hardware threads share one execution
pipeline and one 512 x 32 instruction SRAM.** A 16-entry slot table, written by the host, says which thread
issues in each clock. A thread can issue at most once in four clocks, so the pipeline needs no hazard logic and
**every instruction has exactly predictable timing, without interrupts**. Each thread has its own registers,
shift registers, FIFOs, clock divider, pin window and CRC registers, so the same firmware can run on other pins at
another speed, and several protocols can run at once.

An instruction is 32 bits. One instruction can change pins (a side-set field), hold an exact time (an 8-bit delay
field) and branch. The instruction set has `jmp`, `wait`, `set`, `in`, `out`, `pull`, `push`, `mov`, 16-bit ALU
operations, IRQ flags for thread-to-thread signalling, and a CRC unit with a programmable polynomial, width and bit
order. Pins can be open drain, and `wait` / `jmp pin` follow the real pad level, which makes I2C clock stretching
work. The full instruction set is in `design/isa.md`.

What runs on it today, each with a peer model of the other end of the wires or a reference check:

| Protocol | Role | Notes |
|----------|------|-------|
| UART | transmit, receive | 115200 baud, 0.5 % error; three UARTs at once from one program, one at half the baud rate; the transmitter is also parameterised for clock, baud rate, 5 to 8 data bits, parity and 1 or 2 stop bits (error below 0.5 % at every tested clock and baud rate) |
| SPI | master (625 kHz), slave | the master in all four modes (CPOL/CPHA) from one parameterised source; the slave is mode 0 and releases MISO while CS_N is high |
| I2C | master write, master read, **target** | 100 kHz, and the master write also at 400 kHz (fast-mode times computed from the clock); the master handles clock stretching and NACK; the target handles START, repeated START, STOP and a different address |
| 1-Wire | master | reset, presence, Read ROM; the ROM code's CRC-8 is checked by the CRC unit |
| WS2812 LEDs | transmit | 1.28 us per bit (8 ticks), inside the datasheet windows |
| PS/2 | receive | start, data, parity, stop |
| pulse width / pulse train | capture, generate | a small logic analyzer; PWM bursts, servo pulses, IR codes |
| CRC | CRC-32, CRC-16/USB, CRC-5/USB, CRC-16/GENIBUS, CRC-8/MAXIM | checked against the catalogue values |
| JTAG | master | a TMS/TDI sequencer; reads an IDCODE and shifts through a BYPASS register of a modelled TAP |

Not done: low-speed USB and 10 Mbit Ethernet (section 8).

## 2. Why this architecture

The task rewards flexibility, so the design question was what makes a chip *reprogrammable* for protocols nobody
planned. We chose these answers:

- **Timing you can count.** A barrel pipeline gives every thread one instruction slot at fixed intervals. A
  program's timing is its instruction count plus its `delay` fields, so firmware can hit a protocol's windows
  exactly (the 1-Wire master needs a 63 us write slot and an 11 us read sample point). There are no interrupts and
  no caches.
- **Concurrency without arbitration.** Threads do not compete; the slot table gives each its own slots. Adding a
  UART on another pin means starting another thread.
- **Per-thread speed.** A divider makes a thread tick every N of its slots, so one program serves several baud
  rates.
- **Pins as windows.** A thread's `set`, `out` and side-set write a window of pins (`set_base`, `set_count`, ...),
  so threads share the pin vector safely when their windows do not overlap. A fixed 5-bit window once erased a
  neighbour's pins; the three-UART test caught it, and `set_count` / `side_count` are the fix.
- **Open drain as a mask.** For a pin with its `od` bit set, writing 0 pulls the line low and writing 1 releases it.
  I2C and 1-Wire then need no direction juggling.
- **A CRC unit instead of a protocol block.** It is bit-serial with a programmable polynomial, so it serves USB
  (CRC-5, CRC-16), Ethernet (CRC-32) and also 1-Wire's CRC-8, which we did not plan for.
- **One SRAM macro.** The IHP 512 x 32 macro is about 6.5 % of the tile and leaves room for the logic.

Things the architecture made possible that we did not design for: a 1-Wire master (one new program, the CRC unit
reused with a polynomial we had not tried), WS2812 timing, PS/2 receive, and an SPI slave and I2C target, which
add the *target* roles without any change to the hardware.

## 3. Toolchain

- `tools/pbsim.py`: an assembler (`python3 tools/pbsim.py prog.asm [origin]` prints one 32-bit word per line)
  and a cycle-level reference model of the core.
- `tools/pbhost.py`: a host driver. A frame on the SPI port is exactly 7 bytes, so it is one SPI transfer on the
  demo board's RP2350. It builds the frames and has a driver class for MicroPython (`load_program`, `set_slots`,
  `configure_thread`, `push_tx`, `pop_rx`, `run`).
- `tools/pbasm.py`: a preprocessor in front of the assembler (constants, expressions, conditional assembly, `-D` parameters and clock-aware timing helpers such as `baud_ticks()` and `us_min()`), so one source is retimed for another clock, baud rate, SPI mode or I2C speed instead of being rewritten.
- `programs/`: 19 example programs. Each has a peer model and a check in `tools/pbscen.py` or `tools/pbscen_ext.py`.

## 4. Verification

Plain Verilog, simulated with Icarus Verilog and cocotb. We had no FPGA, so everything before silicon is simulation:
RTL, then the gate-level netlist. `design/verification.md` has the details and the current status table.

1. **An executable specification.** The Python model is the reference; the ISA document is fixed to match it.
2. **27 scenarios**, the protocol ones each with a peer model of the other end of the wires (a UART sender, an SPI master and
   slave, an I2C master and slave that checks standard-mode timing, a 1-Wire device that checks the slot windows, a
   PS/2 device, ...). The same scenarios and the same checks run on the model and on the RTL.
3. **Tests that can fail.** We broke programs and the RTL on purpose and checked that a test notices. That was
   more than 60 breakages: wrong bit times, sampling on the wrong edge, no clock-stretch handling, bad pulse
   widths, a CRC that is never fed, an ignored NACK, and others. They showed that our first SPI-slave check let
   a slave drive MISO while it was not selected, and that our first I2C-target scenario could not see a master
   NACK being ignored; we fixed the program and the checks. Running the 1-Wire scenarios for the first time showed
   two bugs in our device model and one in the program.
4. **RTL against the model, cycle by cycle**, with one constant offset for the pipeline latency: UART, three
   concurrent UARTs, and **constrained-random programs** (1 to 4 threads, random thread configuration, every
   instruction class except `push`): 25 per run, and 300 in a longer run. The same programs run again with **input
   pins that change at random times**; there the model gets the inputs shifted by the RTL's sampling delay, and
   the test searches for that shift instead of assuming it.
5. **FIFOs on the RTL**: a full RX FIFO stalls `push` and nothing is lost, order holds under random drain timing,
   two threads' FIFOs are independent, and the TX FIFO feeds `pull` in order. We confirmed these tests by breaking the
   RTL (making `push` ignore the full flag): three of them fail.
6. **Chip level through the real pins**, on the RTL, and in CI on the gate-level netlist: the chip is programmed
   over SPI and runs a UART loopback; a second test does the same using only the host driver's frames and also
   checks a soft reset.
7. **Independent CRC reference.** The catalogue check values (`b"123456789"`) are asserted before any test uses
   the reference implementation.

8. **Formal verification** (SymbiYosys, `formal/`, bounded). `pb_fifo` is compared with a scoreboard: nothing is lost or repeated, order is kept, a full FIFO ignores a push even when a pop happens in the same clock, and an empty one ignores a pop; checked up to 12 clocks (at depth 26 the solver needed over an hour for a single clock and hit the 6-hour CI limit, so the depth was cut). `pb_exec` is combinational, so one step covers every instruction word and every thread state: a stalled instruction changes nothing but the side-set pins, FIFO strobes only come from a completed pull or push, `halt` comes from opcode 5 and 12 to 15, a pin or direction write only touches its own window (the bug class the three-UART test found), and the delay field is passed through unchanged. All four tasks pass in CI (the `formal` workflow).
9. **Automated mutation testing** (`tools/pbmutate.py`): 50 model mutants (model, assembler, new programs, peers), all killed. It found two gaps in our own tests, both closed: `mov isr` did not have to reset the ISR count in the LSB-first fill, and a shortened first stop bit was hidden by the idle time parity adds. The `model` workflow runs it on every push. 26 RTL mutants are defined for local runs and have not been run yet.
10. **ISA conformance tests** (`tools/pbisa.py`): 13 directed tests with expected values worked out by hand, independent of the model code.
11. **Core RTL tests in CI** (the `core` workflow, `test/Makefile.core`): all 19 pass. They are the original 9, nine extra protocol scenarios (SPI modes 0 to 3, JTAG, I2C at 400 kHz) and random programs that use `push`, compared with a model that has a bounded RX FIFO.
12. **Open drain at the pads** (`test/test_od.py`): the first test of the open-drain mask and of the `uio_oe` logic in `project.v` through the real pins, on the RTL and on the gate-level netlist. Nothing exercised that path before, although I2C and 1-Wire depend on it.
13. **The new tests were tested too.** The first CI run of the extra scenarios on the RTL failed 4 of 19: our SPI slave peer assumed the pins were already set at cycle 0, which is true in the model and not in the RTL. We reproduced it on the model by letting the peer see the pins 4 cycles late, fixed the peer (an undriven pin reads as pulled up, as on the board) and kept the old peer as a mutant that the suite must kill.

Not done: unbounded formal proofs (the formal runs are bounded model checks), and a test on
real silicon or on the demo board.

## 5. Physical design

Hardened with the Tiny Tapeout flow at 25 MHz (`CLOCK_PERIOD` 40 ns); `flow_log.md` lists every run.

| Item | Last hardened commit (`6f256ee`) |
|------|----------------------------------|
| Cells (without fill and tap) | 24,420 |
| Utilization | 32.7 % |
| Flip-flops | 2,578 |
| Precheck | 10 of 10 pass |
| Gate-level test (CI) | passes |
| Worst setup slack, slow / typical / fast corner | +3.99 / +14.32 / +20.34 ns |
| Worst hold slack, slow / typical / fast corner | +0.61 / +0.28 / +0.095 ns |

Five hardening runs failed before the first clean one, and each failure led to one change. The decision log
(`design/decisions.md`) has the numbers.

| Change | Why |
|--------|-----|
| 8 threads: the flow ran into the 6-hour limit | Detailed routing was stuck at 25,126 violations after three passes (Metal3 93 % used) |
| 4 threads instead of 8 | Per-thread state and FIFOs were most of the flip-flops; four threads still fill the pipeline |
| Clock period 40 ns instead of 20 | The config said 50 MHz, the design is specified for 25 MHz |
| Thread state copied into execute registers one stage early | The worst slow-corner path (-10.0 ns) went through the thread-select fanout and the read mux |
| Instruction register after the SRAM, execute in a later cycle | Then all violators started at the SRAM output (-10.7 ns); output latency is now 4 cycles |
| 12 ns setup guard band for the resizer | It stops at zero slack in the typical corner, and the slow corner is slower; result +4.0 ns |
| Two-flop input synchroniser | The pads are asynchronous to the clock |

The fast-corner hold margin is small, so re-run the flow after any RTL change.

After the design was hardened, the Tiny Tapeout action `tt-gds-action@ttihp27a` moved to a newer LibreLane whose IR-drop step stops the flow with `[PSM-0069] Check connectivity failed on VPWR` for the IHP SRAM macro, with no change to our inputs. According to Tiny Tapeout this is a false positive: the macro's LEF has a Metal4 obstruction in the gap between the VDD! and VDDARRAY! segments of each power column, where our stripes cross, and the GDS has no metal there. (The check in LibreLane 3.1.0.dev4 was a placeholder that always passed.) We keep the action on `@ttihp27a` and pin `librelane-version: 3.1.0.dev4` in `gds.yaml`, as Tiny Tapeout recommended. LVS passes (`Circuits match uniquely`) and the precheck and gate-level jobs are green. `design/decisions.md` has the details.

## 6. How we used AI

We used Claude (Anthropic) through the chat interface throughout. It wrote the first versions of the model, the
RTL, the tests and the documents, and helped read the hardening logs and timing reports. The assistant had no
Verilog simulator and no network, and it could not run our CI. Our process therefore was:

- the assistant writes and tests everything it can in Python, and gives us a bundle;
- we run `scripts/check.sh` and every GitHub Actions flow ourselves and paste the output back;
- every test has to be shown to be able to fail (mutation testing), and the model and the RTL are kept in step
  operation by operation.

It was wrong more than once, and the checks caught it: two bugs in the 1-Wire device model and one in the 1-Wire
program (found when their scenarios first ran), a weak SPI-slave check and a weak I2C-target scenario (found by
mutation tests), a hypothesis that the CRC chain was the timing bottleneck (the timing report showed it was not,
so a rewrite was written, proved equivalent in Python, and not applied), and quoting bugs in patch scripts found
by testing the scripts. The timing numbers in this document come from the CI artifacts, not from the assistant.
`design/ai_usage.md` has the dated log.

Later work followed the same rules, and CI and the tests caught the assistant's mistakes there too: wrong file paths in the first formal job; a formal depth that had never been tried and ran for hours; an SPI test peer that assumed the pins were set at cycle 0 (it passed on the model and failed 4 of 19 tests on the RTL; reproduced on the model with a delayed peer); two gaps in our own tests that mutation testing found; and a wrong statement about which branch had failed hardening, corrected from the logs.

For the record, the history contains a commit that was authored by Claude and is not part of the design on `main`: `a174cae` (2026-11-19, "Add RTL v0: 8-thread barrel core, host SPI port, tests and docs") on the branch `rtl-v0`. It is a separate attempt at the RTL that we did not use (pull request #1 was closed without merging); the design here comes from the model-first process described above.

## 7. Reproduce

```
git clone https://github.com/Adiz983/ASIC-Comp.git && cd ASIC-Comp
python3 tools/pbsim.py                  # model and 27 scenarios (stdlib only)
bash scripts/check.sh                   # every simulation test (needs cocotb 2.0.1 and Icarus Verilog)
```

The GitHub Actions workflows `gds`, `test` and `docs` run the Tiny Tapeout flow, the cocotb tests and the docs
build, including the precheck and the gate-level test.

## 8. Limits and what we would do next

- **No USB or Ethernet.** Low-speed USB needs NRZI, bit stuffing, a differential pin pair, SE0 handling and clock
  recovery, and a 24 MHz clock. The CRC unit already covers its CRC-5 and CRC-16.
- **Speed.** A thread issues once in four clocks and polls pins every two ticks, so we estimate an SPI slave tops
  out around 1 MHz at 25 MHz (the test runs it at 156 kHz); the master runs at 625 kHz.
- **Timing margin.** +4 ns in the slow corner at 25 MHz, and a thin fast-corner hold margin.
- **Not tested in silicon or on the board.** The MicroPython driver has not been run on an RP2350; its frames are
  tested against the RTL in simulation.
- **I2C target:** no clock stretching, 7-bit addresses only. **SPI slave:** a frame cut short by CS_N is not
  handled. These are noted in each program's header.
- **Unbounded formal proofs** (the formal runs are bounded) and running the 26 RTL mutants are the next verification steps.

## Credits

The SRAM integration (power-stripe step, macro configuration, simulation model) is adapted from the Tiny Tapeout
`ttihp-cmos5l-sram-example` and Ken Pettit's `ihp-um-janestreet-prism` (both Apache-2.0).
