# ISA v0 (draft)

Status: draft. `tools/pbsim.py` is the executable reference; if this file and
the model disagree, fix one of them and log it in `decisions.md`.

## Execution model

- Up to 8 thread contexts share one execution pipeline.
- A host-written **slot table** names the thread that issues in each cycle
  (or `None` for an idle slot). A thread may issue **at most once per 4
  consecutive slots**; this is what lets the pipeline run without hazard
  logic. Maximum rate per thread: clock / 4.
- Each thread has a clock divider `div`: it ticks once every `div` of its slots.
- Each instruction takes one tick, plus `delay` extra ticks. A thread that
  stalls (`wait`, `pull`) retries every tick and applies no delay until it
  completes.
- Instruction memory: 512 x 32 bits in one IHP SRAM macro. Program counter is 9 bits.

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
| 0 | `jmp` | `[15:12]` pin, `[11:9]` cond, `[8:0]` address | cond 0 always, 1 `x--`, 2 `y--`, 3 `pin` high, 4 `!pin` (pin low). `x--`/`y--` jump if non-zero before decrementing, and always decrement (wraps at 16 bits) |
| 1 | `wait` | `[4]` polarity, `[3:0]` pin | stall until the input pin equals polarity |
| 2 | `set` | `[15:13]` dest, `[7:0]` imm | dest 0 pins, 1 pindirs (5-bit imm, at `set_base`), 2 x, 3 y (8-bit imm) |
| 3 | `out` | `[15:13]` dest, `[5:0]` count 1..32 | shift `count` bits out of the OSR. dest 0 pins (at `out_base`), 1 x, 2 y, 3 pindirs, 4 null. LSB first by default; with `msb` the OSR is `word_bits` wide and the top bits go first |
| 4 | `pull` | none | load the OSR from the thread's TX FIFO (low `word_bits` bits); stall if empty |
| 5 | `halt` | none | stop the thread |
| 6 | `in` | `[15:13]` source, `[5:0]` count 1..32 | shift `count` bits into the ISR. source 0 input pins (from `in_base`), 1 x, 2 y, 3 null. LSB-first fill by default (the first bit lands in bit 0); with `msb` each new bit enters at the bottom and the ISR shifts left. Either way a finished N-bit word is right-aligned |
| 7 | `push` | none | append the ISR to the thread's RX FIFO and clear it |

Opcodes 8 to 15 are reserved and illegal.

## Per-thread configuration (written by the host)

`pc`, `div`, `set_base`, `out_base`, `side_base`, `in_base`, `set_count`
(bits written by `set pins`/`set pindirs`, 1 to 5, default 5), `side_count`
(bits written by side-set, 1 to 3, default 3), `msb` (shift direction for
`in`/`out`), `word_bits` (OSR width for `pull`, default 32), TX FIFO contents.
Set the counts to the width your protocol needs: a write is a read-modify-write
of a window of `count` pins, so an over-wide `set` erases a neighbouring
thread's pins (`test_concurrent_uarts` shows this). `x`, `y`, the OSR and the ISR start at 0.

## Global (host-written) registers

- **Slot table:** which thread issues in each cycle (see the execution model).
- **`od` (open-drain mask, 16 bits):** for a pin with its `od` bit set, writing
  0 pulls the line low and writing 1 releases it (the pad output enable follows
  `dir & ~out`), so I2C needs no direction juggling. Pins with the bit clear are
  push-pull. The model does not drive pads; a testbench resolves the bus (see
  `I2CSlave` in `tools/pbsim.py`).
- **FIFO flush:** the host clears a thread's TX/RX FIFOs. After a NACK the
  I2C program stops, but words still queued would start a new transaction, so
  the host flushes the TX FIFO when it sees a NACK.

## RTL core v0.2 (`src/pb_*.v`)

Up to 8 threads share one pipeline and one SRAM port. A 16-entry slot table
names the thread that issues in each cycle. One instruction can issue per
cycle: c0 issue, c1 the SRAM samples the address, c2 `pb_exec` decodes the
instruction on the macro output and the thread state updates, c3 new pin
values are visible. A thread is busy from issue to state update, so a table
that visits it too soon gets a bubble instead of stale state. The spec still
requires at least 4 slots between visits (the model rejects anything else).
`test/test_core.py` compares RTL and model pin values and spacing, allowing
one constant offset for the pipeline latency.

| Host register | Contents |
|---------------|----------|
| 0 | bit 0 run, bit 1 soft reset (clears all thread state and FIFOs; keeps configuration and the slot table) |
| 1 | `[15:0]` od |
| 2 | slot table entry: `[7:4]` index, `[3:0]` value (bit 3 = idle, `[2:0]` thread). All entries reset to idle |
| 4 | `[7:0]` div (per thread) |
| 5 | `[3:0]` set_base, `[7:4]` out_base, `[11:8]` side_base, `[15:12]` in_base (per thread) |
| 6 | `[2:0]` set_count, `[5:3]` side_count (per thread) |
| 7 | bit 0 msb, `[13:8]` word_bits (per thread) |
| 8 | `[8:0]` start pc (per thread, write only while run = 0) |

Per-thread registers and FIFOs use `thread_sel`. The program is written through
the `prog_*` port while run = 0. FIFOs are 4 words deep; unlike the model,
`push` stalls when the RX FIFO is full.

## Chip pins and host interface (`src/project.v`, `src/pb_host.v`)

| Chip pin | Use |
|----------|-----|
| `ui[0]`, `ui[1]`, `ui[2]` | host SPI: SCK, MOSI, CS_N |
| `uo[7]` | host SPI: MISO |
| `uio[0..7]` | protocol pins 0 to 7: outputs, inputs, and direction (`pindirs`, open-drain via `od`) |
| `uo[0..6]` | protocol output pins 8 to 14 |
| `ui[3..7]` | protocol input pins 8 to 12 |

Protocol output pin `n` is `uio[n]` (n < 8) or `uo[n-8]`; protocol input pin `n`
is `uio[n]` (n < 8) or `ui[n-5]` (8 <= n < 13). Pins 8 to 14 drive their output
regardless of `pindirs`. Output pin 15 and input pins 13 to 15 do not exist.
A protocol that needs separate input and output wires puts the input on pins 8
to 12 (for example SPI MISO: `in_base = 8`) and uses pins 0 to 7 for outputs.

Host SPI: mode 0, MSB first, SCK at most clk / 16. Every frame is 56 clocks
with CS_N low: 16 command bits, 8 dummy clocks, 32 data bits.

| Command bits | Meaning |
|--------------|---------|
| `[15]` | 1 = write, 0 = read |
| `[14:12]` | space: 0 config register, 1 program memory, 2 TX FIFO, 3 RX FIFO, 4 status, 5 ID |
| `[8:0]` | program word address (space 1) |
| `[7:4]` | config register address (space 0) |
| `[2:0]` | thread (all spaces) |

A write takes effect after the 56th clock. Reads return data in the last 32
clocks; reading the RX FIFO pops it after the 56th clock. Status read: bit 0 =
TX FIFO full, bit 1 = RX FIFO empty, for the selected thread. ID read:
`0x50424D31`.

## Assembler syntax

```
label:
    mnemonic operands [delay] side value   ; comment
```

Numbers accept decimal or `0x` hex. `assemble(src, origin)` and
`python3 tools/pbsim.py prog.asm origin` place a program at a word address, so
several programs share the instruction memory. See `programs/uart_tx.asm`.

## Not in v0 yet (planned, in this order)

1. I2C: repeated START and multi-byte transfers (single-byte read and write exist)
2. `mov` and ALU operations
3. IRQ flags for thread-to-thread signalling
4. CRC unit with a programmable polynomial, NRZI, bit-stuffing (low-speed USB)
5. Autopush / autopull, so shifting does not cost instruction slots (fast SPI)
6. Per-pin ownership and a protocol-pin mapping onto the 24 chip pins
7. Model: bounded FIFOs (the RTL has depth 4 and stalls `push` when full; the model's FIFOs are unbounded)

## Example programs (every one is checked on the model and on the RTL)

Each program has a peer model (the thing on the other end of the wires) and checks in
`tools/pbscen.py`. The same scenarios run on the model and on the RTL.

| Program | What it does | Checked against |
|---------|--------------|-----------------|
| `uart_tx.asm` | UART transmit, 8N1 | decoded like a 115200-baud receiver; three copies at once on three pins, one at half the baud rate |
| `uart_rx.asm` | UART receive | two back-to-back frames from a sender at the nominal bit time, start edge off the slot grid |
| `spi_master.asm` | SPI master, mode 0, MSB first | slave model: MOSI bits, 8 clocks, CS_N framing, SCK period, MISO shifted on falling edges |
| `i2c_master_write.asm` | I2C write: START, address, data, STOP | open-drain slave that ACKs, stretches SCL for 600 cycles, and checks standard-mode timing; a wrong address gets a NACK |
| `i2c_master_read.asm` | I2C read of one byte | the same slave answers a read; the master NACKs the byte and stops; a wrong address gets a NACK |
| `ws2812.asm` | WS2812 LED strip driver | pulse decoder: 0 and 1 high times and bit period inside the datasheet windows, two LEDs decoded back to their colours |
| `ps2_rx.asm` | PS/2 receive (device to host) | device model sends two frames at 15.6 kHz; start, data, odd parity and stop are returned |
| `pulse_width.asm` | measures how long a pulse stays high (a small logic analyzer) | three pulses of 100, 777 and 3000 cycles measured within 24 cycles |
| `pulse_train.asm` | plays (high, low) pulse pairs from the FIFO: PWM bursts, servo pulses, IR codes | exact high and period times |

On the RTL: `uart_tx` (one copy and three at once) is compared cycle by cycle against
the model in `test/test_core.py`; every other program runs as a scenario in
`test/test_peers.py`, with the same peer models and checks as the model.

## Open items

- The model treats the 16 output pins and 16 input pins as separate abstract
  vectors; the chip maps them onto its pins as described above.
- Real pin timing adds a fixed pipeline latency to every edge. The RTL step
  measures it and this file records it.
- The model does not yet insert bubbles when the slot table breaks the
  4-slot rule; it rejects the table instead.
