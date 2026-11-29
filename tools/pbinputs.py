"""Helpers for the changing-input random test (test/test_inputs.py): the input timeline, and the search
for the fixed shift between the inputs the RTL sees and the inputs the model must be given."""
import random

import pbsim


def timeline(seed, n):
    """A 16-bit input vector per cycle, piecewise constant: it changes every 3 to 59 cycles, by
    one flipped bit most of the time and by a completely new value otherwise."""
    rng = random.Random(1000 + seed)
    out, cur = [], rng.getrandbits(16)
    while len(out) < n:
        out.extend([cur] * rng.randrange(3, 60))
        cur = rng.getrandbits(16) if rng.random() < 0.3 else cur ^ (1 << rng.randrange(16))
    return out[:n]


def accepted_shifts(compare, case, vec, pins, dirs, cycles, max_shift=8):
    """The shifts s (0..max_shift) for which the model, given vec[t + s] at cycle t, produces the
    waveforms the RTL produced (pins and dirs: [(cycle, value)] for `cycles` cycles; `compare` is
    pbtb.compare). Returns (list of accepted shifts, the last mismatch message or None)."""
    good, last = [], None
    for s in range(max_shift + 1):
        dwave = [(0, 0)]
        wave, _ = pbsim.run(case["words"], case["threads"], case["sched"], cycles + 20,
                            lambda t, p, d, s=s: vec[t + s], dwave=dwave)
        try:
            k1 = compare(pins, wave, cycles, "pins")
            k2 = compare(dirs, dwave, cycles, "dirs")
            assert k1 is None or k2 is None or k1 == k2, f"pins offset {k1} but dirs offset {k2}"
            good.append(s)
        except AssertionError as e:
            last = str(e)
    return good, last
