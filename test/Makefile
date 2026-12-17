#!/usr/bin/make -f
# reg_gen.py test suite
# Run:  make test        -- run all configurations
#       make lint        -- yosys + C99 header checks (needs yosys, gcc)
#       make serial-sweep -- serial slaves at the documented pulse widths
#                           and with late SDA, ten phases each (in 'test')
#       make i2c-sweep   -- I2C timing characterisation (slow)
#       make clean       -- remove generated files
#       make waves-XXX   -- open waveform for config XXX

GEN     = python3 ../reg_gen.py
IV      = iverilog -Wall -g2005
VVP     = vvp

# Test configurations: name, csv, data-width, extra-flags
# Format: target_csv_dw_flags
CONFIGS = \
	regs_8s_simple \
	regs_8a_apb \
	regs_8s_sync \
	regs_32s_simple \
	regs_32a_apb \
	regs_32s_sync \
	regs_16s_simple_base \
	regs_16a_apb_stride \
	regs_8s_level

.PHONY: test clean errors lint indep indep-apb serial serial-sweep i2c-sweep mutate $(CONFIGS)

test: $(CONFIGS) indep indep-apb serial serial-sweep errors
	@echo ""
	@echo "========================================"
	@echo " All configurations passed."
	@echo "========================================"

# --- 8-bit simple ---
regs_8s_simple: test_all.csv
	@echo "==== 8-bit simple ===="
	$(GEN) $< $@ --testbench --c-header --vh-include
	$(IV) -o $@.sim $@.v $@_tb.v
	$(VVP) $@.sim | tee $@.log
	@grep -q "PASS" $@.log

# --- 8-bit APB ---
regs_8a_apb: test_all.csv
	@echo "==== 8-bit APB ===="
	$(GEN) $< $@ --apb --testbench --c-header --vh-include
	$(IV) -o $@.sim $@.v $@_tb.v
	$(VVP) $@.sim | tee $@.log
	@grep -q "PASS" $@.log

# --- 8-bit sync ---
regs_8s_sync: test_all.csv
	@echo "==== 8-bit sync ===="
	$(GEN) $< $@ --sync --testbench
	$(IV) -o $@.sim $@.v $@_tb.v
	$(VVP) $@.sim | tee $@.log
	@grep -q "PASS" $@.log

# --- 32-bit simple ---
regs_32s_simple: test_32bit.csv
	@echo "==== 32-bit simple ===="
	$(GEN) $< $@ --data-width 32 --addr-width 12 --testbench --c-header --vh-include
	$(IV) -o $@.sim $@.v $@_tb.v
	$(VVP) $@.sim | tee $@.log
	@grep -q "PASS" $@.log

# --- 32-bit APB ---
regs_32a_apb: test_32bit.csv
	@echo "==== 32-bit APB ===="
	$(GEN) $< $@ --data-width 32 --addr-width 12 --apb --testbench --c-header --vh-include
	$(IV) -o $@.sim $@.v $@_tb.v
	$(VVP) $@.sim | tee $@.log
	@grep -q "PASS" $@.log

# --- 32-bit sync ---
regs_32s_sync: test_32bit.csv
	@echo "==== 32-bit sync ===="
	$(GEN) $< $@ --data-width 32 --addr-width 12 --sync --testbench
	$(IV) -o $@.sim $@.v $@_tb.v
	$(VVP) $@.sim | tee $@.log
	@grep -q "PASS" $@.log

# --- 16-bit simple with base address ---
regs_16s_simple_base: test_16bit.csv
	@echo "==== 16-bit simple, base=0x20 ===="
	$(GEN) $< $@ --data-width 16 --addr-width 12 --base-addr 0x20 --testbench
	$(IV) -o $@.sim $@.v $@_tb.v
	$(VVP) $@.sim | tee $@.log
	@grep -q "PASS" $@.log

# --- 16-bit APB with non-default stride ---
regs_16a_apb_stride: test_16bit.csv
	@echo "==== 16-bit APB, stride=4 ===="
	$(GEN) $< $@ --data-width 16 --apb --addr-stride 4 --testbench
	$(IV) -o $@.sim $@.v $@_tb.v
	$(VVP) $@.sim | tee $@.log
	@grep -q "PASS" $@.log

# --- Waveform viewing ---
waves-%: %.vcd
	gtkwave $< &

clean:
	# NOTE: indep_tb.v is checked in -- do not use a blanket 'rm -f *.v'
	rm -f $(CONFIGS:%=%.v) $(CONFIGS:%=%_tb.v) regs_indep.v regs_indep_apb.v regs_if.v
	rm -f *.vh *.h *.sim *.vcd *.log
	rm -rf lint_out

# --- 8-bit simple, --pulse-mode level (all bus writes, POR, sync read) ---
regs_8s_level: test_all.csv
	@echo "==== 8-bit simple, --pulse-mode level ===="
	$(GEN) $< $@ --pulse-mode level --testbench
	$(IV) -o $@.sim $@.v $@_tb.v
	$(VVP) $@.sim | tee $@.log
	@grep -q "PASS" $@.log

# --- independent (hand-written) semantic checks -----------------------
# Expectations here are written from the specification, not derived from
# the generator, so this target can disagree with the generated
# testbenches.  It is the only test that can catch a spec-level mistake.
indep: indep.csv indep_tb.v
	@echo "==== independent semantic checks ===="
	$(GEN) indep.csv regs_indep
	$(IV) -o regs_indep.sim regs_indep.v indep_tb.v
	$(VVP) regs_indep.sim | tee regs_indep.log
	@grep -q "PASS" regs_indep.log

# --- independent APB checks (PRDATA gating, protocol phases) ----------
indep-apb: indep.csv indep_apb_tb.v
	@echo "==== independent APB checks ===="
	$(GEN) indep.csv regs_indep_apb --apb
	$(IV) -o regs_indep_apb.sim regs_indep_apb.v indep_apb_tb.v
	$(VVP) regs_indep_apb.sim | tee regs_indep_apb.log
	@grep -q "PASS" regs_indep_apb.log

# --- serial interface integration (if/spi_slave.v, if/i2c_slave.v) ----
# Hand-written master BFMs driving a generated register block: burst
# read/write with auto-increment, read side-effect accounting, and
# pad-enable gating.  These are the only tests that exercise if/*.v.
serial: if_regs.csv spi_if_tb.v i2c_if_tb.v
	@echo "==== serial interface integration ===="
	$(GEN) if_regs.csv regs_if --addr-width 7
	$(IV) -o spi_if.sim ../if/spi_slave.v regs_if.v spi_if_tb.v
	$(VVP) spi_if.sim | tee spi_if.log
	@grep -q "PASS" spi_if.log
	$(IV) -o i2c_if.sim ../if/i2c_slave.v regs_if.v i2c_if_tb.v
	$(VVP) i2c_if.sim | tee i2c_if.log
	@grep -q "PASS" i2c_if.log
	@echo "---- I2C: zero SDA hold, slave sees SCL 30 ns late (HOLD_CYC=3) ----"
	$(IV) -P i2c_if_tb.HOLD=0 -P i2c_if_tb.SKEW=30 -o i2c_if_skew.sim ../if/i2c_slave.v regs_if.v i2c_if_tb.v
	$(VVP) i2c_if_skew.sim > i2c_if_skew.log
	@grep -q "PASS" i2c_if_skew.log && echo "PASS: I2C zero-hold/skew checks passed."
	@echo "---- I2C: minimum START hold, tHD;STA = 41 ns (HOLD_CYC=3) ----"
	$(IV) -P i2c_if_tb.THD_STA=41 -P i2c_if_tb.PHASE=7 -o i2c_if_thd.sim ../if/i2c_slave.v regs_if.v i2c_if_tb.v
	$(VVP) i2c_if_thd.sim > i2c_if_thd.log
	@grep -q "PASS" i2c_if_thd.log && echo "PASS: I2C minimum tHD;STA checks passed."
	@echo "---- I2C: late SDA, data change 4 ns before SCL rises (T = 10 ns) ----"
	$(IV) -P i2c_if_tb.SETUP=4 -o i2c_if_setup.sim ../if/i2c_slave.v regs_if.v i2c_if_tb.v
	$(VVP) i2c_if_setup.sim > i2c_if_setup.log
	@grep -q "PASS" i2c_if_setup.log && echo "PASS: I2C late-SDA (setup-side) checks passed."

# --- CSV validation: every case below must be rejected ----------------
errors:
	@echo "==== error detection ===="
	@bash ./run_errors.sh

# --- static checks (not part of 'make test') --------------------------
# Yosys synth + check -assert over every CSV x interface x pulse mode and
# both serial slaves, failing on any warning; C99 compile of every
# generated header.  Separate because it needs yosys and a C compiler.
lint:
	@echo "==== lint ===="
	@bash ./lint.sh

# --- serial slaves at the documented minimum pulse widths --------------
# Asymmetric SCLK/SCL high and low times at the README table boundaries,
# plus the I2C late-SDA case, over ten sys_clk phases.  Part of 'test'.
serial-sweep: if_regs.csv spi_if_tb.v i2c_if_tb.v serial_sweep.py
	$(GEN) if_regs.csv regs_if --addr-width 7
	python3 ./serial_sweep.py

# --- I2C timing characterisation (not part of 'make test') -----------
# Sweeps HOLD_CYC against SDA/SCL skew, tHD;STA and the sys_clk/SCL
# ratio over every sys_clk phase, and asserts the limits documented in
# if/i2c_slave.v.  Takes about a minute.
i2c-sweep: if_regs.csv i2c_if_tb.v
	@echo "==== I2C timing sweep ===="
	$(GEN) if_regs.csv regs_if --addr-width 7
	python3 ./i2c_sweep.py

# --- mutation testing (not part of 'make test') -----------------------
# Injects known bugs into a copy of the generator one at a time and
# checks that some target catches each one.  Takes several minutes.
mutate:
	@echo "==== mutation testing ===="
	python3 ./mutate.py
