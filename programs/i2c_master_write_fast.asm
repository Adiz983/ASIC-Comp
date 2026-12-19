; I2C master write, standard and fast mode: START, address+W, data byte, STOP. Same host interface
; and thread configuration as i2c_master_write.asm (open drain on pins 0 and 1, msb = True,
; word_bits = 8, side_base = 1, in_base = 0). Times are computed from the clock, in ticks:
;   python3 tools/pbasm.py programs/i2c_master_write_fast.asm              400 kHz class at 25 MHz
;   python3 tools/pbasm.py programs/i2c_master_write_fast.asm -D FAST=0    100 kHz class
; Fast mode (400 kHz) needs: SCL low >= 1.3 us, high >= 0.6 us, period >= 2.5 us, START hold >= 0.6 us,
; STOP setup >= 0.6 us, bus free >= 1.3 us. Standard mode: 4.7, 4.0, 10, 4.0, 4.0, 4.7 us.
; The numbers below keep ~8 % margin on every minimum at 25 MHz. At a 24 MHz clock pass -D CLK_HZ=24000000.

.equ FAST 1
.if FAST
.equ LOW us_min(1.4)
.equ HIGH max(us_min(0.7), us_min(2.55) - LOW)
.equ STARTH us_min(0.7)
.equ STOPS us_min(0.7)
.equ BUF us_min(1.4)
.else
.equ LOW us_min(4.9)
.equ HIGH max(us_min(4.2), us_min(10.2) - LOW)
.equ STARTH us_min(4.2)
.equ STOPS us_min(4.2)
.equ BUF us_min(5.0)
.endif
.assert LOW >= 4 and HIGH >= 5 and STARTH >= 2 and STOPS >= 3 and BUF >= 5
.assert LOW <= 257 and HIGH <= 257 and BUF <= 257 and STARTH <= 256 and STOPS <= 257

    set pins, 3             ; SDA and SCL released before they are driven
    set pindirs, 3
again:
    pull        side 1      ; byte 0 = address + W; SCL idle high
    set pins, 2 [{STARTH - 1}]  ; START: SDA falls while SCL is high (hold STARTH + 1 ticks)
    set y, 1                ; two bytes
byte:
    set x, 7    side 0      ; SCL falls
bit:
    out pins, 1 side 0 [{LOW - 2}]  ; SDA = next bit while SCL is low (LOW ticks with the jmp)
    wait 1, 1   side 1 [{HIGH - 2}] ; release SCL, wait out any clock stretching; high HIGH ticks
    jmp x--, bit side 0     ; SCL falls
    set pins, 1 side 0 [{LOW - 2}]  ; release SDA for the ACK bit
    wait 1, 1   side 1 [{HIGH - 4}] ; SCL high (waits if the slave stretches)
    in  pins, 1 side 1      ; sample ACK
    jmp pin 0, nack side 1  ; SDA high = NACK
    push        side 0 [3]  ; SCL falls, report ACK, let the slave release SDA
    jmp y--, next
stop:
    set pins, 0 side 0 [{LOW - 3}]  ; SDA low while SCL is low
    wait 1, 1   side 1 [{STOPS - 2}] ; SCL high, then STOP setup
    set pins, 3 [{BUF - 1}] ; SDA rises while SCL is high: STOP, then bus free time
    jmp again
next:
    pull        side 0      ; byte 1 = data
    jmp byte    side 0
nack:
    push        side 0 [3]
    jmp stop    side 0
