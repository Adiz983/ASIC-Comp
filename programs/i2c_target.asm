; I2C target (slave) at address 0x3A, standard mode (100 kHz), one thread.
; Writes: every byte the master sends goes to the RX FIFO (the address byte does not).
; Reads: the master gets its bytes from the TX FIFO; the host must queue them first.
; Thread config: msb = True, word_bits = 8, set_count = 1 (set only touches pin 0),
; set_base = out_base = in_base = 0. SDA = pin 0, open drain (od mask bit 0 = 1: writing
; 0 pulls the line low, 1 releases it). SCL = input pin 1.
; Handles START, repeated START, STOP and an address that is not ours (no ACK).
; Not handled: clock stretching, 10-bit addresses, a master that reads when the TX FIFO is
; empty (the thread waits in pull).

    set pins, 1             ; release SDA before driving it
    set pindirs, 1          ; pin 0 is driven (open drain)
idle:
    wait 1, 1               ; SCL high ...
    wait 1, 0               ; ... and SDA high: the bus is free
    wait 0, 0               ; SDA falls
    jmp pin 1, start        ; SCL still high: START
    jmp idle                ; SCL was low: SDA was only changing data
start:
    mov isr, null
    set x, 7
abit:
    wait 0, 1               ; SCL low
    wait 1, 1               ; SCL rises
    in  pins, 1             ; sample SDA
    jmp x--, abit           ; address and R/W bit
    mov y, isr
    shr y, 1                ; y = 7-bit address
    set x, 0x3A             ; our address
    jmp x!=y, idle          ; not ours: no ACK, wait for the next START
    wait 0, 1               ; 8th clock ends
    set pins, 0             ; ACK
    mov x, isr
    and x, 1                ; R/W bit: 1 = the master reads
    jmp !x, wr
rd:
    pull                    ; byte for the master
    wait 1, 1               ; ACK clock high
    wait 0, 1               ; ACK clock low
rbyte:
    set x, 7
rbit:
    out pins, 1             ; SDA = next bit while SCL is low
    wait 1, 1               ; SCL high: the master samples
    wait 0, 1               ; SCL low
    jmp x--, rbit
    set pins, 1             ; release SDA for the master's ACK or NACK
    wait 1, 1               ; ACK clock high
    mov x, pins
    and x, 1                ; 0 = ACK, 1 = NACK
    wait 0, 1               ; ACK clock low
    jmp !x, rnext
    jmp idle                ; NACK: the master stops
rnext:
    pull                    ; next byte
    jmp rbyte
wr:
    wait 1, 1               ; ACK clock high
    wait 0, 1               ; ACK clock low
    set pins, 1             ; release SDA
wbyte:
    mov isr, null
    wait 1, 1               ; first bit: SCL rises (a STOP or repeated START looks the same so far)
    mov x, pins
    and x, 1
    mov y, x                ; y = SDA at the rising edge
mon:
    jmp !pin 1, wbit0       ; SCL fell: it was a data bit
    mov x, pins
    and x, 1
    jmp x!=y, moved         ; SDA moved while SCL is high
    jmp mon
wbit0:
    in  y, 1                ; bit 7
    set x, 6
wbit:
    wait 1, 1               ; SCL rises
    in  pins, 1             ; sample SDA
    wait 0, 1               ; SCL falls
    jmp x--, wbit
    set pins, 0             ; ACK
    push                    ; byte to the host
    wait 1, 1               ; ACK clock high
    wait 0, 1               ; ACK clock low
    set pins, 1             ; release SDA
    jmp wbyte
moved:
    jmp !x, start           ; SDA fell: repeated START
    jmp idle                ; SDA rose: STOP
