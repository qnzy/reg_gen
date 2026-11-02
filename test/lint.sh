#!/usr/bin/env bash
# Static checks on everything the generator emits, plus if/*.v.
#
#   RTL:   every test CSV x {simple, APB, sync} x {edge, level} is
#          generated and run through Yosys (read_verilog -noautowire,
#          hierarchy -check, synth, check -assert).  Any Yosys warning
#          fails the run -- the output is warning-free today, so this
#          starts strict rather than baselining noise.
#   C:     every generated header is compiled as C99 with
#          -Wall -Wextra -pedantic -Werror, included twice to exercise
#          the include guard.
#
# Not part of 'make test': it needs yosys and a C compiler, neither of
# which the simulation suite otherwise requires.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
GEN="python3 $HERE/../reg_gen.py"
YOSYS="${YOSYS:-yosys}"
CC="${CC:-gcc}"
OUT="$HERE/lint_out"
rm -rf "$OUT"; mkdir -p "$OUT"
fails=0

# csv : data-width : addr-width
CSVS="test_all.csv:8:8 test_16bit.csv:16:12 test_32bit.csv:32:12 indep.csv:8:8 if_regs.csv:8:7"
IFACES="simple apb sync"
MODES="edge level"

yosys_check() {   # $1 = top module, rest = source files; $PARAMS optional
    local top="$1"; shift
    local tag="$top${PARAMS:+_$(echo "$PARAMS" | tr ' ' '_')}"
    local log="$OUT/$tag.yosys.log"
    local chp=""
    [ -n "${PARAMS:-}" ] && chp="chparam -set $PARAMS $top;"
    if ! "$YOSYS" -p "read_verilog -noautowire $*; $chp hierarchy -check -top $top; \
                     proc; synth -top $top; check -assert" > "$log" 2>&1; then
        echo "  FAIL: $tag (yosys error, see $log)"
        fails=$((fails + 1))
    elif grep -q -i 'warning' "$log"; then
        echo "  FAIL: $tag (yosys warnings):"
        grep -i 'warning' "$log" | sed 's/^/        /'
        fails=$((fails + 1))
    else
        echo "  ok: $tag"
    fi
}

echo "  --- generated RTL (yosys) ---"
for entry in $CSVS; do
    IFS=: read -r csv dw aw <<< "$entry"
    base="lint_$(basename "$csv" .csv)"
    for iface in $IFACES; do
        case $iface in
            simple) iflag="" ;;
            apb)    iflag="--apb" ;;
            sync)   iflag="--sync" ;;
        esac
        for mode in $MODES; do
            mod="${base}_${iface}_${mode}"
            if ! (cd "$OUT" && $GEN "$HERE/$csv" "$mod" --data-width "$dw" \
                    --addr-width "$aw" $iflag --pulse-mode "$mode" \
                    --c-header > /dev/null 2>&1); then
                echo "  FAIL: $mod (generator error)"
                fails=$((fails + 1))
                continue
            fi
            yosys_check "$mod" "$OUT/$mod.v"
        done
    done
done

echo "  --- serial interfaces (yosys) ---"
yosys_check spi_slave "$HERE/../if/spi_slave.v"
yosys_check i2c_slave "$HERE/../if/i2c_slave.v"
for hc in 2 5 16; do
    PARAMS="HOLD_CYC $hc" yosys_check i2c_slave "$HERE/../if/i2c_slave.v"
done

echo "  --- generated C headers (C99) ---"
for h in "$OUT"/*.h; do
    name="$(basename "$h")"
    printf '#include "%s"\n#include "%s"\nint main(void) { return 0; }\n' \
        "$name" "$name" > "$OUT/hdr_check.c"
    if "$CC" -std=c99 -Wall -Wextra -pedantic -Werror -I"$OUT" \
            -c "$OUT/hdr_check.c" -o /dev/null 2> "$OUT/cc.log"; then
        echo "  ok: $name"
    else
        echo "  FAIL: $name"
        sed 's/^/        /' "$OUT/cc.log"
        fails=$((fails + 1))
    fi
done

if [ "$fails" -ne 0 ]; then
    echo "FAIL: $fails lint check(s) failed."
    exit 1
fi
echo "PASS: all lint checks clean."
