; CRC over N bytes, any algorithm. Host words: first N - 1, then one byte per word.
; The thread's CRC registers pick the algorithm: crc_poly, crc_width, crc_ref.
; Bits are fed in the order the thread shifts them out of the OSR, so:
;   reflected CRCs (CRC-32/Ethernet, CRC-16/USB, CRC-5/USB, CRC-16/X-25):
;       crc_ref = 1, crc_poly = the reflected polynomial, msb = 0, word_bits = 32
;   MSB-first CRCs (CRC-16/GENIBUS and friends):
;       crc_ref = 0, crc_poly = the polynomial, msb = 1, word_bits = 8
; Start value all ones and a final inversion. Pushes the finished CRC.

    pull
    out x, 8                ; x = N - 1 (at most 256 bytes)
    mov crc, ~null          ; start value: all ones (masked to the width)
next:
    pull
    crc osr, 8              ; 8 bits of the byte, LSB first
    jmp x--, next
    mov isr, ~crc           ; final inversion, masked to the width
    push
done:
    jmp done
