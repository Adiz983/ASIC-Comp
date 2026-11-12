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
| 3 | `out` | `[15:13]` dest, `[5:0]` count 1..32 | shift `count` bits out of the OSR (LSB first). dest 0 pins, 1 x, 2 y, 3 pindirs, 4 null |
| 4 | `pull` | none | load the OSR from the thread's TX FIFO; stall if empty |
| 5 | `halt` | none | stop the thread |

Opcodes 6 to 15 are reserved and illegal.

## Per-thread configuration (written by the host)

`pc`, `div`, `set_base`, `out_base`, `side_base`, TX FIFO contents. `x`, `y`
and the OSR start at 0.

## Assembler syntax

```
label:
    mnemonic operands [delay] side value   ; comment
```

Numbers accept decimal or `0x` hex. See `programs/uart_tx.asm`.

## Not in v0 yet (planned, in this order)

1. `in` / `push` and an RX FIFO (UART RX, SPI MISO)
2. `mov` and ALU operations
3. IRQ flags for thread-to-thread signalling
4. CRC unit with a programmable polynomial, NRZI, bit-stuffing (low-speed USB)
5. Autopush / autopull, so shifting does not cost instruction slots (fast SPI)
6. Per-pin ownership and a protocol-pin mapping onto the 24 chip pins

## Open items

- The model treats the 16 output pins and 16 input pins as separate abstract
  vectors. The mapping onto `ui`/`uo`/`uio` (and the 4 host-port pins) is
  decided in the RTL step.
- Real pin timing adds a fixed pipeline latency to every edge. The RTL step
  measures it and this file records it.
- The model does not yet insert bubbles when the slot table breaks the
  4-slot rule; it rejects the table instead.
