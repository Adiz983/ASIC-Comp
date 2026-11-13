; I2C master, write transaction: START, address+W, data byte, STOP.
; ~100 kHz SCL at 25 MHz with the thread issuing every 4th cycle (1 tick =
; 160 ns): SCL low 30 ticks (4.8 us), high >= 34 ticks (5.4 us).
; Host queues two words: (address << 1) and the data byte. After each byte the
; thread pushes the ACK bit (0 = ACK, 1 = NACK) to the RX FIFO; a NACK ends the
; transfer with a STOP. Words still queued after a NACK start a new transaction,
; so the host flushes the TX FIFO when it sees a NACK.
;
; Needs open-drain on pins 0 and 1 (od mask = 0b11): writing 0 pulls the line
; low, writing 1 releases it and the pull-up takes it high.
; Thread config: msb = True, word_bits = 8, out_base = 0 (SDA = pin 0),
; side_base = 1 (side bit 0 = SCL = pin 1), in_base = 0 (SDA readback).
;
; SCL always falls one tick before SDA changes: a SDA edge while SCL is high
; would look like a START or STOP.

    set pins, 3             ; SDA and SCL released before they are driven
    set pindirs, 3
again:
    pull        side 1      ; byte 0 = address + W; SCL idle high
    set pins, 2 [31]        ; START: SDA falls while SCL is high, held 32 ticks
    set y, 1                ; two bytes
byte:
    set x, 7    side 0      ; SCL falls
bit:
    out pins, 1 side 0 [28] ; SDA = next bit while SCL is low
    wait 1, 1   side 1 [32] ; release SCL, wait out any clock stretching, then high
    jmp x--, bit side 0     ; SCL falls
    set pins, 1 side 0 [28] ; release SDA for the ACK bit
    wait 1, 1   side 1 [15] ; SCL high (waits if the slave stretches)
    in  pins, 1 side 1 [7]  ; sample ACK
    jmp pin 0, nack side 1 [7]  ; SDA high = NACK
    push        side 0 [3]  ; SCL falls, report ACK, let the slave release SDA
    jmp y--, next
stop:
    set pins, 0 side 0 [28] ; SDA low while SCL is low
    wait 1, 1   side 1 [25] ; SCL high, stop setup >= 4 us
    set pins, 3 [31]        ; SDA rises while SCL is high: STOP, then bus free time
    jmp again
next:
    pull        side 0      ; byte 1 = data
    jmp byte    side 0
nack:
    push        side 0 [3]
    jmp stop    side 0
