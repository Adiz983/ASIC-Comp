; I2C master, read one byte: START, address+R, data byte, NACK, STOP.
; Host queues one word: (address << 1) | 1. The thread pushes the address ACK
; bit (0 = ACK, 1 = NACK) and then the received byte (only after an ACK).
; Same timing, pins and thread configuration as i2c_master_write.asm:
; open-drain on pins 0 and 1, msb = True, word_bits = 8, side_base = 1, in_base = 0.
; SCL always falls one tick before SDA changes.

    set pins, 3             ; SDA and SCL released before they are driven
    set pindirs, 3
again:
    pull        side 1      ; address + R; SCL idle high
    set pins, 2 [31]        ; START
    set x, 7    side 0      ; SCL falls
abit:
    out pins, 1 side 0 [28]
    wait 1, 1   side 1 [32]
    jmp x--, abit side 0
    set pins, 1 side 0 [28] ; release SDA for the ACK bit
    wait 1, 1   side 1 [15]
    in  pins, 1 side 1 [7]
    jmp pin 0, nack side 1 [7]  ; SDA high = NACK
    push        side 0 [3]  ; report ACK
    set x, 7    side 0
rbit:
    set y, 0    side 0 [28] ; SCL low, the slave drives SDA
    wait 1, 1   side 1 [15] ; SCL high (waits if the slave stretches)
    in  pins, 1 side 1 [15] ; sample SDA
    jmp x--, rbit side 0    ; SCL falls
    set y, 0    side 0 [28] ; 9th clock: SDA released = NACK, we want one byte only
    wait 1, 1   side 1 [32]
    push        side 0 [3]  ; report the byte
stop:
    set pins, 0 side 0 [28] ; SDA low while SCL is low
    wait 1, 1   side 1 [25]
    set pins, 3 [31]        ; SDA rises while SCL is high: STOP
    jmp again
nack:
    push        side 0 [3]
    jmp stop    side 0
