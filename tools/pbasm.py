#!/usr/bin/env python3
"""pbasm: a preprocessor in front of tools/pbsim.py's assembler (stdlib only).

pbsim.assemble() is unchanged. pbasm turns a parameterised source into plain pbsim source, so
one program can serve several clock rates, baud rates, SPI modes or I2C speeds. A plain program
(no directives, no braces) passes through byte for byte.

  .equ NAME expr        define a constant (a -D NAME=value on the command line wins)
  .if expr / .else / .endif   conditional assembly (nestable)
  .assert expr          stop with an error if expr is false
  {expr}                anywhere in an instruction: replaced by the integer value of expr
                        e.g.  set pins, 0 [{BITT - 2}]

Expressions: integers, + - * // % << >> & | ^ ~, comparisons, and/or/not, a if c else b, and
  names defined with .equ or -D, plus these timing helpers. A tick is ISSUE * DIV clock cycles
  (ISSUE = 4: a thread issues once in four slots; DIV is the thread's clock divider):
    CLK_HZ            chip clock in Hz (default 25 MHz; the demo board may give another clock)
    ISSUE, DIV        cycles per slot round (default 4) and the thread divider (default 1)
    us(x), ns(x)      x microseconds / nanoseconds in ticks, rounded to nearest
    us_min(x)         the same, rounded UP: use for minimum times (setup, hold, low time)
    baud_ticks(b)     ticks per bit at baud rate b
    round, ceil, floor, min, max, abs, int

Usage:
  python3 tools/pbasm.py prog.asm [origin] [-D NAME=value ...] [--listing]
  python3 tools/pbasm.py --selftest
"""
import ast
import math
import operator
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pbsim  # noqa: E402


class AsmError(ValueError):
    pass


_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv,
        ast.Div: operator.truediv, ast.Mod: operator.mod, ast.LShift: operator.lshift, ast.RShift: operator.rshift,
        ast.BitAnd: operator.and_, ast.BitOr: operator.or_, ast.BitXor: operator.xor, ast.Pow: operator.pow}
_UN = {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Invert: operator.invert, ast.Not: operator.not_}
_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
        ast.Gt: operator.gt, ast.GtE: operator.ge}


def _funcs(env):
    def tick():
        return env["ISSUE"] * env["DIV"] / env["CLK_HZ"]   # seconds per tick

    return {
        "us": lambda x: round(x * 1e-6 / tick()),
        "ns": lambda x: round(x * 1e-9 / tick()),
        "us_min": lambda x: math.ceil(x * 1e-6 / tick() - 1e-9),
        "baud_ticks": lambda b: round(1 / (b * tick())),
        "round": round, "ceil": math.ceil, "floor": math.floor, "min": min, "max": max, "abs": abs, "int": int,
    }


def evaluate(expr, env):
    """Evaluate an expression with a small whitelist of syntax: no attributes, no imports."""
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as e:
        raise AsmError(f"bad expression '{expr}': {e.msg}") from None
    funcs = _funcs(env)

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.Name):
            if n.id in env:
                return env[n.id]
            raise AsmError(f"undefined name '{n.id}' in '{expr}'")
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _UN:
            return _UN[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Compare):
            left = ev(n.left)
            for op, comp in zip(n.ops, n.comparators):
                right = ev(comp)
                if type(op) not in _CMP or not _CMP[type(op)](left, right):
                    if type(op) not in _CMP:
                        raise AsmError(f"unsupported comparison in '{expr}'")
                    return False
                left = right
            return True
        if isinstance(n, ast.BoolOp):
            vals = [ev(v) for v in n.values]
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        if isinstance(n, ast.IfExp):
            return ev(n.body) if ev(n.test) else ev(n.orelse)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in funcs and not n.keywords:
            return funcs[n.func.id](*[ev(a) for a in n.args])
        raise AsmError(f"unsupported syntax in '{expr}'")

    return ev(tree)


def as_int(v, expr):
    if isinstance(v, float):
        if v != int(v):
            raise AsmError(f"'{expr}' is {v}, not an integer: use round(), ceil() or //")
        v = int(v)
    return int(v)


def preprocess(src, defines=None):
    """Return plain pbsim source with the same number of lines as `src`."""
    cli = dict(defines or {})
    env = {"CLK_HZ": 25_000_000, "ISSUE": 4, "DIV": 1}
    env.update(cli)
    out, stack = [], []          # stack of (active, taken, seen_else) per open .if
    active = True
    for n, raw in enumerate(src.splitlines(), 1):
        code, sep, comment = raw.partition(";")
        stripped = code.strip()
        try:
            if stripped.startswith("."):
                word, _, rest = stripped.partition(" ")
                word = word.lower()
                if word == ".if":
                    cond = bool(evaluate(rest, env)) if active else False
                    stack.append((active, cond, False))
                    active = active and cond
                elif word == ".else":
                    if not stack or stack[-1][2]:
                        raise AsmError(".else without .if")
                    parent, taken, _ = stack[-1]
                    stack[-1] = (parent, taken, True)
                    active = parent and not taken
                elif word == ".endif":
                    if not stack:
                        raise AsmError(".endif without .if")
                    active = stack.pop()[0]
                elif word == ".equ":
                    name, _, expr = rest.strip().partition(" ")
                    if not re.fullmatch(r"[A-Za-z_]\w*", name) or not expr.strip():
                        raise AsmError(".equ needs a NAME and an expression")
                    if active and name not in cli:
                        env[name] = evaluate(expr, env)
                elif word == ".assert":
                    if active and not evaluate(rest, env):
                        raise AsmError(f"assertion failed: {rest.strip()}")
                else:
                    raise AsmError(f"unknown directive {word}")
                out.append("")
                continue
            if not active:
                out.append("")
                continue
            if "{" in code:
                code = re.sub(r"\{([^{}]*)\}", lambda m: str(as_int(evaluate(m[1], env), m[1])), code)
            out.append(code + (sep + comment if sep else ""))
        except AsmError as e:
            raise AsmError(f"line {n}: {e}") from None
    if stack:
        raise AsmError("missing .endif")
    return "\n".join(out) + ("\n" if src.endswith("\n") else "")


def assemble(src, origin=0, defines=None):
    return pbsim.assemble(preprocess(src, defines), origin)


def load(name, origin=0, defines=None):
    """Like pbsim.load, for programs that use pbasm directives."""
    with open(os.path.join(pbsim.HERE, "..", "programs", name)) as f:
        return assemble(f.read(), origin, defines)


def listing(src, origin=0, defines=None):
    """[(address, word, source text)] for every instruction, after preprocessing."""
    text = preprocess(src, defines)
    words = pbsim.assemble(text, origin)
    rows, addr = [], origin
    for line in text.splitlines():
        s = line.split(";")[0].strip()
        m = re.match(r"(\w+):\s*(.*)", s)
        if m:
            s = m[2]
        if s:
            rows.append((addr, words[addr - origin], s))
            addr += 1
    return rows


def _parse_defines(args):
    defs = {}
    for a in args:
        name, _, val = a.partition("=")
        defs[name] = evaluate(val, {"CLK_HZ": 0, "ISSUE": 4, "DIV": 1}) if val else 1
    return defs


def selftest():
    def bad(src, what, defines=None):
        try:
            preprocess(src, defines)
        except AsmError:
            return
        raise AssertionError(f"should fail: {what}")

    prog_dir = os.path.join(pbsim.HERE, "..", "programs")
    plain = [f for f in sorted(os.listdir(prog_dir)) if f.endswith(".asm")
             and "{" not in open(os.path.join(prog_dir, f)).read()
             and not re.search(r"^\s*\.", open(os.path.join(prog_dir, f)).read(), re.M)]
    for f in plain:      # a program without directives must come through unchanged
        src = open(os.path.join(prog_dir, f)).read()
        assert preprocess(src) == src, f"{f} changed by the preprocessor"
        assert pbsim.assemble(preprocess(src)) == pbsim.assemble(src), f
    env = {"CLK_HZ": 25_000_000, "ISSUE": 4, "DIV": 1}
    assert evaluate("baud_ticks(115200)", env) == 54 and evaluate("us(63)", env) == 394
    assert evaluate("us_min(1.3)", env) == 9 and evaluate("us(1.3)", env) == 8
    assert evaluate("(1 << 3) | 2 if 3 > 2 else 0", env) == 10
    assert evaluate("baud_ticks(115200)", dict(env, CLK_HZ=24_000_000)) == 52
    assert evaluate("baud_ticks(9600)", dict(env, DIV=4)) == 163
    assert preprocess(".equ N 3\n set x, {N * 2}\n") == "\n set x, 6\n"
    assert preprocess(".equ N 3\n set x, {N}\n", {"N": 5}) == "\n set x, 5\n"      # -D wins over .equ
    src = ".if A\n set x, 1\n.else\n set x, 2\n.endif\n"
    assert pbsim.assemble(preprocess(src, {"A": 1})) == pbsim.assemble(" set x, 1")
    assert pbsim.assemble(preprocess(src, {"A": 0})) == pbsim.assemble(" set x, 2")
    nested = ".if A\n.if B\n set x, 1\n.else\n set x, 2\n.endif\n.else\n set x, 3\n.endif\n"
    for a, b, want in ((1, 1, 1), (1, 0, 2), (0, 1, 3), (0, 0, 3)):
        assert pbsim.assemble(preprocess(nested, {"A": a, "B": b})) == pbsim.assemble(f" set x, {want}"), (a, b)
    assert len(preprocess(nested, {"A": 1, "B": 1}).splitlines()) == len(nested.splitlines())
    rows = listing("again: set x, 3 [{2 + 2}] ; hi\n jmp again\n")
    assert [r[0] for r in rows] == [0, 1] and rows[0][1] >> 20 & 0xFF == 4
    bad(" set x, {NOPE}", "undefined name")
    bad(" set x, {__import__('os')}", "call of a non-helper")
    bad(" set x, {(1).real}", "attribute access")
    bad(" set x, {1 / 3}", "non-integer")
    bad(".if 1\n set x, 1\n", "missing .endif")
    bad(".endif\n", "stray .endif")
    bad(".else\n", "stray .else")
    bad(".assert 1 == 2\n", "failed assertion")
    bad(".bogus 1\n", "unknown directive")
    bad(".equ 9x 3\n", "bad name")
    print(f"OK: pbasm ({len(plain)} plain programs pass through unchanged)")


if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv or argv == ["--selftest"]:
        selftest()
        print("pbasm selftest passed")
        sys.exit(0)
    defs, show, rest = {}, False, []
    i = 0
    while i < len(argv):
        if argv[i] == "-D":
            defs.update(_parse_defines([argv[i + 1]]))
            i += 2
        elif argv[i].startswith("-D"):
            defs.update(_parse_defines([argv[i][2:]]))
            i += 1
        elif argv[i] == "--listing":
            show = True
            i += 1
        else:
            rest.append(argv[i])
            i += 1
    path, origin = rest[0], int(rest[1], 0) if len(rest) > 1 else 0
    with open(path) as f:
        text = f.read()
    if show:
        for addr, word, line in listing(text, origin, defs):
            print(f"{addr:4d}  {word:08x}  {line}")
    else:
        for w in assemble(text, origin, defs):
            print(f"{w:08x}")
