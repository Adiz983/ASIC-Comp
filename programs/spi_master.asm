; SPI master, mode 0, MSB first, 8-bit words.
; Thread config: msb = True, word_bits = 8, out_base = 0 (MOSI = pin 0),
; side_base = 1 (side bit 0 = SCK = pin 1, side bit 1 = CS_N = pin 2),
; in_base = 0 (MISO = input pin 0).
; SCK period = 10 ticks (5 low, 5 high). At 25 MHz with the thread issuing
; every 4th cycle that is 40 cycles = 625 kHz. Faster SPI needs the planned
; autopush/autopull hardware.

    set pins, 4             ; CS_N high before any pin is driven
    set pindirs, 7          ; MOSI, SCK, CS_N are outputs
again:
    pull        side 2      ; CS_N high, SCK low; wait for a byte
    set x, 7    side 0 [4]  ; CS_N low, 5 ticks setup
bit:
    out pins, 1 side 0 [4]  ; SCK low 5 ticks, MOSI valid
    in  pins, 1 side 1 [3]  ; SCK rises, sample MISO
    jmp x--, bit side 1     ; SCK high 4 + 1 = 5 ticks
    push        side 0 [4]  ; SCK falls, keep CS_N low a moment
    jmp again   side 0
