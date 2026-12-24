# Decision log

| Decision | Reason |
|----------|--------|
| Barrel-threaded core with a slot table | Cycle-exact timing without interrupts; concurrency; one shared SRAM port; a pipeline without hazard logic |
| Plain Verilog | No OCaml/Hardcaml experience in the team; spend the time on verification and the write-up |
| No FPGA | None available; verify with simulation, RTL and gate level |
| IHP SRAM macro for instruction memory, first 256x16 then 512x32 with 32-bit instructions | One instruction can carry a delay, a side-set pin write and a branch; room for USB-sized programs; the macro is about 6.5 % of the tile |
| Per-thread `set_count` / `side_count` | A fixed 5-bit `set` window erased neighbouring threads' pins; shown by a failing three-UART test |
| Per-pin open-drain mask `od` | I2C without per-bit direction juggling; clock stretching works because `wait` follows the pad level |
| Per-thread clock divider | An 8-bit delay alone cannot make slow baud rates; it also gives different baud rates from one program |
| Pin windows instead of a flat pin space | Threads share pins safely when their windows do not overlap |
| 56-clock SPI frames with 8 dummy clocks, SCK at most clk/16 | Synchroniser latency and read-data setup; the SPI logic was cross-checked with a Python port |
| RX `push` stalls when the FIFO is full | Never drop data silently |
| Test windows: the model runs 20 cycles longer than the RTL is watched | Two early failures were test-window bugs, not hardware bugs |
| Scenarios shared between model and RTL (`pbscen.py`) | The same protocol checks hold both to the same standard |

## ISA v1 hardening (November 2026)

| Decision | Reason |
|----------|--------|
| ISA v1: `mov`, ALU, IRQ flags, CRC unit | The competition rewards flexibility. The CRC unit covers USB (CRC-5, CRC-16) and Ethernet (CRC-32); IRQ flags let threads cooperate; `mov` and the ALU let programs compute |
| 4 threads instead of 8 (`NT = 4`) | With 8 threads (commit af1c349) the CI run hit its 6-hour limit in detailed routing: 47,317 violations after the first pass, 25,126 after the third, about 50 minutes per pass, with Metal3 93 % used and 12,517 overflow. Per-thread state and FIFOs make up most of the flip-flops, so halving the threads roughly halved them. Four threads still fill the pipeline at one issue per four slots |
| `CLOCK_PERIOD` 40 ns (was 20) | `src/config.json` said 20 ns (50 MHz) while the design is specified for 25 MHz. At 20 ns setup failed in the slow and typical corners; at 40 ns only the slow corner failed |
| Copy of the thread state into execute registers one stage early (c1) | The worst slow-corner path (-10.0 ns) started at what I took to be the thread-select register (the netlist names are anonymous), ran through about 12 buffer stages (about 14 ns) and then the per-thread read mux. Reading the thread state one stage earlier removed both |
| Instruction register after the SRAM; execute and commit in c3 | After that, all 128 violating endpoints started at `sram/A_DOUT[2]` (-10.7 ns; the SRAM output arrives at 7.75 ns in the slow corner). Registering the instruction takes the memory delay out of the execute path. Cost: pin outputs appear 4 cycles after the model's instead of 3; the same-thread spacing is still 4 slots |
| Setup guard band: `PL_RESIZER_SETUP_SLACK_MARGIN` and `GRT_RESIZER_SETUP_SLACK_MARGIN` = 12 ns | The resizer stops at zero slack in the typical corner, and the slow corner is about 1.3 times slower. The margin makes it over-fix. Result: slow-corner setup slack +4.0 ns |
| Dropped: rewriting the CRC step as one left-aligned chain | Proved equivalent in Python (307,200 random cases), but the worst path had no XOR cells, so the CRC chain was not the bottleneck. Not applied |
| Upload the post-route STA reports as a CI artifact, even when the flow fails | The CI log only shows a truncated slack table; the reports name the failing paths and their slack |
| Two-flop input synchroniser on the protocol input pins | The pads are asynchronous to the clock, and the pins fed the execute stage directly. Cost: 26 flip-flops and the input is sampled 5 cycles after issue instead of 3 |

## Hardening flow and verification (December 2026)

| Decision | Reason |
|----------|--------|
| `librelane-version: 3.1.0.dev4` in `gds.yaml`, action kept on `@ttihp27a` | In December `tt-gds-action@ttihp27a` (the tag moved from commit e7a50f8 to 715292c) installed a newer LibreLane. Its IR-drop step stopped the flow with `[PSM-0069] Check connectivity failed on VPWR` for the SRAM macro, on unchanged inputs; the run that passed on 22 November had printed the same message only as a warning. Tiny Tapeout told us it is a false positive (the macro's LEF has a Metal4 obstruction between the VDD! and VDDARRAY! segments of each power column) and recommended this pin. Checked: LVS reports `Circuits match uniquely`, precheck and the gate-level test are green. We first pinned the whole action to commit e7a50f8, which also passed |
| Formal depth 12 for `pb_fifo` | At depth 26 the solver (yices) needed over an hour for a single clock and was cancelled by the 6-hour limit; clocks up to 13 had taken under two minutes, clock 14 about six minutes and clock 15 over an hour. Depth 12 finishes quickly and still lets the FIFO fill and drain more than once |
| `test/test_od.py` | Nothing tested host register 1 or the `uio_oe` logic in `project.v`, and I2C and 1-Wire depend on them |
| Peers read undriven pins as pulled up, and the extra scenarios also run with the peer seeing the pins late | An SPI peer that read raw pin values passed on the model and failed 4 of 19 tests on the RTL (the pin register is 0 for the first cycles); the model self-test now reproduces that class of bug |
