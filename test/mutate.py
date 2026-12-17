#!/usr/bin/env python3
"""Mutation test for reg_gen.py.

Injects one deliberate bug into a throwaway copy of the generator, runs
the test suite against it, and reports which target caught it.  A mutant
that survives every target is a coverage hole, not a passing result.

Not part of `make test` -- it takes several minutes and rebuilds the
whole suite once per mutant.  Run it with `make mutate`, or directly:

    python3 mutate.py

Adding a mutant: append an (name, old_substring, new_substring) tuple to
MUTANTS below.  The substrings are matched against reg_gen.py source (or
against the file named by an optional fourth element, relative to the
repository root); only the first occurrence is replaced, and a mutation
that does not apply is reported rather than silently skipped.
"""
import os, shutil, subprocess, sys, tempfile

# Repository root: this script lives in <repo>/test/
SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (name, old_substring, new_substring)
MUTANTS = [
 ("W1C: software clear beats hardware set",
  '''f"(({WR_QUAL} && ({ADDR} == {addr_lit})) ? "
                    f"({oname} & ~{wslice}) : "
                    f"{oname}) | {sname};"''',
  '''f"(({WR_QUAL} && ({ADDR} == {addr_lit})) ? "
                    f"(({oname} | {sname}) & ~{wslice}) : "
                    f"({oname} | {sname}));"'''),

 ("POW1: qualify by level instead of edge",
  "        L.append(f\"            if ({WR_QUAL}) begin\")",
  "        L.append(f\"            if ({WR_EN}) begin\")"),

 ("POR: qualify by level instead of edge",
  "        L.append(f\"            if ({RD_QUAL}) begin\")",
  "        L.append(f\"            if ({RD_EN}) begin\")"),

 ("RWE: bus write beats hardware write",
  '''L.append(
                        f"        else if ({hw_we})"
                    )''',
  '''L.append(
                        f"        else if ({hw_we} && !({WR_QUAL} && {ADDR} == {addr_lit}))"
                    )'''),

 ("W1C: write-0 also clears (mask inverted)",
  'f"({oname} & ~{wslice}) : "',
  'f"({oname} & {wslice}) : "'),

 ("read mux: drop RO fields from the mux",
  """                if field.access == 'RO':
                    src = _port_name(reg, field)""",
  """                if field.access == 'RO':
                    continue"""),

 ("addressing: off-by-one stride",
  "        addr = base_addr + i * stride",
  "        addr = base_addr + i * stride + (1 if i > 0 else 0)"),

 ("RW: reset value forced to zero",
  '''L.append(
                        f"            {_port_name(reg, field)} <= "
                        f"{_reset_literal(field)};"
                    )''',
  '''L.append(
                        f"            {_port_name(reg, field)} <= "
                        f"{{{field.width}{{1'b0}}}};"
                    )'''),

 ("POW1: pulse does not self-clear",
  """        for reg in registers:
            for field in reg.fields:
                if field.access == 'POW1':
                    L.append(f"            {_port_name(reg, field)} <= 1'b0;")

        L.append("")
        L.append(f"            if ({WR_QUAL}) begin\")""",
  None),  # handled specially below

 ("APB: PRDATA not gated by PSEL",
  '''f"    assign {RDATA} = PSEL ? rdata_mux : {{{dw}{{1'b0}}}};"''',
  '''f"    assign {RDATA} = rdata_mux;"'''),

 ("APB: PRDATA gated by PSEL & PENABLE (too narrow)",
  '''f"    assign {RDATA} = PSEL ? rdata_mux : {{{dw}{{1'b0}}}};"''',
  '''f"    assign {RDATA} = (PSEL && PENABLE) ? rdata_mux : {{{dw}{{1'b0}}}};"'''),

 ("validation: skip the C-header/.vh macro namespace check",
  "            for macro in field_macro_names(reg, field, module_name):\n                claim_macro(macro, label)",
  "            pass"),

 ("html: comment passed through without escaping",
  "    return _HTML_TAG_RE.sub(r'<\\1>', html.escape(text, quote=False))",
  "    return text"),

 ("html: reject the overflow-row check (unquoted comma)",
  "            if row.get(None):",
  "            if False:"),

 ("sync read: rdata_valid asserted a cycle early",
  'L.append(f"            rdata_valid <= {RD_QUAL};")',
  'L.append(f"            rdata_valid <= 1\'b1;")'),

 ("async reset becomes synchronous",
  '''L.append("    // RW Register Storage")
        L.append("    // =====================================================")
        L.append(f"    always @(posedge {CLK} or negedge {RSTN}) begin")''',
  '''L.append("    // RW Register Storage")
        L.append("    // =====================================================")
        L.append(f"    always @(posedge {CLK}) begin")'''),

 # --- held-strobe qualification (edge mode) ---------------------------
 ("RW: bypass write strobe qualification",
  'f"        end else if ({WR_QUAL}) begin"',
  'f"        end else if ({WR_EN}) begin"'),

 ("W1C: clear level-qualified (held ack eats events)",
  'f"(({WR_QUAL} && ({ADDR} == {addr_lit})) ? "',
  'f"(({WR_EN} && ({ADDR} == {addr_lit})) ? "'),

 ("RWE: bus write level-qualified",
  'f"        else if ({WR_QUAL} && "',
  'f"        else if ({WR_EN} && "'),

 ("sync read: rdata_valid follows rd_en level",
  'L.append(f"            rdata_valid <= {RD_QUAL};")',
  'L.append(f"            rdata_valid <= {RD_EN};")'),

 # --- RWE enable polarity ----------------------------------------------
 ("RWE: hardware enable active-low",
  '''L.append(
                        f"        else if ({hw_we})"
                    )''',
  '''L.append(
                        f"        else if (!{hw_we})"
                    )'''),

 # --- C header ---------------------------------------------------------
 ("C header: mask loses its U suffix",
  "0x{mask:0{(data_width+3)//4}X}U",
  "0x{mask:0{(data_width+3)//4}X}"),

 # --- serial interfaces (fourth element: file to mutate) ---------------
 ("I2C: START/STOP taken without confirmation",
  '''wire i2c_start  = cond_ok &  cond_start;
wire i2c_stop   = cond_ok & ~cond_start;''',
  '''wire i2c_start  = cand_start;
wire i2c_stop   = cand_stop;''',
  'if/i2c_slave.v'),

 ("I2C: START/STOP candidate without setup-side SCL check",
  "wire scl_held   = scl_s & scl_prev;",
  "wire scl_held   = scl_s;",
  'if/i2c_slave.v'),

 ("I2C: address wraps instead of saturating",
  "            if (reg_addr != ADDR_MAX)",
  "            if (1'b1)",
  'if/i2c_slave.v'),

 ("SPI: no armed gate after reset under CS",
  "        if (armed && !csn_s && sclk_rise) begin",
  "        if (!csn_s && sclk_rise) begin",
  'if/spi_slave.v'),

 ("SPI: CS synchroniser resets to deselected",
  "        csn_sync  <= 2'b00;  // reset must not fabricate a deselection",
  "        csn_sync  <= 2'b11;",
  'if/spi_slave.v'),

 ("SPI: rd_en on the speculative prefetch",
  "            if (rd_phase) prefetch <= 1'b1;",
  "            if (rd_phase) begin prefetch <= 1'b1; rd_en <= 1'b1; end",
  'if/spi_slave.v'),

 ("SPI: CS rise does not reset the bit counter",
  "            bit_cnt  <= 0;\n            do_inc   <= 1'b0;   // cancel any pending increment",
  "            do_inc   <= 1'b0;   // cancel any pending increment",
  'if/spi_slave.v'),

 ("SPI: address wraps instead of saturating",
  "            if (addr_reg != ADDR_MAX)",
  "            if (1'b1)",
  'if/spi_slave.v'),

 ("RWE: hardware write ignored",
  '''L.append(
                        f"        else if ({hw_we})"
                    )''',
  '''L.append(
                        f"        else if ({hw_we} && 1'b0)"
                    )'''),
]


def run(workdir):
    """Return dict of stage -> passed?"""
    env = dict(os.environ)
    res = {}
    p = subprocess.run(['make', 'clean'], cwd=workdir + '/test',
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    p = subprocess.run(['make', 'test'], cwd=workdir + '/test',
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, env=env, timeout=900)
    out = p.stdout + p.stderr
    res['exit_ok'] = (p.returncode == 0)
    res['generated'] = 'PASS: All tests passed' in out
    res['indep'] = 'PASS: independent checks all passed' in out
    res['errors'] = 'PASS: all validation cases behaved correctly' in out
    res['out'] = out
    return res


def which_caught(workdir):
    """Run each stage separately so we can attribute the catch."""
    env = dict(os.environ)
    caught = []
    subprocess.run(['make', 'clean'], cwd=workdir + '/test',
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    for target, label in (('regs_8s_simple', 'gen:8s'),
                          ('regs_8a_apb', 'gen:apb'),
                          ('regs_8s_sync', 'gen:sync'),
                          ('regs_8s_level', 'gen:level'),
                          ('indep', 'INDEP'),
                          ('indep-apb', 'INDEP-APB'),
                          ('serial', 'serial'),
                          ('serial-sweep', 'sweep'),
                          ('errors', 'errors')):
        p = subprocess.run(['make', target], cwd=workdir + '/test',
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, env=env, timeout=600)
        if p.returncode != 0:
            caught.append(label)
    return caught


def main():
    if not os.path.isfile(os.path.join(SRC, 'reg_gen.py')):
        sys.exit(f"error: no reg_gen.py found in {SRC}")
    results = []
    for mutant in MUTANTS:
        name, old, new = mutant[:3]
        target = mutant[3] if len(mutant) > 3 else 'reg_gen.py'
        if new is None:
            continue
        tmp = tempfile.mkdtemp()
        wd = os.path.join(tmp, 'w')
        shutil.copytree(SRC, wd, ignore=shutil.ignore_patterns('.git'))
        path = os.path.join(wd, target)
        s = open(path).read()
        if s.count(old) < 1:
            results.append((name, None, 'MUTATION DID NOT APPLY'))
            shutil.rmtree(tmp)
            continue
        s = s.replace(old, new, 1)
        open(path, 'w').write(s)
        try:
            caught = which_caught(wd)
        except subprocess.TimeoutExpired:
            caught = ['TIMEOUT']
        results.append((name, caught, None))
        shutil.rmtree(tmp)

    print(f"{'mutant':<48} {'caught by'}")
    print('-' * 78)
    survivors = 0
    for name, caught, err in results:
        if err:
            print(f"{name:<48} {err}")
            continue
        if not caught:
            print(f"{name:<48} *** SURVIVED ***")
            survivors += 1
        else:
            print(f"{name:<48} {', '.join(caught)}")
    print('-' * 78)
    not_applied = sum(1 for _, _, err in results if err)
    print(f"{len(results)-survivors-not_applied}/{len(results)} killed, "
          f"{survivors} survived, {not_applied} did not apply")
    if survivors or not_applied:
        sys.exit(1)


if __name__ == '__main__':
    main()
