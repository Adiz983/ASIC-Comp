# Host interface

The chip is controlled by a host (on the Tiny Tapeout demo board, the RP2350) over
a 4-wire SPI port. Everything the host can do is a 32-bit register read or write.
`tools/pbhost.py` is the host-side driver (plain Python, no dependencies, also
runs on MicroPython); `test/test.py` drives the chip through exactly the same frames.
The RTL is `src/pb_host.v` (SPI to register bus) and `src/pb_core.v` (registers).

## Pins

| Pin | Function |
|-----|----------|
| `ui[0]` | host SCK (SPI mode 0) |
| `ui[1]` | host MOSI |
| `ui[2]` | host CS_N |
| `uo[7]` | host MISO (0 except during the data phase of a read) |
| `uio[0..7]` | protocol pins P0..P7, bidirectional (`uio_oe` follows pin direction and the open-drain mask) |
| `ui[3..7]` | protocol inputs P8..P12 |
| `uo[0..6]` | protocol outputs P8..P14 (always driven; pindirs are ignored there) |

Protocol input pins pass through a 2-flop synchroniser. P13..P15 read as 0; P15
does not exist on a pad.

## Transaction

One transaction is exactly 48 SCK clocks with CS_N low, MSB first:

| Clocks | Content |
|--------|---------|
| 0..7 | command: bit 7 = 1 for a write, bits 6..0 = register address |
| 8..15 | turnaround, ignored (gives a read time to complete) |
| 16..47 | 32 data bits: written by the host, or returned on MISO for a read |

- A **write** takes effect when CS_N rises, and only after exactly 48 clocks. A
  shorter or longer transaction is ignored.
- A **read** happens when the command byte completes. Side effects (popping an RX
  FIFO) happen then too.
- SCK must be slower than clk/6 for writes and clk/10 for reads, because the pins
  go through the synchroniser. The tests run at exactly those limits; use SCK <=
  clk/12 (about 2 MHz at 25 MHz) in practice.
- Unknown addresses read 0 and ignore writes.

## Global registers

| Addr | Name | Bits | Description |
|------|------|------|-------------|
| 0x00 | `CTRL` | 0 | `run`: the slot machine issues instructions only while 1. Stopping it does not stop instructions already in the 3-stage pipeline |
| 0x01 | `SLOT_LEN` | 3:0 | slot table length minus 1 |
| 0x02 | `SLOT_LO` | 31:0 | slot entries 0..7 |
| 0x03 | `SLOT_HI` | 31:0 | slot entries 8..15. An entry is 4 bits at `4*i`: bit 3 valid, bits 2:0 thread. Invalid = idle slot |
| 0x04 | `OD` | 15:0 | open-drain mask. A set bit makes the pin pull low when `dir=1 & out=0` and release otherwise (only P0..P7 reach pads) |
| 0x05 | `PROG_ADDR` | 8:0 | address for `PROG_DATA`; increments after each access |
| 0x06 | `PROG_DATA` | 31:0 | program memory word at `PROG_ADDR`. Reads and writes are ignored while `run=1` |
| 0x07 | `STATUS` | read | bits 7:0 thread running, 15:8 RX FIFO not empty, 23:16 TX FIFO full |
| 0x08 | `PIN_OUT` | read | pin output register (P0..P15) |
| 0x09 | `PIN_DIR` | read | pin direction register |
| 0x0A | `PIN_IN` | read | synchronised input pins |
| 0x0B | `CHIP_ID` | read | `0x50420001` |
| 0x0C | `PROG_LEN` | 9:0 | program length in words. Fetches at or beyond it execute as `halt`. **Resets to 0**, so nothing runs until the host sets it (`load_program` does) |

The instruction SRAM powers up with arbitrary contents and the design loses all
state when it is deselected, so the host must reload the program, `PROG_LEN`, the
slot table and the thread registers after every reset or reselect.

## Per-thread registers

Thread `t` (0..7) lives at `0x10 + 8*t + r`.

| r | Name | Description |
|---|------|-------------|
| 0 | `T_CTRL` | write: bit 0 run (1 = run, 0 = halt; any write sets it), bit 1 clear x/y/OSR/ISR/delay/divider, bit 2 flush TX FIFO, bit 3 flush RX FIFO. read: bit 0 running, bits 3:1 TX FIFO count, bits 6:4 RX FIFO count |
| 1 | `T_PC` | program counter (9 bits), read/write |
| 2 | `T_DIV` | clock divider (16 bits, reset 1): the thread ticks once every `DIV` of its slots |
| 3 | `T_PINCFG` | `[3:0]` set_base, `[7:4]` out_base, `[11:8]` side_base, `[15:12]` in_base |
| 4 | `T_MODE` | bit 0 `msb` (shift direction), bits 6:1 `word_bits` (reset 32) |
| 5 | `T_TXF` | write pushes a word into the TX FIFO (4 deep; ignored if full) |
| 6 | `T_RXF` | read pops the RX FIFO (4 deep); returns 0 if empty |
| 7 | `T_XY` | read only: `{y[15:0], x[15:0]}` |

All threads are halted after reset.

## Typical sequence

```python
chip = PBHost(xfer)
chip.check_id()
chip.load_program(words)                       # also sets PROG_LEN
chip.config_thread(0, pc=0, set_base=0, out_base=0)
chip.tx_push(0, 0x41)
chip.set_slots([0, None, None, None])
chip.start_thread(0)
chip.run()                                     # all started threads begin together
...
chip.rx_drain(1)                               # read what a receiving thread pushed
```

`run()` is last so that every thread starts in the same cycle.

## Caveat for protocol programs: words queued behind a failed transaction

A thread that finishes a transaction goes straight back to `pull`. If the host has
already queued more words, they start a new transaction at once. The I2C write
program therefore cannot be "flushed after a NACK" reliably (the next transaction
has begun before a host SPI write can land). Queue only the address word, read the
ACK from the RX FIFO, and push the data words after an ACK.
