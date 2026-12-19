; SPI master, any of the four modes, MSB first, 8-bit words. One source for all modes:
;   python3 tools/pbasm.py programs/spi_master_modes.asm -D CPOL=1 -D CPHA=0
;   CPOL   clock level when idle (0 or 1)
;   CPHA   0: the master samples MISO on the first (leading) clock edge, MOSI is ready before it
;          1: MOSI changes on the leading edge and MISO is sampled on the second (trailing) edge
;   HALF   ticks per half clock period (default 5: 40 cycles = 625 kHz at 25 MHz; minimum 3)
; Thread config: msb = True, word_bits = 8, out_base = 0 (MOSI = pin 0), side_base = 1
; (side bit 0 = SCK = pin 1, side bit 1 = CS_N = pin 2), in_base = 0 (MISO = input pin 0).
; The host queues the bytes to send; the byte received is pushed to the RX FIFO.

.equ CPOL 0
.equ CPHA 0
.equ HALF 5
.assert CPOL <= 1 and CPHA <= 1
.assert HALF >= 3 and HALF <= 200
.equ IDLE CPOL
.equ ACT 1 - CPOL
.equ CSHI 2 | CPOL

    set pins, {4 | (CPOL << 1)}  ; CS_N high, SCK at its idle level, before any pin is driven
    set pindirs, 7          ; MOSI, SCK, CS_N are outputs
again:
    pull        side {CSHI} ; CS_N high; wait for a byte
    set x, 7    side {IDLE} [{HALF - 1}]  ; CS_N low, one half period of setup
bit:
.if CPHA == 0
    out pins, 1 side {IDLE} [{HALF - 1}]  ; MOSI valid for a half period before the leading edge
    in  pins, 1 side {ACT} [{HALF - 2}]   ; leading edge: sample MISO
    jmp x--, bit side {ACT}               ; trailing edge comes with the next instruction
.else
    out pins, 1 side {ACT} [{HALF - 1}]   ; leading edge: MOSI changes
    in  pins, 1 side {IDLE} [{HALF - 2}]  ; trailing edge: sample MISO
    jmp x--, bit side {IDLE}
.endif
    push        side {IDLE} [{HALF - 1}]  ; clock idle, keep CS_N low a moment
    jmp again   side {IDLE}
