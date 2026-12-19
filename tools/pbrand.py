"""Constrained-random test cases for the model and the RTL (stdlib only).

case(seed) returns programs for 1 to 4 threads, per-thread configuration, a
legal slot table (every thread visited at most once per 4 slots) and a
constant input vector. Inputs are constant on purpose: the RTL samples pins a
couple of cycles later than the model, which only matters for changing inputs.
"""
import random

import pbsim


def instr(rng, n_instr, wbits, const_in, with_push=False):
    kinds = ["set_pins", "set_dirs", "set_x", "set_y", "out_pins", "out_xy",
             "out_dirs", "pull", "in_pins", "in_xy", "jmp", "jmp", "jmp", "wait"]
    if with_push:
        kinds.append("push")
    kind = rng.choice(kinds)
    if kind == "set_pins":
        body = f"set pins, {rng.randrange(32)}"
    elif kind == "set_dirs":
        body = f"set pindirs, {rng.randrange(32)}"
    elif kind in ("set_x", "set_y"):
        body = f"set {kind[-1]}, {rng.randrange(256)}"
    elif kind == "out_pins":
        body = f"out pins, {rng.randrange(1, min(8, wbits) + 1)}"
    elif kind == "out_dirs":
        body = f"out pindirs, {rng.randrange(1, min(8, wbits) + 1)}"
    elif kind == "out_xy":
        body = f"out {rng.choice('xy')}, {rng.randrange(1, min(16, wbits) + 1)}"
    elif kind == "pull":
        body = "pull"
    elif kind == "push":
        body = "push"
    elif kind == "in_pins":
        body = f"in pins, {rng.randrange(1, 9)}"
    elif kind == "in_xy":
        body = f"in {rng.choice(['x', 'y', 'null'])}, {rng.randrange(1, 33)}"
    elif kind == "jmp":
        target = f"L{rng.randrange(n_instr)}"
        cond = rng.choice(["", "x--, ", "y--, ", f"pin {rng.randrange(16)}, ", f"!pin {rng.randrange(16)}, "])
        body = f"jmp {cond}{target}"
    else:  # wait: usually satisfiable with the constant inputs, sometimes not
        pin = rng.randrange(16)
        pol = (const_in >> pin) & 1
        body = f"wait {pol if rng.random() < 0.85 else 1 - pol}, {pin}"
    if rng.random() < 0.3:
        body += f" side {rng.randrange(8)}"
    if rng.random() < 0.5:
        body += f" [{rng.randrange(0, 5)}]"
    return body


def program_text(rng, wbits, const_in, with_push=False):
    n = rng.randrange(12, 40)
    lines = [f"L{i}: {instr(rng, n, wbits, const_in, with_push)}" for i in range(n - 1)]
    lines.append(f"L{n - 1}: halt")
    return "\n".join(lines)


def case(seed, push=False):
    """push=True adds `push` to the instruction mix. The RTL's RX FIFO is 4 words deep and nobody drains it
    in these tests, so a thread stalls in its fifth push: run the model with rxf_depth=4 to match.
    With push=False the generated cases are exactly the ones earlier versions produced."""
    rng = random.Random(seed)
    nthreads = rng.choice([1, 2, 3, 4])
    const_in = rng.randrange(1 << 16)
    words, threads = [], []
    for _ in range(nthreads):
        wbits = rng.choice([8, 16, 32])
        w = pbsim.assemble(program_text(rng, wbits, const_in, push), origin=len(words))
        threads.append(dict(
            pc=len(words), div=rng.choice([1, 1, 1, 2, 3]),
            set_base=rng.randrange(12), set_count=rng.randrange(1, 6),
            out_base=rng.randrange(12), side_base=rng.randrange(13),
            side_count=rng.randrange(1, 4), in_base=rng.randrange(9),
            msb=rng.random() < 0.5, word_bits=wbits,
            txf=[rng.randrange(1 << 32) for _ in range(3)]))
        words += w
    order = list(range(nthreads)) + [None] * (4 - nthreads)
    rng.shuffle(order)
    return dict(seed=seed, words=words, threads=threads, sched=order * 4, pins_in=const_in)
