#!/usr/bin/env bash
# One-step setup for the simulation tests. From the repository root:
#
#     bash install.sh            # install what is missing, then run every check
#
# What it does:
#   1. checks for Python 3.9+ and Icarus Verilog (iverilog) and, if iverilog is
#      missing, offers to install it with your package manager
#   2. creates a virtual environment in .venv and installs the pinned Python
#      packages from test/requirements.txt (cocotb, pytest)
#   3. runs scripts/check.sh (the model self-checks and all RTL simulations)
#
# It changes nothing outside this directory except the optional iverilog
# install. It never edits your shell configuration.
#
# Options:
#   --yes, -y     do not ask before installing system packages
#   --no-system   never install system packages; just report what is missing
#   --quick       after installing, run only the model self-checks (seconds)
#   --no-test     install only, do not run any checks
#   --help, -h    show this text
#
# Windows: use WSL2 (Ubuntu) and run this inside it. Native Windows is not supported.

set -u
cd "$(dirname "$0")" || exit 1

ASSUME_YES=0
ALLOW_SYSTEM=1
MODE=full
for arg in "$@"; do
    case "$arg" in
        --yes|-y) ASSUME_YES=1 ;;
        --no-system) ALLOW_SYSTEM=0 ;;
        --quick) MODE=quick ;;
        --no-test) MODE=none ;;
        --help|-h) sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option: $arg (try --help)"; exit 2 ;;
    esac
done

say()  { printf '\n==> %s\n' "$*"; }
ok()   { printf '    ok: %s\n' "$*"; }
warn() { printf '    WARNING: %s\n' "$*"; }
die()  { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- Python
say "Checking Python"
PY=""
for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1 &&
       "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
        PY=$cand
        break
    fi
done
if [ -z "$PY" ]; then
    die "Python 3.9 or newer is required (cocotb 2.0 needs it). Install it from your package manager or https://www.python.org/downloads/ and run this again."
fi
ok "$($PY --version 2>&1) ($(command -v "$PY"))"

# ---------------------------------------------------------------- system packages
# Work out which package manager to use, and how to run it as root.
PM=""
if   command -v apt-get >/dev/null 2>&1; then PM=apt
elif command -v dnf     >/dev/null 2>&1; then PM=dnf
elif command -v pacman  >/dev/null 2>&1; then PM=pacman
elif command -v zypper  >/dev/null 2>&1; then PM=zypper
elif command -v apk     >/dev/null 2>&1; then PM=apk
elif command -v brew    >/dev/null 2>&1; then PM=brew
fi

SUDO=""
if [ "$(id -u)" -ne 0 ] && [ "$PM" != brew ]; then
    if command -v sudo >/dev/null 2>&1; then SUDO=sudo; fi
fi

# install_pkgs <package names...>: install with the detected package manager
install_pkgs() {
    case "$PM" in
        apt)    $SUDO apt-get update && $SUDO apt-get install -y "$@" ;;
        dnf)    $SUDO dnf install -y "$@" ;;
        pacman) $SUDO pacman -S --needed --noconfirm "$@" ;;
        zypper) $SUDO zypper --non-interactive install "$@" ;;
        apk)    $SUDO apk add "$@" ;;
        brew)   brew install "$@" ;;
        *)      return 1 ;;
    esac
}

# need_system <what> <package names...>: offer to install, or explain how to
need_system() {
    local what=$1
    shift
    if [ "$ALLOW_SYSTEM" -eq 0 ]; then
        die "$what is missing. Install it (package: $*) and run this again."
    fi
    if [ -z "$PM" ]; then
        die "$what is missing and no supported package manager was found (apt, dnf, pacman, zypper, apk, brew). Install $what yourself and run this again."
    fi
    if [ "$PM" != brew ] && [ "$(id -u)" -ne 0 ] && [ -z "$SUDO" ]; then
        die "$what is missing, and installing it needs root but sudo is not available. Install it as root (package: $*) and run this again."
    fi
    if [ "$ASSUME_YES" -ne 1 ]; then
        printf '    %s is missing. Install it now with %s%s (%s)? [y/N] ' "$what" "${SUDO:+$SUDO }" "$PM" "$*"
        local reply=""
        read -r reply || reply=""
        case "$reply" in y|Y|yes|YES) ;; *) die "$what is required. Install it (package: $*) and run this again." ;; esac
    fi
    install_pkgs "$@" || die "installing $* failed; install $what yourself and run this again."
}

say "Checking Icarus Verilog"
if ! command -v iverilog >/dev/null 2>&1 || ! command -v vvp >/dev/null 2>&1; then
    need_system "Icarus Verilog (iverilog)" iverilog
fi
command -v iverilog >/dev/null 2>&1 || die "iverilog still not found after installing; check your PATH."
IVER=$(iverilog -V 2>/dev/null | head -1)
ok "$IVER"
IMAJOR=$(printf '%s' "$IVER" | sed -n 's/.*version \([0-9][0-9]*\)\..*/\1/p')
if [ -n "$IMAJOR" ] && [ "$IMAJOR" -lt 11 ]; then
    warn "Icarus Verilog $IMAJOR is old; cocotb 2.0 needs 11 or newer. If the tests fail to build, upgrade it (https://github.com/steveicarus/iverilog)."
fi

# ---------------------------------------------------------------- virtual environment
say "Creating the Python environment (.venv)"
if [ -x .venv/bin/python ] && ! .venv/bin/python -c 'import sys' >/dev/null 2>&1; then
    warn ".venv is broken (probably copied from another machine); recreating it"
    rm -rf .venv
fi
if [ ! -x .venv/bin/python ]; then
    VENV_LOG=$(mktemp)
    if ! "$PY" -m venv .venv 2>"$VENV_LOG"; then
        rm -rf .venv
        if [ "$PM" = apt ]; then
            say "python3-venv is missing; installing it"
            need_system "the Python venv module" python3-venv
            "$PY" -m venv .venv || die "could not create .venv (see above)."
        else
            cat "$VENV_LOG" >&2
            rm -f "$VENV_LOG"
            die "could not create a virtual environment with '$PY -m venv'."
        fi
    fi
fi
rm -f "${VENV_LOG:-}"
ok "$(.venv/bin/python --version 2>&1)"

say "Installing Python packages (test/requirements.txt)"
.venv/bin/python -m pip install --quiet --upgrade pip || warn "could not upgrade pip; continuing with the one that came with Python"
.venv/bin/python -m pip install --quiet -r test/requirements.txt ||
    die "pip could not install test/requirements.txt (network problem?). Fix that and run this again; it is safe to repeat."
.venv/bin/python -c 'import cocotb, pytest; print("    ok: cocotb", cocotb.__version__, "and pytest", pytest.__version__)' ||
    die "the packages installed but do not import."

# ---------------------------------------------------------------- checks
case "$MODE" in
    none)
        say "Installed. Run the checks any time with:  bash scripts/check.sh"
        exit 0
        ;;
    quick)
        say "Running the model self-checks (quick)"
        .venv/bin/python tools/pbsim.py || die "the model self-checks failed."
        .venv/bin/python tools/pbhost.py || die "the host driver self-test failed."
        say "Quick checks passed. For the full RTL simulations run:  bash scripts/check.sh"
        exit 0
        ;;
esac

say "Running every check (model self-checks, then the RTL simulations; this takes several minutes)"
if bash scripts/check.sh; then
    say "Done. Everything is installed and every check passed."
    echo "    Run the checks again any time:  bash scripts/check.sh"
    echo "    Individual tests and waveforms: see test/README.md"
    exit 0
fi
die "some checks failed (output above). Please open an issue and paste it."
