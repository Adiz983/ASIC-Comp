#!/usr/bin/env bash
# Runs every simulation check in one go. From the repo root:  bash scripts/check.sh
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
        echo "    PASS  $(grep -hE 'TESTS=|selftest passed' "$LOG/$name.log" | tail -1 | sed 's/\*//g; s/^ *//')"
    else
        echo "    FAIL  (exit code $rc). Last lines of $LOG/$name.log:"
        tail -30 "$LOG/$name.log" | sed 's/^/    | /'
        failed=$((failed + 1))
    fi
}

check "1 model self-checks" . "selftest passed" python3 tools/pbsim.py
check "1b host driver self-test" . "selftest passed" python3 tools/pbhost.py
check "2 core RTL vs model (UART, random, inputs, FIFOs, peers)" test "FAIL=0" make -B -f Makefile.core
check "3 chip top level over SPI (RTL)" test "FAIL=0" make -B

echo
if [ $failed -eq 0 ]; then
    echo "ALL CHECKS PASSED"
else
    echo "$failed CHECK(S) FAILED: paste everything above into the chat"
fi
exit $failed
