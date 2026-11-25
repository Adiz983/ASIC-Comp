; SPI slave, mode 0, MSB first, 8-bit words, one thread.
; Thread config: msb = True, word_bits = 8, set_base = out_base = 3, set_count = 1
; (MISO = pin 3), in_base = 0 (MOSI = input pin 0). SCK = input pin 1, CS_N = input pin 2.
; The host queues the bytes to send in the TX FIFO before the master starts; every
; frame sends one of them and puts the byte it received in the RX FIFO.
; The thread looks at the pins every 2 ticks (8 cycles), so each SCK half period must
; be at least about 24 cycles (about 1 MHz at 25 MHz); the test uses 160 cycles per period.
; Not handled: a frame cut short by CS_N going high leaves the thread out of step.

    set pins, 0             ; MISO is released (an input) until CS_N falls
again:
    pull                    ; the byte for the master
    wait 0, 2               ; CS_N falls: the frame starts
    set pindirs, 1          ; drive MISO (pin 3)
    set x, 7
bit:
    out pins, 1             ; MISO = next bit, valid before SCK rises
    wait 1, 1               ; SCK rises
    in  pins, 1             ; sample MOSI
    jmp x--, edge           ; 8 bits per frame
    push                    ; byte received
    wait 1, 2               ; CS_N high: the frame is over
    set pindirs, 0          ; release MISO so other slaves can use the line
    jmp again
edge:
    wait 0, 1               ; SCK falls
    jmp bit
