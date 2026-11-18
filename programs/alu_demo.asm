; Arithmetic, mov and jump-condition demo. Host word: a (15:0) and b (31:16).
; Pushes nine words: a, a+b, a-b, (a-b)^b, that | 0x81, that << 4, ~(that >> 2),
; the bit-reverse of (that >> 2), and 7 from the jump test.
    pull
    out x, 16               ; x = a
    out y, 16               ; y = b
    mov isr, x
    push                    ; a
    add x, y
    mov isr, x
    push                    ; a + b
    sub x, y
    sub x, y
    mov isr, x
    push                    ; a - b
    xor x, y
    mov isr, x
    push                    ; (a - b) ^ b
    or  x, 0x81
    mov isr, x
    push                    ; | 0x81
    shl x, 4
    mov isr, x
    push                    ; << 4, 16 bits
    shr x, 2
    mov isr, ~x
    push                    ; 32-bit inversion
    mov isr, ::x
    push                    ; 32-bit bit reverse
    ld  x, 7
    ld  y, 7
    jmp x!=y, bad           ; equal: not taken
    ld  y, 0
    jmp !y, good            ; y is 0: taken
bad:
    mov isr, ~null          ; all ones marks a failure
    push
    jmp end
good:
    mov isr, x
    push                    ; 7
end:
    jmp end
