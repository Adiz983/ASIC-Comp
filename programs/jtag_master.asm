; JTAG (IEEE 1149.1) master: a TMS/TDI sequencer that reads TDO. Pins: TMS = pin 0, TDI = pin 1,
; TCK = pin 2 (side-set), TDO = input pin 3.
; Thread config: out_base = 0, side_base = 2, side_count = 1, in_base = 3, set_count = 3,
; msb = False, word_bits = 32.
; One host word drives up to 14 TCK clocks:
;   bits 3:0     clocks - 1 (0 to 13)
;   bits 31:4    14 pairs, LSB first: bit 4 + 2k = TMS for clock k, bit 5 + 2k = TDI for clock k
; The thread pushes one word per host word: bit k = TDO sampled at the rising edge of clock k.
; TMS and TDI change while TCK is low; TDO is sampled just before TCK rises (a TAP changes TDO on the
; falling edge). To read an IDCODE: send TMS = 1 x5 (Test-Logic-Reset), 0, 1, 0, 0 (Shift-DR), then
; clock out 32 bits with TMS = 0, the last with TMS = 1, then 1, 0 (back to Run-Test/Idle).
; tools/pbscen_ext.py has a helper that builds the words (jtag_words).
; TCK is LOW + HIGH ticks per clock (default 2 + 3 = 5 ticks = 20 cycles = 1.25 MHz at 25 MHz).

.equ LOW 2
.equ HIGH 3
.assert LOW >= 1 and HIGH >= 2

    set pins, 0
    set pindirs, 7          ; TMS, TDI and TCK are outputs
again:
    pull
    out y, 4                ; y = clocks - 1
    mov isr, null           ; empty capture register
clk:
    out pins, 2 side 0 [{LOW - 1}]    ; TMS, TDI for this clock, TCK low
    in  pins, 1 side 1                ; TCK rises, sample TDO
    jmp y--, clk side 1 [{HIGH - 2}]  ; TCK high
    push        side 0      ; TCK low again, deliver the captured bits
    jmp again   side 0
