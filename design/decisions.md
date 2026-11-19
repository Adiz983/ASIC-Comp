# Decisions

Newest last. Each entry says what was chosen, why, and what it costs.

## 2026-11-18, RTL v0

- **8 threads.** Matches the ISA draft and `info.yaml`. Each thread costs about 180
  flops of state plus two 4-word FIFOs (256 flops); the FIFOs are half of all
  flip-flops. Dropping the FIFOs to 2 words would save about 1,000 flops if area gets
  tight.
- **Bubble insertion for the 4-slot rule.** A thread granted twice within 4 slots
  wastes the extra slot and does not advance. Chosen over silently dropping a grant
  (which would still advance the divider) because the thread then behaves exactly as
  if the table obeyed the rule. Cost: three 3-bit comparators and a 3-entry grant history.
- **25 MHz target.** Matches `clock_hz` in `info.yaml` and the cycle counts in the
  example programs (115200 baud = 216 cycles). `src/config.json` `CLOCK_PERIOD` was 20
  ns and is now 40 ns. Tiny Tapeout confirmed 60 MHz is fine on the board, so there is
  headroom if timing closes, but the programs would need retuning.
- **`PROG_LEN` register, reset to 0.** The SRAM powers up with arbitrary contents, so
  an unwritten word must never be executed. Fetches at or beyond `PROG_LEN` are
  forced to `halt`. This matches the model, which pads memory with `halt`. Cost: one
  10-bit register and comparator. Found by the random differential test.
- **RX and TX FIFOs are 4 words deep**; `push` stalls when the RX FIFO is full, so a
  slow host back-pressures the thread instead of losing data.
- **Illegal opcodes (8 to 15) halt the thread**, and `jmp` conditions 5 to 7 behave
  like `!pin`. Both are the model's existing behaviour and are now documented.
- **`wait` and `jmp pin` use absolute pin numbers**; only `in pins` is relative to
  `in_base`. This was already how the model worked; it is now stated in the ISA.
- **MISO for the SPI master example goes on ui[3] (P8) with `in_base = 8`**, because
  P0 (the MOSI output) is a bidirectional pad.
- **Host SPI frame is a fixed 48 clocks**, and a write takes effect only after
  exactly 48 clocks. Cheap to implement and makes cut-short or noisy frames harmless.
- **I2C NACK handling is a host-protocol rule, not a flush.** See `host_interface.md`.
