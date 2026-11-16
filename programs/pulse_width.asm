; Pulse-width capture on input pin 0: for every high pulse, push the time it
; stayed high. x counts down from 0 once per loop pass (2 ticks = 8 cycles at one
; slot in four), so the width in loop passes is (0 - x) & 0xFFFF; the host
; multiplies by 8 for cycles. The same loop measures any signal: a PWM duty,
; an IR burst, a UART start bit.

again:
    wait 1, 0               ; rising edge
    set x, 0
loop:
    jmp x--, check          ; always counts; both outcomes go to check
check:
    jmp pin 0, loop         ; still high: count again
    in  x, 16
    push
    jmp again
