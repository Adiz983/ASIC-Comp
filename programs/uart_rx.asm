; UART RX, 8N1, LSB first. Thread 0, RX on input pin 0 (in_base = 0).
; One bit = 54 thread ticks (see uart_tx.asm). Samples in the middle of each
; bit and pushes the byte to the thread's RX FIFO for the host.
; Tick budget: the wait completes at T0 (start edge seen); the first sample is
; at T0 + 81 = 54 + 27, the middle of data bit 0.

again:
    wait 0, 0               ; wait for the start bit (line low)
    set x, 7 [79]           ; 1 + 80 ticks later we are mid data bit 0
bit:
    in pins, 1 [52]         ; sample (LSB first fill); next sample 54 ticks on
    jmp x--, bit
    push                    ; mid stop bit; byte is right-aligned
    jmp again
