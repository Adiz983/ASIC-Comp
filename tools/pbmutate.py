#!/usr/bin/env python3
"""Automated mutation testing (stdlib only).

A mutant is one small edit of a source file: a changed operator, a changed delay, a dropped condition.
The harness copies the repository, applies one edit, runs the test suites and records whether any of
them failed ("killed") or all passed ("survived"). A surviving mutant is either an equivalent change
or a gap in the tests. The kill rate is the mutation score.

  python3 tools/pbmutate.py                  run the model mutants (Python, takes a minute)
  python3 tools/pbmutate.py --profile rtl    run the RTL mutants (needs cocotb and Icarus; slow)
  python3 tools/pbmutate.py --check          only check that every edit applies exactly once
  python3 tools/pbmutate.py --only M07 P03   run selected mutants
  python3 tools/pbmutate.py --list

Suites: "model" = pbsim self-test (27 scenarios), the ISA conformance tests, the pbasm self-test and the extra scenarios; "core" = the core RTL tests
(test/Makefile.core); "chip" = the chip-level tests (test/Makefile). Exit code 0: all killed, 1: a
mutant survived, 2: an edit did not apply (the source changed under it).
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SUITES = {
    "model": [(".", "python3 tools/pbsim.py"), (".", "python3 tools/pbisa.py"),
              (".", "python3 tools/pbasm.py --selftest"), (".", "python3 tools/pbscen_ext.py")],
    "core": [("test", "make -B -f Makefile.core")],
    "chip": [("test", "make -B")],
}

# (id, file, old text, new text, suites, what it breaks). `old` must occur exactly once in the file.
MODEL = [
    ("M01", "tools/pbsim.py", "h.x = (v - 1) & 0xFFFF", "h.x = v & 0xFFFF", "model", "jmp x-- never decrements x"),
    ("M02", "tools/pbsim.py", "take = v != 0", "take = v == 0", "model", "jmp x--/y-- tests for zero"),
    ("M03", "tools/pbsim.py", "done = ((inp >> (opr & 15)) & 1) == ((opr >> 4) & 1)",
     "done = ((inp >> (opr & 15)) & 1) != ((opr >> 4) & 1)", "model", "wait on a pin: wrong polarity"),
    ("M04", "tools/pbsim.py", "pins = put(pins, h.set_base, h.set_count, imm)",
     "pins = put(pins, h.out_base, h.set_count, imm)", "model", "set pins uses out_base"),
    ("M05", "tools/pbsim.py", "h.isr = (h.isr | bits << h.isr_n) & 0xFFFFFFFF",
     "h.isr = (h.isr | bits) & 0xFFFFFFFF", "model", "in: LSB-first fill ignores the bit count"),
    ("M06", "tools/pbsim.py", "pins = put(pins, h.side_base, h.side_count, (w >> 16) & 7)",
     "pins = put(pins, h.side_base, h.side_count, (w >> 17) & 7)", "model", "side-set value shifted"),
    ("M07", "tools/pbsim.py", "if h.cnt < h.div:", "if h.cnt <= h.div:", "model", "clock divider off by one"),
    ("M08", "tools/pbsim.py", "h.delay -= 1", "h.delay -= 2", "model", "delay counts down twice as fast"),
    ("M09", "tools/pbsim.py", "a - sv", "sv - a", "model", "ALU sub reversed"),
    ("M10", "tools/pbsim.py", "rev(v, h.crc_width) if ss == 4 else rev(v, 32)", "rev(v, 32)", "model",
     "mov :: from the CRC reverses 32 bits, not the CRC width"),
    ("M11", "tools/pbsim.py", "crc = (crc >> 1) ^ (poly if (crc & 1) ^ b else 0)",
     "crc = (crc >> 1) ^ (poly if (crc & 1) else 0)", "model", "reflected CRC ignores the input bit"),
    ("M12", "tools/pbsim.py", "if done and (opr >> 4) & 1:", "if done and not (opr >> 4) & 1:", "model",
     "wait irq clears the flag on the wrong polarity"),
    ("M13", "tools/pbsim.py", "h.rxf.append(h.isr)", "h.rxf.append(h.isr & 0xFF)", "model", "push keeps 8 bits"),
    ("M14", "tools/pbsim.py", "v = ~v & (cmask if ss == 4 else 0xFFFFFFFF)", "v = ~v & 0xFFFFFFFF", "model",
     "mov ~crc is not masked to the CRC width"),
    ("M15", "tools/pbsim.py", "take = h.x != h.y", "take = h.x == h.y", "model", "jmp x!=y inverted"),
    ("M16", "tools/pbsim.py", "take = not (inp >> p) & 1", "take = bool((inp >> p) & 1)", "model", "jmp !pin inverted"),
    ("M17", "tools/pbsim.py", "bits = [inp >> h.in_base, h.x, h.y, 0][d] & ((1 << n) - 1)",
     "bits = [inp, h.x, h.y, 0][d] & ((1 << n) - 1)", "model", "in pins ignores in_base"),
    ("M18", "tools/pbsim.py", "h.crc = crc_bits(h.crc, bits, n, h.msb, h.crc_ref, h.crc_poly, h.crc_width)",
     "h.crc = crc_bits(h.crc, bits, n, not h.msb, h.crc_ref, h.crc_poly, h.crc_width)", "model",
     "CRC bit order reversed"),
    ("M19", "tools/pbsim.py", "if (w >> 19) & 1:", "if (w >> 18) & 1:", "model", "side-set enable bit wrong"),
    ("M20", "tools/pbsim.py", "dirs = put(dirs, h.set_base, h.set_count, imm)",
     "dirs = put(dirs, h.out_base, h.set_count, imm)", "model", "set pindirs uses out_base"),
    ("M23", "tools/pbsim.py", "a >> (sv & 15)", "a >> sv", "model", "ALU shr uses the whole source as shift count"),
    ("M24", "tools/pbsim.py", "int(not h.txf) | int(bool(h.rxf)) << 1", "int(bool(h.rxf)) | int(not h.txf) << 1", "model",
     "mov status: FIFO flags swapped"),
    ("M25", "tools/pbsim.py", "h.isr, h.isr_n = v, 0", "h.isr = v", "model", "mov isr does not reset the ISR count"),
    ("M26", "tools/pbsim.py", "h.osr = h.txf.pop(0) & ((1 << h.word_bits) - 1)", "h.osr = h.txf.pop(0)", "model",
     "pull does not mask to word_bits"),
    ("M27", "tools/pbsim.py", "take = h.y == 0", "take = h.y != 0", "model", "jmp !y inverted"),
    ("M28", "tools/pbsim.py", "irq |= 1 << f", "irq |= 1 << (f ^ 1)", "model", "irq set raises the wrong flag"),
    ("M29", "tools/pbsim.py", "h.x = bits & 0xFFFF", "h.y = bits & 0xFFFF", "model", "out x writes y"),
    ("M30", "tools/pbsim.py", "len(h.rxf) >= rxf_depth", "len(h.rxf) > rxf_depth", "model",
     "bounded RX FIFO holds one word too many"),
    ("M21", "tools/pbasm.py", '"us_min": lambda x: math.ceil(x * 1e-6 / tick() - 1e-9)',
     '"us_min": lambda x: math.floor(x * 1e-6 / tick())', "model", "us_min rounds down instead of up"),
    ("M22", "tools/pbasm.py", 'if active and name not in cli:', "if active:", "model", "-D no longer beats .equ"),
]

PROGRAMS = [
    ("P01", "programs/jtag_master.asm", "out pins, 2 side 0 [{LOW - 1}]", "out pins, 2 side 1 [{LOW - 1}]", "model",
     "JTAG: TMS/TDI change while TCK is high"),
    ("P02", "programs/jtag_master.asm", "[{HIGH - 2}]", "[{HIGH - 1}]", "model", "JTAG: TCK high one tick too long"),
    ("P03", "programs/jtag_master.asm", "out y, 4 ", "out y, 3 ", "model", "JTAG: clock count field too narrow"),
    ("P04", "programs/jtag_master.asm", "set pindirs, 7 ", "set pindirs, 3 ", "model", "JTAG: TCK never driven"),
    ("P05", "programs/jtag_master.asm", "in  pins, 1 side 1 ", "in  pins, 1 side 1 [1]", "model",
     "JTAG: TDO sampled one tick late"),
    ("P06", "programs/spi_master_modes.asm", "in  pins, 1 side {ACT} [{HALF - 2}]",
     "in  pins, 1 side {ACT} [{HALF - 3}]", "model", "SPI: active clock phase shortened"),
    ("P07", "programs/spi_master_modes.asm", "set x, 7    side {IDLE} [{HALF - 1}]",
     "set x, 7    side {IDLE}", "model", "SPI: no CS_N setup time"),
    ("P08", "programs/spi_master_modes.asm", ".equ CSHI 2 | CPOL", ".equ CSHI 2", "model",
     "SPI: SCK idles low between frames in modes 2 and 3"),
    ("P09", "programs/spi_master_modes.asm", "set pins, {4 | (CPOL << 1)}", "set pins, 4", "model",
     "SPI: SCK starts low in modes 2 and 3"),
    ("P10", "programs/i2c_master_write_fast.asm", ".equ LOW us_min(1.4)", ".equ LOW us_min(1.0)", "model",
     "I2C 400k: SCL low time too short"),
    ("P11", "programs/i2c_master_write_fast.asm", ".equ BUF us_min(1.4)", ".equ BUF us_min(0.5)", "model",
     "I2C 400k: bus free time too short"),
    ("P12", "programs/i2c_master_write_fast.asm", ".equ STARTH us_min(0.7)", ".equ STARTH us_min(0.3)", "model",
     "I2C 400k: START hold too short"),
    ("P13", "programs/i2c_master_write_fast.asm", ".equ HIGH max(us_min(0.7), us_min(2.55) - LOW)",
     ".equ HIGH us_min(0.7)", "model", "I2C 400k: SCL faster than 400 kHz"),
    ("P14", "programs/i2c_master_write_fast.asm", "wait 1, 1   side 1 [{HIGH - 2}]",
     "wait 1, 1   side 1 [{HIGH - 2}] ; x\n    set y, 1", "model", "I2C 400k: byte counter reset inside the bit loop"),
    ("P15", "programs/uart_tx_param.asm", "set x, {DATABITS + (1 if PARITY else 0) - 1}",
     "set x, {DATABITS - 1}", "model", "UART: the parity bit is never sent"),
    ("P16", "programs/uart_tx_param.asm", "shl y, {DATABITS}", "shl y, 8", "model", "UART: parity bit at bit 8 for 7-bit data"),
    ("P17", "programs/uart_tx_param.asm", "xor x, 1                ; odd parity", "xor x, 0                ; odd parity",
     "model", "UART: odd parity same as even"),
    ("P18", "programs/uart_tx_param.asm", "set pins, 1 [{BITT - 1}]  ; first stop bit",
     "set pins, 1 [{BITT - 12}]  ; first stop bit", "model", "UART: first of two stop bits 11 ticks short"),
    ("P19", "programs/uart_tx_param.asm", ".equ BITT baud_ticks(BAUD)", ".equ BITT baud_ticks(BAUD) + 1", "model",
     "UART: bit time one tick long"),
    # a test-side mistake test_extra.py found on the RTL: the SPI peer read raw pin values, so it saw CS_N low
    # while the pin register was still 0 (the RTL shows its pins late) and called it the start of a frame
    ("T01", "tools/pbscen_ext.py", "        pad = (pins & dirs) | (~dirs & 0xFFFF)               # a pin the chip does not drive is pulled up on the board",
     "        pad = pins", "model", "SPI peer without pull-ups on undriven pins (found by the CI run of test_extra on the RTL)"),
]

RTL = [
    ("R01", "src/pb_fifo.v", "if (push && !full) begin", "if (push) begin", "core", "FIFO overwrites when full"),
    ("R02", "src/pb_fifo.v", "if (pop && !empty) rp <= rp + 1'b1;", "if (pop) rp <= rp + 1'b1;", "core",
     "FIFO pops when empty"),
    ("R03", "src/pb_fifo.v", "(wp[AW] != rp[AW])", "(wp[AW] == rp[AW])", "core", "FIFO full flag wrong"),
    ("R04", "src/pb_fifo.v", "assign dout  = mem[rp[AW-1:0]];", "assign dout  = mem[wp[AW-1:0]];", "core",
     "FIFO reads at the write pointer"),
    ("R05", "src/pb_exec.v", "if (x != 16'd0) pc_o = jaddr;", "if (x == 16'd0) pc_o = jaddr;", "core", "jmp x-- inverted"),
    ("R06", "src/pb_exec.v", "done = (pins_in[opr[3:0]] == opr[4]);", "done = (pins_in[opr[3:0]] != opr[4]);",
     "core", "wait on a pin inverted"),
    ("R07", "src/pb_exec.v", "a_r = a_d - a_s;", "a_r = a_s - a_d;", "core", "ALU sub reversed"),
    ("R08", "src/pb_exec.v", "a_r = a_d ^ a_s;", "a_r = a_d | a_s;", "core", "ALU xor is or"),
    ("R09", "src/pb_exec.v", "crc_o = crc_next;", "crc_o = crc;", "core", "CRC register never updated"),
    ("R10", "src/pb_exec.v", "fb = c[0] ^ b;", "fb = c[0];", "core", "reflected CRC ignores the input bit"),
    ("R11", "src/pb_exec.v", "b = msbf ? bits[cnt - 1 - i] : bits[i];", "b = msbf ? bits[i] : bits[cnt - 1 - i];",
     "core", "CRC bit order swapped"),
    ("R12", "src/pb_exec.v", "if (rxf_full) done = 1'b0;", "if (1'b0) done = 1'b0;", "core", "push never stalls"),
    ("R13", "src/pb_exec.v", "if (txf_empty) done = 1'b0;", "if (1'b0) done = 1'b0;", "core", "pull never stalls"),
    ("R14", "src/pb_exec.v", "isr_cnt_o = (cnt_sum > 7'd32) ? 6'd32 : cnt_sum[5:0];",
     "isr_cnt_o = (cnt_sum > 7'd31) ? 6'd32 : cnt_sum[5:0];", "core", "ISR count saturates one bit early"),
    ("R15", "src/pb_exec.v", "3'd2: y_o = out_bits[15:0];", "3'd2: x_o = out_bits[15:0];", "core", "out y writes x"),
    ("R16", "src/pb_core.v", "if (delay[i_tid] != 8'd0) delay[i_tid] <= delay[i_tid] - 8'd1;",
     "if (delay[i_tid] != 8'd0) delay[i_tid] <= delay[i_tid] - 8'd2;", "core", "delay counts down by two"),
    ("R17", "src/pb_core.v", "slot_ctr <= run ? (slot_ctr + 4'd1) : 4'd0;", "slot_ctr <= run ? (slot_ctr + 4'd2) : 4'd0;",
     "core", "slot table walked two entries per clock"),
    ("R18", "src/pb_core.v", "if (e_halt) halted[tid3] <= 1'b1;", "if (1'b0) halted[tid3] <= 1'b1;", "core", "halt ignored"),
    ("R19", "src/pb_core.v", ".pop(rxf_pop && (thread_sel == g)),", ".pop(rxf_pop),", "core", "host pop reaches every RX FIFO"),
    ("R20", "src/pb_core.v", "&& !busy[i_tid];", "&& 1'b1;", "core", "a busy thread can issue again"),
    ("R21", "src/pb_core.v", "4'd1: od <= cfg_data[15:0];", "4'd1: od <= cfg_data[7:0];", "core",
     "open-drain mask loses its upper byte (expected to survive: no test uses pins 8 to 15 as open drain)"),
    ("R22", "src/pb_host.v", "if (n >= 6'd24 && n < 6'd56) wdata <= {wdata[30:0], mosi_s2};",
     "if (n >= 6'd23 && n < 6'd56) wdata <= {wdata[30:0], mosi_s2};", "chip", "host data phase starts a clock early"),
    ("R23", "src/pb_host.v", "if (n == 6'd15) thread_sel <= cmd_next[2:0];", "if (n == 6'd14) thread_sel <= cmd_next[2:0];",
     "chip", "thread select latched one clock early"),
    ("R24", "src/project.v", "pins_meta <= {3'b000, ui_in[7:3], uio_in};", "pins_meta <= {3'b000, ui_in[6:2], uio_in};",
     "chip", "protocol input pins 8 to 12 shifted (expected to survive: the chip test only uses pin 0)"),
    # killed only when test_od.py is in COCOTB_TEST_MODULES of test/Makefile: nothing else sets `od`
    ("R25", "src/project.v", "(od_out[7:0] & dirs_out[7:0] & ~pins_out[7:0]) |",
     "(od_out[7:0] & dirs_out[7:0] & pins_out[7:0]) |", "chip", "open-drain pad pulls low on a 1 instead of a 0 (needs test_od)"),
    ("R26", "src/project.v", "(~od_out[7:0] & dirs_out[7:0]);", "(~od_out[7:0] & ~dirs_out[7:0]);", "chip",
     "push-pull pad enable follows the wrong direction (needs test_od)"),
]

PROFILES = {"model": MODEL + PROGRAMS, "rtl": RTL}


def copy_repo(dst):
    skip = shutil.ignore_patterns(".git", "runs", "sim_build", "__pycache__", "tt_submission", "*.fst", "results.xml")
    shutil.copytree(ROOT, dst, ignore=skip, dirs_exist_ok=True)


def applies(mutant):
    _, path, old, _, _, _ = mutant
    full = os.path.join(ROOT, path)
    if not os.path.exists(full):
        return f"{path} not found"
    n = open(full).read().count(old)
    return None if n == 1 else f"edit found {n} times in {path} (need exactly 1)"


def run_suites(workdir, suite_names, timeout):
    """Returns (killed, where, detail)."""
    for name in suite_names:
        for sub, cmd in SUITES[name]:
            try:
                p = subprocess.run(cmd, shell=True, cwd=os.path.join(workdir, sub), capture_output=True, text=True,
                                   timeout=timeout)
            except subprocess.TimeoutExpired:
                return True, name, "timeout (the mutant hangs the test)"
            out = p.stdout + p.stderr
            if p.returncode != 0 or re.search(r"FAIL=[1-9]", out) or (name != "model" and "FAIL=0" not in out):
                lines = [l.strip() for l in out.splitlines() if re.search(r"Error|assert|FAIL|mismatch|violation", l)]
                last = lines[-1] if lines else (out.strip().splitlines() or [""])[-1]
                return True, f"{name}: {cmd}", last[:200]
    return False, "", ""


def run_mutant(m, timeout):
    mid, path, old, new, suites, _ = m
    with tempfile.TemporaryDirectory() as tmp:
        work = os.path.join(tmp, "repo")
        copy_repo(work)
        full = os.path.join(work, path)
        text = open(full).read()
        open(full, "w").write(text.replace(old, new))
        return run_suites(work, suites.split(","), timeout)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", choices=sorted(PROFILES), default="model")
    ap.add_argument("--only", nargs="*", help="mutant ids")
    ap.add_argument("--check", action="store_true", help="only check that the edits apply")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per suite command")
    a = ap.parse_args()
    mutants = [m for m in PROFILES[a.profile] if not a.only or m[0] in a.only]
    if a.list:
        for m in mutants:
            print(f"{m[0]}  {m[1]:38s} [{m[4]}] {m[5]}")
        return 0
    bad = [(m[0], r) for m in mutants if (r := applies(m))]
    for mid, r in bad:
        print(f"{mid}: edit does not apply: {r}")
    if a.check or bad:
        print("all edits apply" if not bad else f"{len(bad)} edit(s) do not apply")
        return 2 if bad else 0
    survived, killed = [], 0
    for m in mutants:
        k, where, detail = run_mutant(m, a.timeout)
        print(f"{m[0]}  {'killed  ' if k else 'SURVIVED'}  {m[5]}" + (f"\n        by {where}: {detail}" if k else ""))
        sys.stdout.flush()
        if k:
            killed += 1
        else:
            survived.append(m)
    total = len(mutants)
    print(f"\nmutation score: {killed}/{total} killed ({100 * killed / total:.0f} %)")
    for m in survived:
        print(f"  survived {m[0]}: {m[5]}   [{m[1]}: {m[2]!r} -> {m[3]!r}]")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
