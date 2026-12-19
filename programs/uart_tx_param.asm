; UART TX for any clock, baud rate and frame format. Assemble with tools/pbasm.py:
;   python3 tools/pbasm.py programs/uart_tx_param.asm -D CLK_HZ=24000000 -D BAUD=9600 -D DIV=4 -D PARITY=2
; Parameters (defaults in the .equ lines; -D overrides):
;   CLK_HZ    chip clock (25 MHz default). The demo board's RP2350 generates it, so check what it gives.
;   BAUD      baud rate
;   DIV       the thread's clock divider (host register 4); 1 tick = 4 * DIV cycles. A bit must fit in
;             256 ticks per delay field, so slow baud rates need DIV > 1 (9600 baud at 25 MHz: DIV = 4)
;   DATABITS  5 to 8 data bits, LSB first
;   PARITY    0 none, 1 odd, 2 even
;   STOPBITS  1 or 2
; Thread config: out_base = set_base = 0 (TX = pin 0), set_count = 1, div = DIV, word_bits = 32, msb = False.
; The host sends the data right-aligned in the word (upper bits zero).
; One bit takes BITT ticks = BITT * 4 * DIV cycles; the error against the nominal baud rate is printed
; by `python3 tools/pbscen_ext.py`.

.equ BAUD 115200
.equ DATABITS 8
.equ PARITY 0
.equ STOPBITS 1
.equ BITT baud_ticks(BAUD)
.assert BITT >= 4
.assert BITT - 2 <= 255
.assert DATABITS >= 5 and DATABITS <= 8
.assert PARITY >= 0 and PARITY <= 2
.assert STOPBITS >= 1 and STOPBITS <= 2

    set pins, 1             ; idle high first, so the line never glitches low
    set pindirs, 1          ; then drive pin 0
again:
    pull                    ; wait for a byte
.if PARITY
    mov x, osr              ; parity bit = xor of the data bits (fold 8 bits down to 1)
    and x, {(1 << DATABITS) - 1}
    mov y, x
    shr y, 4
    xor x, y
    mov y, x
    shr y, 2
    xor x, y
    mov y, x
    shr y, 1
    xor x, y
    and x, 1                ; x = xor of the data bits = the even-parity bit
.if PARITY == 1
    xor x, 1                ; odd parity
.endif
    mov y, x
    shl y, {DATABITS}       ; the parity bit goes right after the data bits
    mov x, osr
    and x, {(1 << DATABITS) - 1}
    or  x, y
    mov osr, x              ; osr = data | parity << DATABITS
.endif
    set pins, 0 [{BITT - 2}]  ; start bit (BITT - 1 ticks) + set x (1 tick)
    set x, {DATABITS + (1 if PARITY else 0) - 1}
bit:
    out pins, 1 [{BITT - 2}]  ; data and parity bits
    jmp x--, bit
.if STOPBITS == 2
    set pins, 1 [{BITT - 1}]  ; first stop bit
    set pins, 1 [{BITT - 2}]  ; second stop bit (BITT - 1) + jmp (1)
.else
    set pins, 1 [{BITT - 2}]  ; stop bit (BITT - 1 ticks) + jmp (1 tick)
.endif
    jmp again
