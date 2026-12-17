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
HDRC='reg_name,field_name,lsb,msb,access,reset,comments'

# A rejected CSV must also leave no output file behind: a fresh .v next
# to a non-zero exit would look up to date to make on the next run.
# $FLAGS lets a case run without --html (default: --html).
expect_reject() {
    local name="$1"; shift
    printf '%s\n' "$@" > "$TMP/t.csv"
    rm -f "$TMP"/tst.v "$TMP"/tst.h "$TMP"/tst.html
    local out rc
    out="$(cd "$TMP" && python3 "$GEN" t.csv tst ${FLAGS---html --c-header} 2>&1)"; rc=$?
    if [ "$rc" -eq 0 ]; then
        echo "  NOT REJECTED: $name"
        fails=$((fails + 1))
    elif ! printf '%s' "$out" | grep -q '^Error: '; then
        echo "  WRONG FAILURE (not a validation error): $name -- $out"
        fails=$((fails + 1))
    elif ls "$TMP"/tst.v "$TMP"/tst.h "$TMP"/tst.html >/dev/null 2>&1; then
        echo "  PARTIAL OUTPUT LEFT BEHIND: $name"
        fails=$((fails + 1))
    else
        echo "  rejected: $name"
    fi
}

expect_accept() {
    local name="$1"; shift
    printf '%s\n' "$@" > "$TMP/ok.csv"
    local out rc
    out="$(cd "$TMP" && python3 "$GEN" ok.csv okmod --html 2>&1)"; rc=$?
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
expect_reject "RWE enable vs RO port"     "$HDR" 'r,x,0,0,RWE,0' 'r,x_we,1,1,RO,'
# The C header and .vh fold names to upper case, so these collide there
# even though the Verilog ports they generate are distinct and legal.
expect_reject "reg names differ by case"  "$HDR" 'ctrl,a,0,0,RW,0' 'CTRL,b,1,1,RW,0'
expect_reject "field names differ by case" "$HDR" 'r,mode,0,0,RW,0' 'r,MODE,1,1,RW,0'
expect_reject "macro collision via _RST"  "$HDR" 'ctrl,x,0,0,RW,1' 'ctrl_x,y,0,0,RW,0'
# Comment column: an unquoted comma silently truncated the text before.
expect_reject "unquoted comma in comment" "$HDRC" 'r,a,0,0,RW,0,3-bit mode, HW-writable'
expect_reject "unclosed markup tag"       "$HDRC" 'r,a,0,0,RW,0,"Unclosed <b>bold"'
expect_reject "stray closing tag"         "$HDRC" 'r,a,0,0,RW,0,"Stray </i> close"'
# Markup is validated whether or not --html is requested, so adding the
# flag later cannot break a CSV that previously generated.
FLAGS="--c-header" expect_reject "unclosed tag without --html" "$HDRC" 'r,a,0,0,RW,0,"Unclosed <b>bold"'

echo "  --- must be accepted ---"
# Verilog reserved words are fine as register/field names: they are only
# ever emitted as part of a larger identifier (config_value_o), never
# standalone.  Rejecting them would break working designs.
expect_accept "keyword as register name"  "$HDR" 'config,value,0,7,RW,0xAA'
expect_accept "keyword as field name"     "$HDR" 'r,initial,0,0,RW,0'
expect_accept "underscores everywhere"    "$HDR" 'a_b_c,d_e_f,0,0,RW,0'
expect_accept "consistent upper-case names" "$HDR" 'CTRL,MODE,0,3,RW,0' 'STAT,FLAG,0,0,RO,'
expect_accept "mixed case, no collision"  "$HDR" 'Ctrl,Mode,0,3,RW,0' 'stat,flag,0,0,RO,'
expect_accept "quoted comma in comment"   "$HDRC" 'r,a,0,0,RW,0,"3-bit mode, HW-writable"'
expect_accept "whitelisted markup"        "$HDRC" 'r,a,0,0,RW,0,"Mode.<br><b>bold</b> and <br/> void"'
expect_accept "unwhitelisted tag escaped" "$HDRC" 'r,a,0,0,RW,0,"<span>x</span> and a < b"'

echo "  --- generated HTML content ---"
# Accept/reject alone cannot tell escaped output from raw passthrough:
# both exit 0.  These check what actually lands in the file.
html_check() {
    local name="$1" pattern="$2" want="$3"; shift 3
    printf '%s\n' "$@" > "$TMP/h.csv"
    (cd "$TMP" && python3 "$GEN" h.csv hmod --html >/dev/null 2>&1)
    if grep -qF -- "$pattern" "$TMP/hmod.html"; then
        found=yes
    else
        found=no
    fi
    if [ "$found" = "$want" ]; then
        echo "  ok: $name"
    else
        echo "  FAIL: $name (expected pattern present=$want, got $found)"
        fails=$((fails + 1))
    fi
}

html_check "'<' escaped in comment"     '&lt; 256'  yes "$HDRC" 'r,a,0,0,RW,0,"count < 256"'
html_check "'&' escaped in comment"     '&amp;'     yes "$HDRC" 'r,a,0,0,RW,0,"a & b"'
html_check "raw '<' never emitted"      '< 256'     no  "$HDRC" 'r,a,0,0,RW,0,"count < 256"'
html_check "<br> survives whitelist"    '<br>'      yes "$HDRC" 'r,a,0,0,RW,0,"one<br>two"'
html_check "<span> is escaped"          '&lt;span'  yes "$HDRC" 'r,a,0,0,RW,0,"<span>x</span>"'
html_check "address appears in table"   '0x00'      yes "$HDRC" 'r,a,0,0,RW,0,x'
html_check "rowspan merges register"    'rowspan="2"' yes "$HDRC" 'r,a,0,0,RW,0,x' 'r,b,1,1,RW,0,y'

echo "  --- generated C header content ---"
h_check() {
    local name="$1" pattern="$2" want="$3"; shift 3
    printf '%s\n' "$@" > "$TMP/h.csv"
    (cd "$TMP" && python3 "$GEN" h.csv hmod --c-header >/dev/null 2>&1)
    if grep -qF -- "$pattern" "$TMP/hmod.h"; then found=yes; else found=no; fi
    if [ "$found" = "$want" ]; then
        echo "  ok: $name"
    else
        echo "  FAIL: $name (expected present=$want, got $found)"
        fails=$((fails + 1))
    fi
}
h_check "RMW caution present with W1C"  'Read-modify-write' yes "$HDR" 'r,f,0,3,W1C,0'
h_check "RMW caution present with POR"  'Read-modify-write' yes "$HDR" 'r,f,0,3,RO,' 'r,,,,POR,'
h_check "RMW caution absent otherwise"  'Read-modify-write' no  "$HDR" 'r,f,0,3,RW,0'
h_check "affected register named"       ' *     r'          yes "$HDR" 'r,f,0,3,W1C,0'

# Constants are unsigned (MISRA C:2012 Rule 7.2); positions stay plain int
h_check_re() {
    local name="$1" pattern="$2" want="$3"; shift 3
    printf '%s\n' "$@" > "$TMP/h.csv"
    (cd "$TMP" && python3 "$GEN" h.csv hmod --c-header >/dev/null 2>&1)
    if grep -qE -- "$pattern" "$TMP/hmod.h"; then found=yes; else found=no; fi
    if [ "$found" = "$want" ]; then
        echo "  ok: $name"
    else
        echo "  FAIL: $name (expected present=$want, got $found)"
        fails=$((fails + 1))
    fi
}
h_check_re "ADDR has U suffix"          '_R_ADDR +0x00U$'   yes "$HDR" 'r,f,4,7,RW,0x5'
h_check_re "MSK has U suffix"           '_R_F_MSK +0xF0U$'  yes "$HDR" 'r,f,4,7,RW,0x5'
h_check_re "field RST has U suffix"     '_R_F_RST +0x5U$'   yes "$HDR" 'r,f,4,7,RW,0x5'
h_check_re "register RST has U suffix"  '_R_RST +0x50U$'    yes "$HDR" 'r,f,4,7,RW,0x5'
h_check_re "POS is plain int"           '_R_F_POS +4$'      yes "$HDR" 'r,f,4,7,RW,0x5'
h_check_re "no unsuffixed hex constant" ' 0x[0-9A-F]+$'     no  "$HDR" 'r,f,4,7,RW,0x5'
h_check_re "RO RST marked as no reset"  '_R_S_RST +0x0U +/\* RO: no reset' yes "$HDR" 'r,s,0,3,RO,'

if [ "$fails" -ne 0 ]; then
    echo "FAIL: $fails validation case(s) behaved incorrectly."
    exit 1
fi
echo "PASS: all validation cases behaved correctly."
