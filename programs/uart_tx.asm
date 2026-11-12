; UART TX, 8N1, LSB first. Thread 0, TX on pin 0 (set_base = out_base = 0).
; Host pushes bytes into the thread's TX FIFO.
; One bit = 54 thread ticks: 115200 baud at 25 MHz with the thread issuing
; every 4th cycle (4 cycles x 54 = 216, nominal 217.01, error 0.5 %).
; Each instruction takes 1 tick plus its [delay], so the loop below is
; out (1+52) + jmp (1) = 54 ticks.

    set pins, 1             ; idle high first, so the line never glitches low
    set pindirs, 1          ; then drive pin 0
again:
    pull                    ; wait for a byte
    set pins, 0 [52]        ; start bit (53 ticks) + set x (1 tick)
    set x, 7
bit:
    out pins, 1 [52]        ; data bit
    jmp x--, bit            ; 8 bits total
    set pins, 1 [52]        ; stop bit (53 ticks) + jmp (1 tick)
    jmp again
