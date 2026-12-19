# How this design differs from the RP2040 PIO and the TI PRU

The challenge text asks what we would do differently from the RP2040 PIO. This page is the answer, and
it lists where the PIO is simply better. The PIO and PRU figures are from memory of their datasheets:
check them against the datasheets before quoting them in the final write-up.

| | RP2040 PIO (per block) | TI PRU (AM335x) | This chip |
|---|---|---|---|
| Execution units | 4 state machines, each with its own program counter, all fetching from one 32-word memory | 2 cores | 4 threads on **one** pipeline, fetching from one **512 x 32-bit** SRAM |
| Who gets a cycle | every state machine runs every clock | each core runs every clock | a host-written 16-entry **slot table**: a thread issues at most once in four clocks, so timing is exact by construction |
| Instruction | 16 bits: 5 bits shared between delay and side-set | 32-bit RISC | 32 bits: **8-bit delay, 3-bit side-set and a branch** in every instruction |
| Arithmetic | none beyond `X--`, `mov` with invert and reverse | full ALU | 16-bit ALU (add, sub, and, or, xor, shifts), `mov` with invert and bit reverse |
| CRC | none | none | **programmable-polynomial CRC unit** (width 1 to 32, either bit order): CRC-32, CRC-16, CRC-5, CRC-8 checked against the catalogue |
| Pin ownership | one global pin mapping per state machine | direct register access | per-thread **windows** (`set`, `out`, side-set, `in` bases and counts), so threads share the pin vector safely |
| Open drain | emulated by switching pin directions | n/a | a per-pin **open-drain mask**: writing 0 pulls low, 1 releases; `wait` and `jmp pin` follow the real pad (I2C clock stretching works) |
| Thread-to-thread signalling | IRQ flags | shared memory | 8 IRQ flags, `wait` on a flag clears it |
| Clock division | 16.8 fractional per state machine | none | integer per thread (`div`) plus the 8-bit delay field |
| Autopush / autopull | yes | n/a | **no** (listed as not implemented): shifting costs instruction slots |
| FIFOs | 4 + 4 words, joinable to 8 | n/a | 4 + 4 words per thread, not joinable |
| Speed | 125 MHz system clock, one instruction per clock per state machine | 200 MHz | 25 MHz, one instruction per four clocks per thread |

## What we would argue is different

- **Determinism is structural.** A slot table, not an arbiter, decides who issues. A program's timing is its
  instruction count plus its delay fields, with no stalls from other threads, so the 1-Wire master can hit a
  63 us slot without a timer.
- **One program image serves many protocols.** 512 words hold several protocol programs at once (the repo
  has 19), against the PIO's 32. Programs are parameterised (`tools/pbasm.py`: clock, baud, SPI mode, I2C
  speed), so the same source is retimed instead of rewritten.
- **The CRC unit and the ALU** let the chip check a protocol (1-Wire ROM CRC, USB CRC-5/16, Ethernet
  CRC-32), not only generate waveforms.
- **The verification story:** an executable specification, constrained-random programs compared cycle by
  cycle with the RTL, protocol peer models with timing checks, mutation testing and formal properties.

## Where the PIO is better, and what that costs us

- **Raw speed.** At 25 MHz and one issue per four clocks, an SPI slave tops out near 1 MHz and the master at
  625 kHz. Low-speed USB (about 4 ticks per bit) is borderline and 10 Mbit Ethernet is out of reach.
- **Autopush/autopull** would remove most of the instruction slots a fast SPI or UART spends on shifting.
  It is the first hardware feature we would add, but it touches the timing-critical execute stage.
- **Fractional dividers** would let one program hit baud rates exactly; we use the delay field instead,
  and the error is below 0.5 % at the rates we tested (see `design/extensions.md`).
