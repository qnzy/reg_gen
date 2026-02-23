#!/usr/bin/make -f
# reg_gen.py test suite
# Run:  make test        -- run all configurations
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
	regs_16a_apb_stride

.PHONY: test clean $(CONFIGS)

test: $(CONFIGS)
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
	rm -f *.v *.vh *.h *.sim *.vcd *.log
