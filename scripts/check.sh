#!/usr/bin/env bash
# Runs every simulation check in one go. From the repo root:  bash scripts/check.sh
# Add FORMAL=1 to run the SymbiYosys jobs as well (needs sby, yosys and a solver on the PATH).
cd "$(dirname "$0")/.." || exit 1
[ -f .venv/bin/activate ] && source .venv/bin/activate
LOG=/tmp/pb_check
mkdir -p "$LOG"
failed=0

check() {   # name, directory, pass pattern, command...
    local name=$1 dir=$2 pattern=$3
    shift 3
    echo "=== $name"
    ( cd "$dir" && "$@" ) > "$LOG/$name.log" 2>&1
    local rc=$?
    if [ $rc -eq 0 ] && grep -Eq "$pattern" "$LOG/$name.log" && ! grep -Eq "FAIL=[1-9]" "$LOG/$name.log"; then
        echo "    PASS  $(grep -hE 'TESTS=|selftest passed|mutation score|all edits apply|DONE' "$LOG/$name.log" | tail -1 | sed 's/\*//g; s/^ *//')"
    else
        echo "    FAIL  (exit code $rc). Last lines of $LOG/$name.log:"
        tail -30 "$LOG/$name.log" | sed 's/^/    | /'
        failed=$((failed + 1))
    fi
}

check "1 model self-checks" . "selftest passed" python3 tools/pbsim.py
check "1b host driver self-test" . "selftest passed" python3 tools/pbhost.py
check "1c ISA conformance (directed tests)" . "selftest passed" python3 tools/pbisa.py
check "1d assembler (pbasm)" . "selftest passed" python3 tools/pbasm.py --selftest
check "1e extra scenarios (SPI modes, JTAG, I2C 400k, UART formats)" . "selftest passed" python3 tools/pbscen_ext.py
check "1f mutation testing, model" . "mutation score: ([0-9]+)/\1 killed" python3 tools/pbmutate.py
check "1g RTL mutants still apply to the sources" . "all edits apply" python3 tools/pbmutate.py --profile rtl --check
check "2 core RTL vs model (UART, random, inputs, FIFOs, peers, extra, push)" test "FAIL=0" make -B -f Makefile.core
check "3 chip top level over SPI (RTL)" test "FAIL=0" make -B

if [ "${FORMAL:-0}" = "1" ]; then
    check "4a formal: pb_fifo" . "DONE \(PASS" sby -f formal/pb_fifo.sby bmc
    check "4b formal: pb_exec" . "DONE \(PASS" sby -f formal/pb_exec.sby bmc
fi

echo
if [ $failed -eq 0 ]; then
    echo "ALL CHECKS PASSED"
else
    echo "$failed CHECK(S) FAILED: paste everything above into the chat"
fi
exit $failed
