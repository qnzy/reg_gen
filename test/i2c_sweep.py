#!/usr/bin/env python3
"""I2C slave timing characterisation.

Runs i2c_if_tb.v over a grid of parameters, every sys_clk phase, and
asserts the limits documented in if/i2c_slave.v (T = sys_clk period):

  1. Zero-hold SDA with the slave seeing SCL up to HOLD_CYC*T late passes.
  2. A START with tHD;STA > (HOLD_CYC+1)*T is recognised.
  3. sys_clk = 8 x SCL works for HOLD_CYC <= 2 (the BFM's tHD;STA is
     half an SCL period, i.e. 4 T at 8x).

Also prints the measured boundaries so a change in them is visible.
Not part of 'make test'; run with 'make i2c-sweep'.
"""
import subprocess, sys

T = 10  # ns, i2c_if_tb default SYS_HALF = 5
SRC = ["../if/i2c_slave.v", "regs_if.v", "i2c_if_tb.v"]


def passes(**p):
    args = []
    for k, v in p.items():
        args += ["-P", f"i2c_if_tb.{k}={v}"]
    subprocess.run(["iverilog", "-g2005", *args, "-o", "sweep.sim", *SRC],
                   check=True)
    out = subprocess.run(["vvp", "sweep.sim"], stdout=subprocess.PIPE,
                         universal_newlines=True).stdout   # Python 3.6
    return "PASS:" in out


def all_phases(**p):
    return all(passes(PHASE=ph, **p) for ph in range(T))


fails = 0


def check(cond, msg):
    global fails
    print(f"  {'ok' if cond else 'FAIL'}: {msg}")
    if not cond:
        fails += 1


for h in (1, 2, 3, 4):
    check(all_phases(HOLD_CYC=h, HOLD=0, SKEW=h * T),
          f"HOLD_CYC={h}: zero hold, SCL skew {h * T} ns")
    check(all_phases(HOLD_CYC=h, THD_STA=(h + 1) * T + 1),
          f"HOLD_CYC={h}: tHD;STA {(h + 1) * T + 1} ns")
    # measured boundaries, informational
    sk = h * T
    while sk < (h + 2) * T and all_phases(HOLD_CYC=h, HOLD=0, SKEW=sk + 1):
        sk += 1
    print(f"      measured: max skew {sk} ns")

for h in (1, 2):
    q = 8 * T // 4
    check(all_phases(HOLD_CYC=h, Q=q) and all_phases(HOLD_CYC=h, Q=q, HOLD=0),
          f"HOLD_CYC={h}: sys_clk = 8 x SCL, default and zero hold")

if fails:
    print(f"FAIL: {fails} I2C timing check(s) failed.")
    sys.exit(1)
print("PASS: I2C timing limits hold.")
