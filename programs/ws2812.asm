; WS2812 LED driver on pin 0. Each host word is one LED: 24 bits, GRB, MSB first.
; Thread config: msb = True, word_bits = 24, set_base = out_base = side_base = 0,
; set_count = 1, side_count = 1 (side-set value 1 = pin high).
; One tick = 4 cycles = 160 ns at 25 MHz. A bit takes 8 ticks (1.28 us):
;   0 = high 2 ticks (320 ns) + low 6,  1 = high 5 ticks (800 ns) + low 3.
; The line idles low when the FIFO is empty, which is the WS2812 reset.

again:
    pull        side 0      ; next LED
    set y, 23   side 0      ; 24 bits
bitloop:
    out x, 1    side 0 [2]  ; low phase: 3 ticks
    jmp x--, one side 1 [1] ; pin rises; a 1 jumps away, a 0 falls through
    in  null, 1 side 0 [1]  ; 0 bit: pin falls after 2 ticks high, then 2 + 1 + 3 low
    jmp y--, bitloop side 0
    jmp again   side 0
one:
    jmp y--, bitloop side 1 [2]  ; 1 bit: high 2 + 3 = 5 ticks
    jmp again   side 0
