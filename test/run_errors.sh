#!/usr/bin/env bash
# Every CSV in the reject list below is malformed and must be rejected by
# reg_gen.py with a non-zero exit status AND an "Error:" message.  A silent
# success means a broken Verilog file would have been emitted with exit
# status 0 -- the failure mode this suite exists to prevent.
set -u

GEN="$(cd "$(dirname "$0")/.." && pwd)/reg_gen.py"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
fails=0
HDR='reg_name,field_name,lsb,msb,access,reset'

expect_reject() {
    local name="$1"; shift
    printf '%s\n' "$@" > "$TMP/t.csv"
    local out rc
    out="$(cd "$TMP" && python3 "$GEN" t.csv tst 2>&1)"; rc=$?
    if [ "$rc" -eq 0 ]; then
        echo "  NOT REJECTED: $name"
        fails=$((fails + 1))
    elif ! printf '%s' "$out" | grep -q '^Error: '; then
        echo "  WRONG FAILURE (not a validation error): $name -- $out"
        fails=$((fails + 1))
    else
        echo "  rejected: $name"
    fi
}

expect_accept() {
    local name="$1"; shift
    printf '%s\n' "$@" > "$TMP/ok.csv"
    local out rc
    out="$(cd "$TMP" && python3 "$GEN" ok.csv okmod 2>&1)"; rc=$?
    if [ "$rc" -ne 0 ]; then
        echo "  WRONGLY REJECTED: $name -- $out"
        fails=$((fails + 1))
    else
        echo "  accepted: $name"
    fi
}

echo "  --- must be rejected ---"
expect_reject "duplicate field name"      "$HDR" 'ctrl,a,0,0,RW,0' 'ctrl,a,1,1,RW,0'
expect_reject "field named rd_pulse"      "$HDR" 'irq,rd_pulse,0,0,RW,0' 'irq,,,,POR,'
expect_reject "flattened name collision"  "$HDR" 'a_b,c,1,1,RW,0' 'a,b_c,2,2,RW,0'
expect_reject "illegal char in reg name"  "$HDR" 'my-reg,x,0,0,RW,0'
expect_reject "space in field name"       "$HDR" 'r,my field,0,0,RW,0'
expect_reject "reg name starts w/ digit"  "$HDR" '1bad,x,0,0,RW,0'
expect_reject "two POR rows"              "$HDR" 'x,y,0,0,RO,' 'x,,,,POR,' 'x,,,,POR,'
expect_reject "overlapping fields"        "$HDR" 'r,a,0,3,RW,0' 'r,b,2,5,RW,0'
expect_reject "POW1 wider than 1 bit"     "$HDR" 'r,a,0,1,POW1,0'
expect_reject "RO with a reset value"     "$HDR" 'r,a,0,0,RO,1'
expect_reject "reset too wide for field"  "$HDR" 'r,a,0,1,RW,0xFF'
expect_reject "unknown access mode"       "$HDR" 'r,a,0,0,RWX,0'
# The C header and .vh fold names to upper case, so these collide there
# even though the Verilog ports they generate are distinct and legal.
expect_reject "reg names differ by case"  "$HDR" 'ctrl,a,0,0,RW,0' 'CTRL,b,1,1,RW,0'
expect_reject "field names differ by case" "$HDR" 'r,mode,0,0,RW,0' 'r,MODE,1,1,RW,0'
expect_reject "macro collision via _RST"  "$HDR" 'ctrl,x,0,0,RW,1' 'ctrl_x,y,0,0,RW,0'

echo "  --- must be accepted ---"
# Verilog reserved words are fine as register/field names: they are only
# ever emitted as part of a larger identifier (config_value_o), never
# standalone.  Rejecting them would break working designs.
expect_accept "keyword as register name"  "$HDR" 'config,value,0,7,RW,0xAA'
expect_accept "keyword as field name"     "$HDR" 'r,initial,0,0,RW,0'
expect_accept "underscores everywhere"    "$HDR" 'a_b_c,d_e_f,0,0,RW,0'
expect_accept "consistent upper-case names" "$HDR" 'CTRL,MODE,0,3,RW,0' 'STAT,FLAG,0,0,RO,'
expect_accept "mixed case, no collision"  "$HDR" 'Ctrl,Mode,0,3,RW,0' 'stat,flag,0,0,RO,'

if [ "$fails" -ne 0 ]; then
    echo "FAIL: $fails validation case(s) behaved incorrectly."
    exit 1
fi
echo "PASS: all validation cases behaved correctly."
