# ISA v1

Status: implemented on the model and on the RTL. `tools/pbsim.py` is the
executable reference; if this file and the model disagree, fix one of them and
log it in `decisions.md`.

## Execution model

- Up to 8 thread contexts share one execution pipeline (the RTL parameter `NT`).
  **The chip is built with `NT = 4`**: with 8 the router did not finish inside
  the 6-hour CI limit (see `decisions.md`). Thread numbers 4 to 7 do not exist
  on the chip; the slot table and the host registers must not name them.
- A host-written **slot table** (16 entries) names the thread that issues in each
  cycle (or `None` for an idle slot). A thread may issue **at most once per 4
  consecutive slots**; this is what lets the pipeline run without hazard
  logic. Maximum rate per thread: clock / 4. With 4 threads, one slot each, the
  pipeline is full.
- Each thread has a clock divider `div`: it ticks once every `div` of its slots.
- Each instruction takes one tick, plus `delay` extra ticks. A thread that
  stalls (`wait`, `pull`, a full `push`) retries every tick and applies no delay
  until it completes.
- Instruction memory: 512 x 32 bits in one IHP SRAM macro. Program counter is 9 bits.

## Instruction word (32 bits)

| Bits | Field | Meaning |
|------|-------|---------|
| 31:28 | opcode | see below |
| 27:20 | delay | extra ticks after the instruction completes (0 to 255) |
| 19 | side_en | apply side-set |
| 18:16 | side_val | 3 bits written to pins `side_base ..` (width `side_count`) |
| 15:0 | operand | depends on opcode |

Side-set is applied before the instruction's own pin write, so the
instruction's write wins if they hit the same pin.

## Opcodes

| Op | Name | Operand | Behaviour |
|----|------|---------|-----------|
| 0 | `jmp` | `[15:12]` pin, `[11:9]` cond, `[8:0]` address | cond 0 always, 1 `x--`, 2 `y--`, 3 `pin` high, 4 `!pin` (pin low), 5 `!x` (x is 0), 6 `!y`, 7 `x!=y`. `x--`/`y--` jump if non-zero before decrementing, and always decrement (wraps at 16 bits) |
| 1 | `wait` | `[5]` source, `[4]` polarity, `[3:0]` pin or `[2:0]` IRQ flag | stall until the input pin (bit 5 = 0) or the IRQ flag (bit 5 = 1) equals the polarity. Waiting for an IRQ flag to be 1 clears it when the wait completes |
| 2 | `set` | `[15:13]` dest, `[7:0]` imm | dest 0 pins, 1 pindirs (window `set_count` at `set_base`), 2 x, 3 y (8-bit imm) |
| 3 | `out` | `[15:13]` dest, `[5:0]` count 1..32 | shift `count` bits out of the OSR. dest 0 pins (at `out_base`), 1 x, 2 y, 3 pindirs, 4 null. LSB first by default; with `msb` the OSR is `word_bits` wide and the top bits go first |
| 4 | `pull` | none | load the OSR from the thread's TX FIFO (low `word_bits` bits); stall if empty |
| 5 | `halt` | none | stop the thread |
| 6 | `in` | `[15:13]` source, `[5:0]` count 1..32 | shift `count` bits into the ISR. source 0 input pins (from `in_base`), 1 x, 2 y, 3 null. LSB-first fill by default (the first bit lands in bit 0); with `msb` each new bit enters at the bottom and the ISR shifts left. Either way a finished N-bit word is right-aligned |
| 7 | `push` | none | append the ISR to the thread's RX FIFO and clear it. The RTL stalls while the FIFO is full |
| 8 | `mov` | `[15:13]` dest, `[12:10]` source, `[9:8]` operation | dest: x, y, osr, isr, crc. source: x, y, osr, isr, crc, pins (the input pins from `in_base`), null, status. operation: none, `~` invert, `::` bit reverse. For source crc, invert and reverse stay inside the CRC width. `mov isr` resets the ISR count; `mov osr` is masked to `word_bits`; `mov x`/`y` keep the low 16 bits. `status`: bit 0 = TX FIFO empty, bit 1 = RX FIFO not empty |
| 9 | ALU | `[15:13]` function, `[12]` dest x or y, `[11:10]` source, `[7:0]` imm | function: add, sub, and, or, xor, shl, shr (shift count = source & 15), ld. source: x, y, imm. 16-bit results. Mnemonics: `add x, y`, `or x, 0x81`, `ld y, 5` |
| 10 | `irq` | `[5:4]` function, `[2:0]` flag | function 0 set, 1 clear: `irq set 0`, `irq clear 3` |
| 11 | `crc` | `[15:13]` source, `[5:0]` count 1..8 | feed `count` bits into the thread's CRC register. source: osr (consumed like `out`), x, y, pins, null |

Opcodes 12 to 15 are reserved and illegal (the RTL halts the thread; the model raises).

## CRC unit

Bit-serial LFSR with a programmable polynomial, 1 to 8 bits per `crc`
instruction. Bits go in in the order they shift out of the OSR: bit 0 first, or
bit `count-1` first when `msb` is set.

- `crc_ref = 1`: reflected register, `crc_poly` is the *reflected* polynomial
  (CRC-32: `0xEDB88320`, CRC-16/USB: `0xA001`, CRC-5/USB: `0x14`). Use
  `msb = 0`, `word_bits = 32`.
- `crc_ref = 0`: MSB-first register, `crc_poly` in normal form. Use `msb = 1`,
  `word_bits = 8` (the byte must sit at the top of an 8-bit word).
- `mov crc, ~null` gives the all-ones start value; `mov isr, ~crc` gives the
  final inversion. Both are masked to `crc_width` (1 to 32).

Checked against the catalogue values for `b"123456789"`: CRC-32 `0xCBF43926`,
CRC-16/USB `0xB4C8`, CRC-5/USB `0x19`, CRC-16/GENIBUS `0xD64E`, and against an
independent bit-by-bit implementation of the catalogue definition.

## Per-thread configuration (written by the host)

`pc`, `div`, `set_base`, `out_base`, `side_base`, `in_base`, `set_count`
(bits written by `set pins`/`set pindirs`, 1 to 5, default 5), `side_count`
(bits written by side-set, 1 to 3, default 3), `msb` (shift direction for
`in`/`out`/`crc`), `word_bits` (OSR width for `pull`, default 32), `crc_poly`,
`crc_width` (default 16), `crc_ref`, TX FIFO contents.
Set the counts to the width your protocol needs: a write is a read-modify-write
of a window of `count` pins, so an over-wide `set` erases a neighbouring
thread's pins (the three-UART test, `three_uarts_match_model`, caught this). `x`, `y`, the OSR and the
ISR start at 0.

## Global (host-written) registers

- **Slot table:** which thread issues in each cycle (see the execution model).
- **`od` (open-drain mask, 16 bits):** for a pin with its `od` bit set, writing
  0 pulls the line low and writing 1 releases it (the pad output enable follows
  `dir & ~out`), so I2C needs no direction juggling. Pins with the bit clear are
  push-pull. The model does not drive pads; a testbench resolves the bus (see
  `I2CSlave` in `tools/pbscen.py`).
- **IRQ flags (8 bits, shared by all threads):** `irq set/clear` and `wait ... irq`
  signal between threads. The host can overwrite all eight.
- **FIFO flush:** the only flush is the soft reset (host register 0, bit 1), which clears every
  thread's FIFOs together with the rest of the thread state. After a NACK the I2C master
  program stops, but words still queued would start a new transaction, so the host does a
  soft reset and queues the words again.

## RTL core (`src/pb_*.v`)

`NT` threads share one pipeline and one SRAM port. One instruction can issue per
cycle:

| Cycle | What happens |
|-------|--------------|
| c0 | issue: slot table picks the thread, divider and delay bookkeeping, the thread's `pc` goes to the SRAM address register |
| c1 | the SRAM samples the address |
| c2 | the SRAM output is registered (`ir`) and the thread's state is copied into the execute registers |
| c3 | `pb_exec` decodes `ir` and the thread's state, pins and FIFOs are updated at the end of the cycle |
| c4 | new state and pin values are visible |

A thread is busy from issue until its state update, so a table that visits it
too soon gets a bubble instead of stale state. The spec requires at least 4
slots between visits, and with the c3 commit the RTL needs exactly that (the
model rejects anything tighter). Two register stages (`ir` and the copy of the
thread state) were added to close timing; see "Timing" below.

Against the model, RTL pin changes appear **4 cycles later** (the offset
`test/test_core.py` measures and requires to be constant), and the RTL samples
the input pins 5 cycles after issue, two of them in the input synchroniser (the
model samples them at issue).
Closed-loop peers are therefore checked at protocol level, not cycle by cycle.

| Host register | Contents |
|---------------|----------|
| 0 | bit 0 run, bit 1 soft reset (clears all thread state, FIFOs, pins/dirs and IRQ flags and sets every start address back to 0; keeps the other configuration and the slot table) |
| 1 | `[15:0]` od |
| 2 | slot table entry: `[7:4]` index, `[3:0]` value (bit 3 = idle, `[2:0]` thread). All entries reset to idle |
| 4 | `[7:0]` div (per thread) |
| 5 | `[3:0]` set_base, `[7:4]` out_base, `[11:8]` side_base, `[15:12]` in_base (per thread) |
| 6 | `[2:0]` set_count, `[5:3]` side_count (per thread) |
| 7 | bit 0 msb, `[13:8]` word_bits (per thread) |
| 8 | `[8:0]` start pc (per thread, write only while run = 0) |
| 9 | `[31:0]` crc_poly (per thread) |
| 10 | `[5:0]` crc_width, bit 8 crc_ref (per thread) |
| 11 | `[7:0]` IRQ flags (overwrites all eight) |

Per-thread registers and FIFOs use `thread_sel`. The program is written through
the `prog_*` port while run = 0. FIFOs are 4 words deep; unlike the model,
`push` stalls when the RX FIFO is full.

## Timing (25 MHz)

The flow runs with `CLOCK_PERIOD` 40 ns, matching `clock_hz` 25 MHz in
`info.yaml`. Hardening of commit `6f256ee` (see `flow_log.md`):

| Corner | Worst setup slack | Worst hold slack |
|--------|-------------------|------------------|
| slow (1.08 V, 125 C) | +4.0 ns | +0.61 ns |
| typical (1.20 V, 25 C) | +14.3 ns | +0.28 ns |
| fast (1.32 V, -40 C) | +20.3 ns | +0.10 ns |

24,420 cells (excluding fill and tap), 32.7 % utilisation, 2,578 flip-flops.
The slow-corner margin is about 10 % of the period, and the fast-corner hold
margin is small, so re-run the flow after any RTL change. `decisions.md` records
what it took to get here (thread count, clock period, two register stages, a
setup guard band for the resizer).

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
The 13 protocol input pins go through a two-flop synchroniser before the core.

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

`tools/pbhost.py` builds these frames (a frame is exactly 7 bytes, so it is one SPI transfer
on the RP2350) and has a small driver class for MicroPython; `test/test_host.py` runs its
frames against the RTL.

## Assembler syntax

```
label:
    mnemonic operands [delay] side value   ; comment
```

Numbers accept decimal or `0x` hex. `assemble(src, origin)` and
`python3 tools/pbsim.py prog.asm origin` place a program at a word address, so
several programs share the instruction memory. See `programs/uart_tx.asm`.

## Not implemented yet

1. I2C: repeated START and multi-byte transfers (single-byte read and write exist)
2. NRZI, bit stuffing, a differential pin pair, SE0 and clock recovery (low-speed USB; the CRC unit already covers CRC-5 and CRC-16)
3. Autopush / autopull, so shifting does not cost instruction slots (fast SPI)
4. Per-pin ownership
5. Model: bounded FIFOs (the RTL has depth 4 and stalls `push` when full; the model's FIFOs are unbounded)

## Example programs (checked on the model; all but one check also on the RTL)

Each program has a peer model (the thing on the other end of the wires) or a
direct check in `tools/pbscen.py`. The same scenarios run on the model and on the RTL.

| Program | What it does | Checked against |
|---------|--------------|-----------------|
| `uart_tx.asm` | UART transmit, 8N1 | decoded like a 115200-baud receiver; three copies at once on three pins, one at half the baud rate |
| `uart_rx.asm` | UART receive | two back-to-back frames from a sender at the nominal bit time, start edge off the slot grid |
| `spi_master.asm` | SPI master, mode 0, MSB first | slave model: MOSI bits, 8 clocks, CS_N framing, SCK period, MISO shifted on falling edges |
| `spi_slave.asm` | SPI slave, mode 0, MSB first | a master model that clocks three frames at 156 kHz: bytes received and sent, MISO stable while SCK is high, MISO released while CS_N is high |
| `i2c_master_write.asm` | I2C write: START, address, data, STOP | open-drain slave that ACKs, stretches SCL for 600 cycles, and checks standard-mode timing; a wrong address gets a NACK |
| `i2c_master_read.asm` | I2C read of one byte | the same slave answers a read; the master NACKs the byte and stops; a wrong address gets a NACK |
| `i2c_target.asm` | I2C target at address 0x3A: write (bytes to the RX FIFO), read (bytes from the TX FIFO), repeated START, STOP, no ACK for another address | a master model at 100 kHz: ACK bits, bytes written and read, SDA never changed while SCL is high, SDA released at the end; three scenarios (write, write then read after a repeated START and another write after the STOP, wrong address then write) |
| `onewire_master.asm` | 1-Wire master (a protocol the chip was not designed around): reset, presence detect, command byte, N bytes read; checks the ROM code with the CRC unit set to CRC-8/MAXIM | a device model with the standard-speed timing windows (reset, write 0/1, read), which records any slot the master gets wrong; Read ROM returns the ROM code and a zero CRC, a corrupted CRC byte gives the Dallas CRC of the bytes read, and an empty bus gives 0xFFFFFFFF |
| `ws2812.asm` | WS2812 LED strip driver | pulse decoder: 0 and 1 high times and bit period inside the datasheet windows, two LEDs decoded back to their colours |
| `ps2_rx.asm` | PS/2 receive (device to host) | device model sends two frames at 15.6 kHz; start, data, odd parity and stop are returned |
| `pulse_width.asm` | measures how long a pulse stays high (a small logic analyzer) | three pulses of 100, 777 and 3000 cycles measured within 24 cycles |
| `pulse_train.asm` | plays (high, low) pulse pairs from the FIFO: PWM bursts, servo pulses, IR codes | exact high and period times |
| `crc_bytes.asm` | CRC over N bytes for any algorithm the CRC registers describe | CRC-32, CRC-16/USB, CRC-5/USB and CRC-16/GENIBUS against the catalogue definition; the 9-byte catalogue message runs on the model only (the TX FIFO is 4 deep), the RTL runs a 3-byte message per algorithm against the same reference |
| `alu_demo.asm` | add, sub, and/or/xor, shifts, `mov` with invert and reverse, `jmp x!=y` and `jmp !y` | nine pushed words compared with Python |
| `irq_sync.asm` | two threads hand over through IRQ flag 0 | pin edges: thread 1 follows the signal, thread 0 waits for thread 1 to take it |

On the RTL: `uart_tx` (one copy and three at once) is compared cycle by cycle against
the model in `test/test_core.py`; every other program runs as a scenario in
`test/test_peers.py`, with the same peer models and checks as the model.
