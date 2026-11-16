; PS/2 receive (device to host), 11-bit frames: start, 8 data LSB first, odd
; parity, stop. Clock = input pin 1, data = input pin 0 (in_base = 0).
; The device clocks the bits, so no timing is needed: sample data on every
; falling clock edge. Each frame is pushed to the RX FIFO as one word:
;   bit 0 start (0), bits 8:1 data, bit 9 parity, bit 10 stop (1).
; The host checks start, parity and stop.

again:
    set x, 10               ; 11 bits
bit:
    wait 0, 1               ; clock falls: data is valid
    in  pins, 1
    wait 1, 1               ; clock rises
    jmp x--, bit
    push
    jmp again
