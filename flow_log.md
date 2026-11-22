| Commit | Clock | Cells | Utilization | Timing / notes | Runtime | Precheck |
|--------|-------|-------|-------------|----------------|---------|----------|
| 01e7553 | 25 MHz | 53 | 0.072 % | counter placeholder; no setup/hold/slew/cap violations (slack value not reported) | 19s (re-run) | 10/10 pass |
| 5197d21 | 25 MHz | 130 | 0.183 % | SRAM 256x16 demo; gl_test 4/4 pass | n/a | 10/10 pass |
| 226e8ce | 25 MHz | 142 | 0.224 % | SRAM 512x32 demo; 18 lint warnings (unused bits) | n/a | 10/10 pass |
| 7084150 | 25 MHz (CLOCK_PERIOD 40 ns) | 24407 | 32.229 % | ISA v1, 4 threads, execute in c3, 12 ns setup margin; setup slack +4.0 ns slow / +14.4 typ / +20.4 fast; worst hold +0.06 ns (fast); gl_test 1/1 | 2h30m | 10/10 pass |
