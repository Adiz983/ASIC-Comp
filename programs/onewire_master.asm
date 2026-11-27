; 1-Wire master (standard speed): reset, presence detect, one command byte, then N bytes read.
; Read ROM (command 0x33) returns the 8-byte ROM code; the last byte is a Dallas CRC-8 of the first
; seven, so the CRC over all eight bytes is 0. The CRC unit checks it.
; Host queues two TX words per transaction: the command byte and the number of bytes to read.
; RX FIFO gets: the bytes read, then the CRC over them (0 = valid), or 0xFFFFFFFF if no device answered.
; Thread config: word_bits = 8, msb = False (the bus is LSB first), set_count = 1, out_base = in_base = 0,
; crc_poly = 0x8C, crc_width = 8, crc_ref = True (CRC-8/MAXIM). DQ = pin 0, open drain (od mask bit 0 = 1).
; Timing at 25 MHz, one tick = 4 cycles = 160 ns: reset low 532 us, presence sampled 69 us after the
; release, write slot 63 us (1) or 66 us (0), read slot 62 us sampled 11 us after the falling edge.

    set pins, 1             ; release DQ before driving it
    set pindirs, 1          ; pin 0 is driven (open drain)
again:
    pull                    ; command byte
    set pins, 0             ; reset: pull DQ low
    set y, 12
rlow:
    jmp y--, rlow [255]     ; 13 x 256 ticks = 532 us
    set pins, 1 [255]       ; release
    set pins, 1 [176]       ; the device answers 15-60 us after the release and holds DQ low 60-240 us
    jmp pin 0, absent       ; DQ is still high 69 us after the release: nobody is there
    set y, 10
rwait:
    jmp y--, rwait [255]    ; the reset slot lasts at least 480 us
    set y, 7
wbit:
    out x, 1                ; next command bit, LSB first
    set pins, 0 [34]        ; every write slot starts with a low pulse
    jmp !x, wzero
    set pins, 1 [255]       ; 1: release for the rest of the slot
    set pins, 1 [100]
    jmp y--, wbit
    jmp wdone
wzero:
    set pins, 0 [255]       ; 0: stay low for about 60 us
    set pins, 0 [95]
    set pins, 1 [20]        ; release, 3 us recovery
    jmp y--, wbit
wdone:
    pull                    ; number of bytes to read
    out x, 8
    mov crc, null
rloop:
    jmp !x, rdone
    set y, 7
rbit:
    set pins, 0 [11]        ; read slot: low for 12 ticks (1.9 us)
    set pins, 1 [55]        ; release; the sample comes 68 ticks (10.9 us) after the falling edge
    in  pins, 1             ; DQ: the device holds it low for a 0
    set pins, 1 [255]       ; rest of the slot
    set pins, 1 [60]
    jmp y--, rbit
    mov osr, isr
    push                    ; the byte
    crc osr, 8
    sub x, 1
    jmp rloop
rdone:
    mov isr, crc
    push                    ; CRC over everything read: 0 when the ROM code is valid
    jmp again
absent:
    pull                    ; drop the byte count the host queued
    mov isr, ~null
    push                    ; 0xFFFFFFFF: no presence pulse
    jmp again
