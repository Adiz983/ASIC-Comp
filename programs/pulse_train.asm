; Pulse-train generator on pin 0 (set_base = 0, set_count = 1). Each host word
; describes one pulse: bits 15:0 = H, bits 31:16 = L.
;   high time = H + 2 ticks, low time before the next pulse = L + 6 ticks.
; The line idles low when the FIFO is empty. Use it for PWM bursts, servo pulses,
; or IR remote codes: queue (H, L) pairs.

    set pins, 0
    set pindirs, 1
again:
    pull
    out x, 16               ; H
    out y, 16               ; L
    set pins, 1
hi:
    jmp x--, hi
    set pins, 0
lo:
    jmp y--, lo
    jmp again
