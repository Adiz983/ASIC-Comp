; Two threads synchronise through IRQ flag 0. Thread 0 starts at word 0, thread 1
; at word 5 (`consumer`). Thread 0 uses pin 0 (set_base 0), thread 1 pin 1
; (set_base 1); set_count = 1 for both.
producer:
    set pins, 1 [9]         ; pin 0 rises, then 10 ticks pass
    irq set 0               ; signal thread 1
    wait 0, irq 0 [5]       ; wait until thread 1 has taken the signal
    set pins, 0             ; pin 0 falls
    halt
consumer:
    wait 1, irq 0           ; wait for the signal; it clears the flag
    set pins, 1             ; pin 1 rises
    halt
