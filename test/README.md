# Tests

Everything runs with cocotb and Icarus Verilog. From the repository root, `bash install.sh` sets up
the tools and runs all of it; afterwards `bash scripts/check.sh` runs all of it again and prints a
summary.

## Core level: `pb_core` against the Python model

```
cd test && make -B -f Makefile.core
```

Testbench `tb_core.v` (the core and the IHP SRAM behavioural model), helpers in `pbtb.py`
(reset, host registers, waveform comparison with one constant pipeline offset).

| File | What it checks |
|------|----------------|
| `test_core.py` | UART transmit alone, and three UARTs at once, cycle by cycle against the model |
| `test_random.py` | random multi-thread programs with constant inputs (`PB_RANDOM_CASES=300` for a longer run) |
| `test_inputs.py` | the same programs with input pins that change at random times (`PB_INPUT_CASES`) |
| `test_peers.py` | every protocol scenario in `tools/pbscen.py`, with the peer model reacting to the RTL's pins |
| `test_fifo.py` | RX and TX FIFO behaviour: a full FIFO stalls `push`, order, two threads independent |

## Chip level: the real pins

```
cd test && make -B              # RTL
cd test && make -B GATES=yes    # gate level
```

`test.py` programs the chip over SPI through `ui_in` / `uio_in`: a UART transmitter on thread 0
and a receiver on thread 1 share protocol pin 0, so the receiver hears the transmitter, and the
received byte is read back over SPI. For the gate-level run, first harden the design and copy
`../runs/wokwi/results/final/verilog/gl/tt_um_adiz983.v` to `test/gate_level_netlist.v` (the CI
does this). `sram_model/` holds the IHP behavioural SRAM models, unmodified (Apache-2.0).

## Waveforms

```
gtkwave tb.fst tb.gtkw        # or: surfer tb.fst
```
