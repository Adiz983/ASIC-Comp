# Applying the additions

Unzip over your repository root. Nothing in `src/` is touched, so the hardened design is unchanged.

## New files
tools/pbasm.py, pbscen_ext.py, pbisa.py, pbmutate.py; programs/uart_tx_param.asm, spi_master_modes.asm,
jtag_master.asm, i2c_master_write_fast.asm; test/test_extra.py, test_random_push.py, test_od.py;
formal/ (4 files); design/vs_pio.md, design/extensions.md; .github/workflows/model.yaml, formal.yaml.

## Files that replace yours: check each with `git diff` before committing
- `tools/pbsim.py`  expect exactly two hunks: the `rxf_depth=None` parameter and docstring of `run()`, and the
  `push` branch (stalls when `rxf_depth` is set). If git shows anything else, keep yours and re-apply those two.
- `tools/pbrand.py`  adds `case(seed, push=False)`; seeds 0 to 1999 produce identical programs with the default.
- `test/Makefile`  only `COCOTB_TEST_MODULES = test,test_host,test_od`.
- `test/Makefile.core`  only `...,test_fifo,test_extra,test_random_push`.
- `scripts/check.sh`  adds the new checks (and `FORMAL=1`).

## Suggested order (so one failure does not hide another)
1. `python3 tools/pbsim.py && python3 tools/pbisa.py && python3 tools/pbasm.py --selftest && python3 tools/pbscen_ext.py`
2. `python3 tools/pbmutate.py` (49 of 49) and `python3 tools/pbmutate.py --profile rtl --check`
3. `cd test && make -B -f Makefile.core`  (new: test_extra, test_random_push)
4. Before editing `test/Makefile`, run `test_od` alone: `cd test && make -B COCOTB_TEST_MODULES=test_od`.
   It touches the pads, so it also runs in the gate-level job once it is in `test/Makefile`.
5. `sby -f formal/pb_fifo.sby bmc` and `sby -f formal/pb_exec.sby bmc`
6. `python3 tools/pbmutate.py --profile rtl`  (slow; R21 and R24 are expected to survive)

## Not run by me (no Verilog simulator or SymbiYosys available)
test_extra, test_random_push, test_od, the formal jobs, the RTL mutants. A failure in any of them is
information, not necessarily a bug in the design: report it and I will look at the log.
