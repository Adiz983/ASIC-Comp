# ISA v0

Status: v0, implemented in RTL (`src/pb_*.v`). `tools/pbsim.py` is the executable
reference and the RTL is checked against it cycle for cycle (see
`design/verification.md`). If this file and the model disagree, fix one of them and
log it in `decisions.md`. The host registers are in `host_interface.md`.

## Execution model

- Up to 8 thread contexts share one execution pipeline.
- A host-written **slot table** names the thread that issues in each cycle
  (or `None` for an idle slot). A thread may issue **at most once per 4
  consecutive slots**; this is what lets the pipeline run without hazard
  logic. Maximum rate per thread: clock / 4. If the slot table breaks the rule,
  the hardware inserts a **bubble**: the slot is wasted and the thread does not
  advance (not even its divider), so the thread behaves exactly as if the table
  obeyed the rule. Only the thread's own grants count, so different threads can
  take consecutive slots.
- Each thread has a clock divider `div`: it ticks once every `div` of its slots.
- Each instruction takes one tick, plus `delay` extra ticks. A thread that
  stalls (`wait`, `pull`) retries every tick and applies no delay until it
  completes.
- Instruction memory: 512 x 32 bits in one IHP SRAM macro. Program counter is 9 bits
  and wraps. A fetch at or beyond `PROG_LEN` executes as `halt`, because the SRAM
  powers up with arbitrary contents; `PROG_LEN` resets to 0.
- Pipeline: slot, SRAM address, SRAM data, execute (3 cycles from slot to execute).
  Pins change when the instruction executes.

## Instruction word (32 bits)

| Bits | Field | Meaning |
|------|-------|---------|
| 31:28 | opcode | see below |
| 27:20 | delay | extra ticks after the instruction completes (0 to 255) |
| 19 | side_en | apply side-set |
| 18:16 | side_val | 3 bits written to pins `side_base+2 .. side_base` |
| 15:0 | operand | depends on opcode |

Side-set is applied before the instruction's own pin write, so the
instruction's write wins if they hit the same pin.

## Opcodes

| Op | Name | Operand | Behaviour |
|----|------|---------|-----------|
| 0 | `jmp` | `[15:12]` pin, `[11:9]` cond, `[8:0]` address | cond 0 always, 1 `x--`, 2 `y--`, 3 `pin` high, 4 `!pin` (pin low); 5 to 7 are reserved and behave like `!pin`. `x--`/`y--` jump if non-zero before decrementing, and always decrement (wraps at 16 bits). The pin number is absolute (0..15), not relative to `in_base` |
| 1 | `wait` | `[4]` polarity, `[3:0]` pin | stall until the input pin equals polarity. The pin number is absolute (0..15), not relative to `in_base` |
| 2 | `set` | `[15:13]` dest, `[7:0]` imm | dest 0 pins, 1 pindirs (5-bit imm, at `set_base`), 2 x, 3 y (8-bit imm) |
| 3 | `out` | `[15:13]` dest, `[5:0]` count 1..32 | shift `count` bits out of the OSR. dest 0 pins (at `out_base`), 1 x, 2 y, 3 pindirs, 4 null. LSB first by default; with `msb` the OSR is `word_bits` wide and the top bits go first |
| 4 | `pull` | none | load the OSR from the thread's TX FIFO (low `word_bits` bits); stall if empty. The FIFO is 4 words deep |
| 5 | `halt` | none | stop the thread |
| 6 | `in` | `[15:13]` source, `[5:0]` count 1..32 | shift `count` bits into the ISR. source 0 input pins (from `in_base`), 1 x, 2 y, 3 null. LSB-first fill by default (the first bit lands in bit 0); with `msb` each new bit enters at the bottom and the ISR shifts left. Either way a finished N-bit word is right-aligned |
| 7 | `push` | none | append the ISR to the thread's RX FIFO and clear it; stall while the FIFO (4 words) is full, so a slow host back-pressures the thread |

Opcodes 8 to 15 are reserved and illegal: the thread halts.

A stalled instruction (`wait`, `pull`, `push`) still applies its side-set on every
attempt and leaves everything else unchanged.

## Per-thread configuration (written by the host)

`pc`, `div`, `set_base`, `out_base`, `side_base`, `in_base`, `msb` (shift
direction for `in`/`out`), `word_bits` (OSR width for `pull`, default 32),
TX FIFO contents. `x`, `y`, the OSR and the ISR start at 0.

## Global (host-written) registers

- **Slot table:** which thread issues in each cycle (see the execution model).
- **`od` (open-drain mask, 16 bits):** for a pin with its `od` bit set, writing
  0 pulls the line low and writing 1 releases it (the pad output enable follows
  `dir & ~out`), so I2C needs no direction juggling. Pins with the bit clear are
  push-pull. The model does not drive pads; a testbench resolves the bus (see
  `I2CSlave` in `tools/pbsim.py`).
- **FIFO flush:** the host can clear a thread's TX/RX FIFOs. Do not rely on this to
  recover from an I2C NACK: the thread goes straight back to `pull`, so a queued
  word starts a new transaction before the host can flush. Queue the address word
  only, and push data after an ACK (see `host_interface.md`).

## Pins and timing

- The 16 protocol pins are P0..P15. P0..P7 are bidirectional pads, P8..P12 are
  inputs, P8..P14 are outputs (directions are ignored there), and P13..P15 read as 0.
  Open drain applies to P0..P7 only. `in`/`wait`/`jmp pin` see inputs through a
  2-flop synchroniser.
- Measured with `test_latency` (RTL, 25 MHz): taking the cycle at which the
  `run=1` host write completes (CS_N rising) as the start, a pin write executed in
  the model's cycle `t` appears on the pads at start + `t` + 9, and an instruction
  whose model cycle is `t` sees the pad value from start + `t` + 5. The random
  differential test requires both numbers to hold exactly.

## Assembler syntax

```
label:
    mnemonic operands [delay] side value   ; comment
```

Numbers accept decimal or `0x` hex. See `programs/uart_tx.asm`.

## Not in v0 yet (planned, in this order)

1. I2C read (master receives, drives ACK/NACK) and repeated START
2. `mov` and ALU operations
3. IRQ flags for thread-to-thread signalling
4. CRC unit with a programmable polynomial, NRZI, bit-stuffing (low-speed USB)
5. Autopush / autopull, so shifting does not cost instruction slots (fast SPI)
6. Per-pin ownership (the pin mapping onto the 24 chip pins is done, see above)

## Example programs (all checked in `tools/pbsim.py`)

| Program | Checked against |
|---------|-----------------|
| `uart_tx.asm` | decoded like a 115200-baud receiver at the nominal bit time |
| `uart_rx.asm` | two back-to-back frames from a sender at the nominal bit time, start edge off the slot grid |
| `spi_master.asm` | mode 0 slave model: MOSI bits, 8 clocks, CS_N framing, SCK period, MISO shifted on falling edges |
| `i2c_master_write.asm` | open-drain slave model that ACKs its address and stretches SCL for 600 cycles; checks the data byte, ACK bits, one START and one STOP, SCL low >= 4.7 us, SCL high >= 4.0 us, START hold and STOP setup >= 4.0 us at 25 MHz; a wrong address gets a NACK |

## Open items

- Timing closure at 25 MHz (SRAM clock-to-output into the instruction register) is
  not yet confirmed: it needs the Tiny Tapeout hardening flow.
- The model and RTL are not yet formally compared; the random differential test
  samples the space but does not prove equivalence.
- Gate-level simulation of the test suite has not been run.
- Autopush/autopull, I2C read and repeated START, `mov`/ALU, IRQs, CRC/NRZI/bit
  stuffing (see the list above).
