#!/usr/bin/env python3
"""
==============================================================================
Register Block Generator
==============================================================================

Reads a CSV file describing registers and fields, then generates a
Verilog-2005 compliant register block module.

Two interface modes are supported:
  - Simple (default):  clk, rst_n, addr, wr_en, rd_en, wdata, rdata
  - APB (--apb flag):  PCLK, PRESETn, PSEL, PENABLE, PWRITE, PADDR,
                        PWDATA, PRDATA, PREADY, PSLVERR

Configurable data width (--data-width, default 8):
  Supported values: 8, 16, 32.  This sets the width of the data bus
  (wdata/rdata or PWDATA/PRDATA) and the maximum field msb index.

Simple interface read behavior:
  By default the read path is purely combinational -- rdata is a
  function of addr at all times, regardless of rd_en.  The consumer
  can sample rdata whenever addr is stable; no handshake is needed.

  With --sync, the read data is registered: rdata is valid one clock
  cycle after rd_en is asserted, indicated by the rdata_valid output.
  This is useful when the register block sits on a longer timing path.
  --sync cannot be combined with --apb.

Address assignment:
  Registers are assigned addresses with a configurable stride.
  Default stride is data_width/8 (byte-addressing):
    8-bit data:  stride 1  (0x00, 0x01, 0x02, ...)
    16-bit data: stride 2  (0x00, 0x02, 0x04, ...)
    32-bit data: stride 4  (0x00, 0x04, 0x08, ...)
  Override with --addr-stride for non-standard layouts (e.g. stride 1
  for register-index addressing on a 32-bit bus).

CSV FORMAT:
    Required columns (in any order):
        reg_name, field_name, lsb, msb, access, reset

    Optional column for HTML documentation:
        comments

    Column Descriptions:
        reg_name    - Register name (empty inherits from previous row)
        field_name  - Field name within the register
        lsb         - Least significant bit index (0 to data_width-1)
        msb         - Most significant bit index (0 to data_width-1)
        access      - Access mode: RO, RW, RWE, W1C, POW1, or POR
        reset       - Reset value (decimal, hex 0x, or binary 0b)
        comments    - Optional human-readable notes

    Example CSV (8-bit):
        reg_name,field_name,lsb,msb,access,reset,comments
        control,enable,0,0,RW,0,Enable bit
        control,mode,1,3,RWE,0x5,"3-bit mode, HW-writable"
        ,interrupt_en,7,7,RW,1,Inherits 'control' register
        status,ready,0,0,RO,,Ready status flag
        status,error,1,1,RO,,Error flag
        command,start,0,0,POW1,0,Pulse on write 1
        command,stop,1,1,POW1,0,Another pulse bit
        irq_ack,,,,POR,,Read pulse for IRQ ack
        config,value,0,7,RW,0b10101010,Full 8-bit register

    Rules:
    - UTF-8 with optional BOM. Rows with only empty or whitespace-only
      cells are ignored, including spreadsheet rows containing just commas.
    - Header names must be nonempty and unique after trimming whitespace.
    - Trailing empty cells may be omitted. Required values (including
      resets for RW, RWE, W1C and POW1) must still be provided.
    - Nonempty rows with more columns than the header are rejected.
    - Keep all fields of a register together. Quote fields containing commas.
    - If reg_name is empty, it inherits from the previous register
    - First field definition must have a non-empty reg_name
    - lsb and msb are bit indices (0 to data_width-1), lsb <= msb
    - Reset values: decimal (10), hex (0x0A), or binary (0b1010)
    - RO fields: reset must be empty (no storage)
    - POW1 fields: reset must be 0
    - POR rows: field_name, lsb, msb, and reset must all be empty

ACCESS MODES:

    RO (Read-Only):
        External status inputs.
        Port:    input wire [w-1:0] <reg>_<field>_i
        Reads from input port. No storage. Reset must be empty.

    RW (Read-Write):
        Configuration/control registers.
        Port:    output reg [w-1:0] <reg>_<field>_o
        Flip-flops with async reset. Written by bus, readable.

    RWE (Read-Write External):
        RW registers also writable by hardware.
        Ports:   output reg  [w-1:0] <reg>_<field>_o
                 input  wire [w-1:0] <reg>_<field>_i
                 input  wire         <reg>_<field>_we_i
        Hardware write (we_i high) has priority over bus write.
        One always block per field for independent we_i strobes.

    W1C (Write-1-to-Clear):
        Interrupt-style status flags.
        Ports:   output reg  [w-1:0] <reg>_<field>_o
                 input  wire [w-1:0] <reg>_<field>_set_i
        Hardware sets bits via _set_i, software clears by writing 1.
        Simultaneous set and clear: HARDWARE SET WINS.  The clear mask
        is applied to the current value and the hardware set is OR'd on
        afterwards, so an event arriving in the same cycle as a clearing
        write is not lost.  Software can only clear flags it has already
        had the chance to observe.

    POW1 (Pulse on Write 1):
        Self-clearing command strobes. Must be exactly 1 bit wide.
        Port:    output reg <reg>_<field>_p_o
        Pulses high for exactly 1 cycle per write transaction, driven by
        a rising-edge detect on the write strobe, so holding wr_en high
        cannot produce repeated pulses. Reads as 0. Reset must be 0.

    POR (Pulse on Read):
        Whole-register side effect on read.
        Port:    output reg <reg>_rd_pulse_o
        field_name, lsb, msb, and reset must all be empty (POR is a
        register-level attribute, not a field).
        Max one per register.
        Pulses high for exactly 1 cycle per read transaction (rising-edge
        detect on rd_en). Does not affect read data.
        Can coexist with other fields (RO, RW, RWE, W1C).

NAME VALIDATION:
    Register and field names must match [A-Za-z_][A-Za-z0-9_]*.
    Verilog-2005 reserved words ARE allowed: a name only ever appears as
    part of a larger identifier, so a register named 'config' yields the
    perfectly legal port 'config_value_o'.  Only the module name, which
    is emitted standalone, is checked against the keyword list.

    Ports are named <reg>_<field>_<suffix> and C-header / .vh macros are
    named <MODULE>_<REG>_<FIELD>_<SUFFIX>, so both namespaces are flat.
    The generator rejects:
      - duplicate field names within one register
      - any two fields producing the same port name (e.g. register
        'a_b' field 'c' vs register 'a' field 'b_c')
      - port names colliding with bus or internal signals
      - the field name 'rd_pulse' (reserved for POR)
      - names that collide once folded to upper case for the C header
        or .vh, which is case-insensitive where the Verilog is not
        (e.g. registers 'ctrl' and 'CTRL')

SOFTWARE ACCESS:
    A read-modify-write is only safe for RO, RW and RWE.  Reading a W1C
    register is normal; the hazard is writing back a value that came
    from a read, since writing 1 to a W1C bit clears it.  An RMW meant
    to update some other field in the same register acknowledges every
    flag that was set at the time of the read.  Acknowledging by writing
    back exactly the bits observed is safe.  A read of a POR register is
    a side effect, so an RMW there fires the read pulse as well.  POW1
    is safe under RMW only because it reads as 0.
    See README.md, "Software access patterns".

COMMAND-LINE USAGE:
    python reg_gen.py <csv_file> <module_name> [options]

    Required Arguments:
        csv_file      Path to input CSV file
        module_name   Name of generated Verilog module

    Optional Arguments:
        --apb               Generate APB slave interface (default: simple)
        --sync              Registered read output (simple only, adds rdata_valid)
        --data-width WIDTH  Data bus width: 8, 16, or 32 (default: 8)
        --base-addr ADDR    Base address (default: 0x00). Hex or decimal.
        --addr-width WIDTH  Address bus width in bits (default: 8, range: 1-32)
        --addr-stride N     Address stride in bytes (default: data_width/8)
        --output FILE       Output file (default: <module_name>.v)
        --c-header [FILE]   Generate C header (default name: <module_name>.h)
        --vh-include [FILE] Generate Verilog include (default: <module_name>.vh)
        --html [FILE]       Generate HTML register map (default: <module_name>.html)
        --testbench [FILE]  Generate self-checking testbench (default: <module_name>_tb.v)

    Examples:
        python reg_gen.py regs.csv my_regs
        python reg_gen.py regs.csv my_regs --apb
        python reg_gen.py regs.csv my_regs --data-width 32 --addr-width 12
        python reg_gen.py regs.csv my_regs --apb --data-width 16 --base-addr 0x80

==============================================================================
"""

import csv
import html
import re
import sys
import argparse
from collections import OrderedDict


# ============================================================================
# Data model
# ============================================================================

VALID_ACCESS = ('RO', 'RW', 'RWE', 'W1C', 'POW1', 'POR')
VALID_DATA_WIDTHS = (8, 16, 32)

# Legal Verilog simple identifier (escaped identifiers are not accepted).
IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

# Verilog-2005 reserved words (IEEE 1364-2005, Annex B).
VERILOG_KEYWORDS = frozenset("""
always and assign automatic begin buf bufif0 bufif1 case casex casez cell
cmos config deassign default defparam design disable edge else end endcase
endconfig endfunction endgenerate endmodule endprimitive endspecify endtable
endtask event for force forever fork function generate genvar highz0 highz1
if ifnone incdir include initial inout input instance integer join large
liblist library localparam macromodule medium module nand negedge nmos nor
noshowcancelled not notif0 notif1 or output parameter pmos posedge primitive
pull0 pull1 pulldown pullup pulsestyle_ondetect pulsestyle_onevent rcmos real
realtime reg release repeat rnmos rpmos rtran rtranif0 rtranif1 scalared
showcancelled signed small specify specparam strong0 strong1 supply0 supply1
table task time tran tranif0 tranif1 tri tri0 tri1 triand trior trireg
unsigned use uwire vectored wait wand weak0 weak1 while wire wor xnor xor
""".split())

# Internal / bus signal names the generator emits.  A user-supplied port name
# must not collide with any of these.  Both interface variants are listed
# unconditionally so that one CSV is portable across --apb and --sync.
RESERVED_SIGNALS = frozenset([
    # simple interface
    'clk', 'rst_n', 'addr', 'wr_en', 'rd_en', 'wdata', 'rdata', 'rdata_valid',
    # APB interface
    'PCLK', 'PRESETn', 'PSEL', 'PENABLE', 'PWRITE', 'PADDR', 'PWDATA',
    'PRDATA', 'PREADY', 'PSLVERR', 'apb_write', 'apb_read',
    # generator internals
    'rdata_mux', 'wr_en_d', 'rd_en_d', 'wr_stb', 'rd_stb',
])

# Field name reserved for the POR register-level attribute.
RESERVED_FIELD_NAMES = frozenset(['rd_pulse'])


def check_name_chars(name, what):
    """Raise ValueError unless `name` can be part of a Verilog identifier.

    Register and field names are only ever emitted as components of a
    larger identifier (<reg>_<field>_<suffix>), so they are checked for
    legal characters but NOT against the keyword list -- 'config' is a
    reserved word, but 'config_value_o' is a perfectly good port name.
    """
    if not IDENT_RE.match(name):
        raise ValueError(
            f"{what} '{name}' is not usable in a Verilog identifier "
            f"(must match [A-Za-z_][A-Za-z0-9_]*)"
        )


def check_identifier(name, what):
    """Raise ValueError unless `name` is a usable standalone identifier."""
    check_name_chars(name, what)
    if name in VERILOG_KEYWORDS:
        raise ValueError(
            f"{what} '{name}' is a Verilog-2005 reserved word"
        )


class Field:
    """A single bit-field within a register."""

    def __init__(self, name, lsb, msb, access, reset, data_width,
                 comment=''):
        self.name = name
        self.access = access.upper()
        self._data_width = data_width
        self.comment = comment

        # POR: bit range is always full register width
        if self.access == 'POR':
            self.lsb = 0
            self.msb = data_width - 1
        else:
            self.lsb = int(lsb)
            self.msb = int(msb)

        self.reset = self._parse_reset(reset)
        self.width = self.msb - self.lsb + 1
        self._validate()

    # ------------------------------------------------------------------
    @staticmethod
    def _parse_reset(val):
        """Parse reset value from string (decimal, hex, binary)."""
        s = str(val).strip()
        try:
            if s.startswith(('0x', '0X')):
                return int(s, 16)
            elif s.startswith(('0b', '0B')):
                return int(s, 2)
            else:
                return int(s, 10)
        except ValueError:
            raise ValueError(f"Invalid reset value: '{s}'")

    # ------------------------------------------------------------------
    def _validate(self):
        dw = self._data_width
        if self.lsb < 0 or self.lsb > dw - 1:
            raise ValueError(
                f"Field '{self.name}': lsb {self.lsb} out of range "
                f"[0,{dw - 1}]"
            )
        if self.msb < 0 or self.msb > dw - 1:
            raise ValueError(
                f"Field '{self.name}': msb {self.msb} out of range "
                f"[0,{dw - 1}]"
            )
        if self.lsb > self.msb:
            raise ValueError(
                f"Field '{self.name}': lsb ({self.lsb}) > msb ({self.msb})"
            )
        if self.access not in VALID_ACCESS:
            raise ValueError(
                f"Field '{self.name}': invalid access '{self.access}', "
                f"must be one of {VALID_ACCESS}"
            )
        if self.access == 'POW1' and self.width != 1:
            raise ValueError(
                f"Field '{self.name}': POW1 must be exactly 1 bit wide"
            )
        # Check reset value fits
        max_val = (1 << self.width) - 1
        if self.reset < 0 or self.reset > max_val:
            raise ValueError(
                f"Field '{self.name}': reset value {self.reset} does not fit "
                f"in {self.width} bits (max {max_val})"
            )


class Register:
    """A register containing one or more Fields."""

    def __init__(self, name, data_width):
        self.name = name
        self.fields = []
        self.address = None
        self.has_por = False
        self._used_bits = set()
        self._data_width = data_width

    def add_field(self, field):
        """Add field with overlap, name and constraint checking."""
        if field.access == 'POR':
            if self.has_por:
                raise ValueError(
                    f"Register '{self.name}': multiple POR fields not allowed"
                )
        else:
            for existing in self.fields:
                if existing.name == field.name:
                    raise ValueError(
                        f"Register '{self.name}': duplicate field name "
                        f"'{field.name}'"
                    )

        if field.access != 'POR':
            for bit in range(field.lsb, field.msb + 1):
                if bit in self._used_bits:
                    raise ValueError(
                        f"Register '{self.name}': bit {bit} already used "
                        f"(field '{field.name}')"
                    )
                self._used_bits.add(bit)

        if field.access == 'POR':
            self.has_por = True

        self.fields.append(field)


# ============================================================================
# CSV parsing
# ============================================================================

REQUIRED_COLUMNS = ('reg_name', 'field_name', 'lsb', 'msb', 'access', 'reset')


def _csv_rows(stream):
    """Validate records before mapping names to values. Keep quoted newlines."""
    reader = csv.reader(stream, skipinitialspace=True, strict=True)
    header = None
    try:
        for values in reader:
            # Check complete records so blank lines and commas inside
            # quoted multiline comments are preserved.
            if not any(value.strip() for value in values):
                continue
            where = f"{stream.name}, line {reader.line_num}"
            if header is None:
                header = [name.strip() for name in values]
                if len(header) == 1 and (';' in header[0] or '\t' in header[0]):
                    raise ValueError(f"{where}: expected comma-delimited CSV")
                seen = set()
                for i, name in enumerate(header, 1):
                    if not name:
                        raise ValueError(f"{where}: empty column name at position {i}")
                    if name in seen:
                        raise ValueError(f"{where}: duplicate column name {name!r}")
                    seen.add(name)
                missing = [name for name in REQUIRED_COLUMNS if name not in seen]
                if missing:
                    raise ValueError(f"{where}: missing required CSV columns {missing}")
                continue

            if len(values) > len(header):
                raise ValueError(
                    f"{where}: expected at most {len(header)} columns, got "
                    f"{len(values)}. Quote fields containing commas."
                )
            # Spreadsheet exports can omit trailing empty cells.
            values.extend([""] * (len(header) - len(values)))
            yield where, dict(zip(header, values))
    except UnicodeDecodeError as exc:
        raise ValueError(f"{stream.name}: invalid UTF-8 ({exc.reason})") from None
    except csv.Error as exc:
        raise ValueError(
            f"{stream.name}, line {reader.line_num}: malformed CSV: {exc}"
        ) from None

    if header is None:
        raise ValueError(f"{stream.name}: CSV file is empty (no header)")


def parse_csv(csv_file, data_width):
    """Parse CSV and return ordered list of Register objects."""
    registers = OrderedDict()
    current_reg_name = None

    with open(csv_file, 'r', encoding='utf-8-sig', newline='') as f:
        for where, row in _csv_rows(f):
            reg_name = (row.get('reg_name') or '').strip()

            if reg_name:
                try:
                    check_name_chars(reg_name, 'register name')
                except ValueError as e:
                    raise ValueError(f"{where}: {e}")
                if reg_name != current_reg_name and reg_name in registers:
                    raise ValueError(
                        f"{where}: register {reg_name!r} appears non-contiguously. "
                        "Keep all fields of each register together."
                    )
                current_reg_name = reg_name
            elif current_reg_name is None:
                raise ValueError(
                    f"{where}: first field must have a non-empty reg_name"
                )
            reg_name = current_reg_name

            if reg_name not in registers:
                registers[reg_name] = Register(reg_name, data_width)

            field_name = (row.get('field_name') or '').strip()
            access = (row.get('access') or '').strip()
            reset_str = (row.get('reset') or '').strip()

            comment = (row.get('comments') or '').strip()
            # Checked here, not only when --html is requested, so that
            # adding --html later cannot break a CSV that worked.
            check_comment_markup(comment, f"{where}")

            lsb_str = (row.get('lsb') or '').strip()
            msb_str = (row.get('msb') or '').strip()

            access_up = access.upper()

            if access_up == 'POR':
                # POR: field_name, lsb, msb, reset must be empty
                if field_name:
                    raise ValueError(
                        f"{where}: POR must have empty "
                        f"field_name (POR is a register-level attribute)"
                    )
                if lsb_str or msb_str:
                    raise ValueError(
                        f"{where}: POR must have empty "
                        f"lsb and msb (range is always [0:{data_width-1}])"
                    )
                if reset_str:
                    raise ValueError(
                        f"{where}: POR must have empty "
                        f"reset (no storage)"
                    )
                lsb = None
                msb = None
                reset_str = '0'  # internal default, not user-visible
                field_name = 'rd_pulse'  # internal name
            else:
                if not field_name:
                    raise ValueError(
                        f"{where}: field_name cannot be empty"
                    )
                try:
                    check_name_chars(field_name, 'field name')
                except ValueError as e:
                    raise ValueError(f"{where}: {e}")
                if field_name in RESERVED_FIELD_NAMES:
                    raise ValueError(
                        f"{where}: field name '{field_name}' is "
                        f"reserved by the generator (POR port name)"
                    )
                try:
                    lsb = int(lsb_str)
                    msb = int(msb_str)
                except ValueError:
                    raise ValueError(
                        f"{where}: lsb/msb must be integers"
                    )

                if access_up == 'RO':
                    if reset_str:
                        raise ValueError(
                            f"{where}: RO field '{field_name}' must "
                            f"have empty reset (no storage)"
                        )
                    reset_str = '0'  # internal default
                elif access_up == 'POW1':
                    if not reset_str:
                        raise ValueError(
                            f"{where}: POW1 field '{field_name}' must "
                            f"have reset = 0"
                        )
                    try:
                        rst_val = int(reset_str, 0)
                    except ValueError:
                        raise ValueError(
                            f"{where}: POW1 field '{field_name}' must "
                            f"have reset = 0"
                        )
                    if rst_val != 0:
                        raise ValueError(
                            f"{where}: POW1 field '{field_name}' must "
                            f"have reset = 0 (got {reset_str})"
                        )
                else:
                    # RW, W1C: reset is required
                    if not reset_str:
                        raise ValueError(
                            f"{where}: field '{field_name}' requires "
                            f"a reset value"
                        )

            try:
                field = Field(field_name, lsb, msb, access, reset_str,
                              data_width, comment)
                registers[reg_name].add_field(field)
            except ValueError as e:
                raise ValueError(f"{where}: {e}")

    if not registers:
        raise ValueError(f"{csv_file}: CSV file contains no register definitions")

    return list(registers.values())


def field_port_names(reg, field):
    """Return every port name generated for one field."""
    if field.access == 'RO':
        return [f"{reg.name}_{field.name}_i"]
    if field.access == 'RW':
        return [f"{reg.name}_{field.name}_o"]
    if field.access == 'RWE':
        return [f"{reg.name}_{field.name}_o",
                f"{reg.name}_{field.name}_i",
                _rwe_we_name(reg, field)]
    if field.access == 'W1C':
        return [f"{reg.name}_{field.name}_o",
                f"{reg.name}_{field.name}_set_i"]
    if field.access == 'POW1':
        return [f"{reg.name}_{field.name}_p_o"]
    if field.access == 'POR':
        return [f"{reg.name}_rd_pulse_o"]
    return []


def field_macro_names(reg, field, module_name):
    """Return the C-header / .vh identifiers generated for one field."""
    base = f"{module_name}_{reg.name}_{field.name}".upper()
    return [f"{base}_MSK", f"{base}_POS", f"{base}_RST"]


def register_macro_names(reg, module_name):
    """Return the C-header / .vh identifiers generated for one register."""
    base = f"{module_name}_{reg.name}".upper()
    return [f"{base}_ADDR", f"{base}_RST"]


def validate_names(registers, module_name):
    """Check that no two fields produce the same generated identifier.

    Two namespaces are checked.

    Verilog port names flatten register and field names into
    <reg>_<field>_<suffix>, so distinct CSV rows can still collide --
    e.g. register 'a_b' field 'c' and register 'a' field 'b_c'.

    C-header and .vh identifiers flatten the same way but additionally
    fold case, so they can collide where the Verilog does not.
    Registers named 'ctrl' and 'CTRL' produce distinct, legal Verilog
    ports while emitting duplicate #defines with different values.  A
    duplicate localparam is a Verilog compile error; a duplicate #define
    is only a warning and the last definition silently wins, which is
    the quieter and more dangerous of the two.

    Both namespaces are validated unconditionally, whether or not
    --c-header / --vh-include were requested, so that adding those flags
    to an existing invocation cannot turn a working CSV into a broken
    one.
    """
    check_identifier(module_name, 'module name')

    owners = {}
    macros = {}

    def claim_macro(name, label):
        if name in macros:
            raise ValueError(
                f"C header / .vh identifier collision: '{name}' is generated "
                f"by both {macros[name]} and {label} -- these identifiers "
                f"fold register and field names to upper case"
            )
        macros[name] = label

    for reg in registers:
        for macro in register_macro_names(reg, module_name):
            claim_macro(macro, f"register '{reg.name}'")

        for field in reg.fields:
            label = f"{reg.name}.{field.name} ({field.access})"
            for port in field_port_names(reg, field):
                check_identifier(port, 'generated port name')
                if port in RESERVED_SIGNALS:
                    raise ValueError(
                        f"{label} generates port '{port}', which collides "
                        f"with a bus or internal signal name"
                    )
                if port in owners:
                    raise ValueError(
                        f"port name collision: '{port}' is generated by both "
                        f"{owners[port]} and {label}"
                    )
                owners[port] = label

            # POR is a register-level attribute and emits no field macros
            if field.access == 'POR':
                continue
            for macro in field_macro_names(reg, field, module_name):
                claim_macro(macro, label)


def assign_addresses(registers, base_addr, addr_width, stride):
    """Assign addresses with given stride."""
    max_addr = (1 << addr_width) - 1

    for i, reg in enumerate(registers):
        addr = base_addr + i * stride
        if addr > max_addr:
            raise ValueError(
                f"Register '{reg.name}': address 0x{addr:X} exceeds "
                f"{addr_width}-bit address space (max 0x{max_addr:X})"
            )
        reg.address = addr


# ============================================================================
# Verilog generation helpers
# ============================================================================

def _addr_literal(addr, addr_width):
    """Format an address as a Verilog literal, e.g. 8'h0A."""
    hex_digits = (addr_width + 3) // 4
    return f"{addr_width}'h{addr:0{hex_digits}X}"


def _reset_literal(field):
    """Format a reset value as a Verilog literal."""
    if field.width == 1:
        return f"1'b{field.reset}"
    hex_digits = (field.width + 3) // 4
    return f"{field.width}'h{field.reset:0{hex_digits}X}"


def _bit_select(field):
    """Return Verilog bit-select for a field, e.g. [3:1] or [0]."""
    if field.width == 1:
        return f"[{field.lsb}]"
    return f"[{field.msb}:{field.lsb}]"


def _port_name(reg, field):
    """Return the external port name for a field."""
    if field.access == 'RO':
        return f"{reg.name}_{field.name}_i"
    elif field.access in ('RW', 'RWE', 'W1C'):
        return f"{reg.name}_{field.name}_o"
    elif field.access == 'POW1':
        return f"{reg.name}_{field.name}_p_o"
    elif field.access == 'POR':
        return f"{reg.name}_rd_pulse_o"
    return f"{reg.name}_{field.name}"


# ============================================================================
# Verilog code generation
# ============================================================================

def _rwe_hw_pattern(field):
    """Hardware-write test value for an RWE field: alternating bits with
    bit 0 clear, so it never equals the all-ones bus value the generated
    testbench writes first (for a 1-bit field it is 0)."""
    return 0xAAAAAAAA & ((1 << field.width) - 1)


def _rwe_we_name(reg, field):
    """Active-high hardware write enable port of an RWE field.

    Active-high so that the usual tie-off of an unused input (0) leaves
    the bus in control.  An active-low enable tied to 0 would make the
    field permanently hardware-owned and silently ignore bus writes.
    """
    return f"{reg.name}_{field.name}_we_i"


def generate_verilog(registers, module_name, addr_width, data_width, stride,
                     apb=False, sync=False, pulse_mode='edge'):
    """Generate complete Verilog-2005 module.

    Args:
        registers:   list of Register objects with .address set
        module_name: Verilog module name
        addr_width:  address bus width in bits
        data_width:  data bus width in bits (8, 16, or 32)
        stride:      address stride in bytes
        apb:         if True, generate APB interface; else simple interface
        sync:        if True, register the read data output (simple only)
        pulse_mode:  'edge' -> all bus writes, POR and the sync
                     read capture are qualified by a rising-edge detect
                     on the strobe (one update per transaction, assumes
                     the strobe returns low between transactions);
                     'level' -> qualified by the raw strobe level (one
                     update per cycle the strobe is high).

    Returns:
        Complete Verilog source as a string.
    """
    L = []  # output lines

    # -- signal name mapping depending on interface ---------------------
    if apb:
        CLK     = 'PCLK'
        RSTN    = 'PRESETn'
        ADDR    = 'PADDR'
        WDATA   = 'PWDATA'
        RDATA   = 'PRDATA'
        WR_EN   = 'apb_write'
        RD_EN   = 'apb_read'
        iface   = 'APB'
    else:
        CLK     = 'clk'
        RSTN    = 'rst_n'
        ADDR    = 'addr'
        WDATA   = 'wdata'
        RDATA   = 'rdata'
        WR_EN   = 'wr_en'
        RD_EN   = 'rd_en'
        iface   = 'Simple (sync)' if sync else 'Simple'

    dw = data_width
    dw_msb = dw - 1

    # ==================================================================
    # File header
    # ==================================================================
    L.append("//==============================================================================")
    L.append(f"// Module: {module_name}")
    L.append(f"// Interface: {iface}")
    L.append(f"// Data width: {dw} bits, address stride: {stride}")
    L.append(f"// Strobe qualification (all bus writes, POR, sync read): {pulse_mode}")
    L.append("// Generated by: reg_gen.py -- DO NOT EDIT")
    L.append("//==============================================================================")
    L.append("//")
    L.append("// Register Map:")
    L.append("//")
    for reg in registers:
        L.append(
            f"//   {_addr_literal(reg.address, addr_width)} - {reg.name}"
        )
        for field in reg.fields:
            bs = _bit_select(field)
            if field.access == 'POR':
                L.append(f"//     {bs:>5s} {field.name} ({field.access}) "
                         f"- Pulse on Read")
            elif field.access == 'RO':
                L.append(f"//     {bs:>5s} {field.name} ({field.access}) "
                         f"- input, no storage")
            else:
                L.append(f"//     {bs:>5s} {field.name} ({field.access}) "
                         f"reset={_reset_literal(field)}")
    L.append("//")
    L.append("//==============================================================================")
    L.append("")
    L.append("`timescale 1ns / 1ps")
    L.append("")

    # ==================================================================
    # Module declaration
    # ==================================================================
    L.append(f"module {module_name} (")

    if apb:
        L.append("    // APB Interface")
        L.append(f"    input  wire               {CLK},")
        L.append(f"    input  wire               {RSTN},")
        L.append( "    input  wire               PSEL,")
        L.append( "    input  wire               PENABLE,")
        L.append( "    input  wire               PWRITE,")
        L.append(f"    input  wire [{addr_width-1:>2d}:0]         {ADDR},")
        L.append(f"    input  wire [{dw_msb:>2d}:0]         {WDATA},")
        L.append(f"    output wire [{dw_msb:>2d}:0]         {RDATA},")
        L.append( "    output wire               PREADY,")
        L.append( "    output wire               PSLVERR,")
    else:
        L.append("    // Bus Interface")
        L.append(f"    input  wire               {CLK},")
        L.append(f"    input  wire               {RSTN},")
        L.append(f"    input  wire [{addr_width-1:>2d}:0]         {ADDR},")
        L.append(f"    input  wire               {WR_EN},")
        L.append(f"    input  wire               {RD_EN},")
        L.append(f"    input  wire [{dw_msb:>2d}:0]         {WDATA},")
        if sync:
            L.append(f"    output reg  [{dw_msb:>2d}:0]         {RDATA},")
            L.append(f"    output reg                rdata_valid,")
        else:
            L.append(f"    output wire [{dw_msb:>2d}:0]         {RDATA},")

    L.append("")
    L.append("    // Register Field Ports")

    # Collect all field ports
    port_lines = []
    for reg in registers:
        for field in reg.fields:
            pname = _port_name(reg, field)
            if field.access == 'RO':
                if field.width == 1:
                    port_lines.append(
                        f"    input  wire               {pname},"
                    )
                else:
                    port_lines.append(
                        f"    input  wire [{field.width-1:>2d}:0]         {pname},"
                    )
            elif field.access in ('RW', 'RWE', 'W1C'):
                if field.width == 1:
                    port_lines.append(
                        f"    output reg                {pname},"
                    )
                else:
                    port_lines.append(
                        f"    output reg  [{field.width-1:>2d}:0]         {pname},"
                    )
                # W1C: hardware-set input
                if field.access == 'W1C':
                    set_name = f"{reg.name}_{field.name}_set_i"
                    if field.width == 1:
                        port_lines.append(
                            f"    input  wire               {set_name},"
                        )
                    else:
                        port_lines.append(
                            f"    input  wire [{field.width-1:>2d}:0]         {set_name},"
                        )
                # RWE: hardware-write data + active-high write enable
                if field.access == 'RWE':
                    hw_data = f"{reg.name}_{field.name}_i"
                    hw_we   = _rwe_we_name(reg, field)
                    if field.width == 1:
                        port_lines.append(
                            f"    input  wire               {hw_data},"
                        )
                    else:
                        port_lines.append(
                            f"    input  wire [{field.width-1:>2d}:0]         {hw_data},"
                        )
                    port_lines.append(
                        f"    input  wire               {hw_we},"
                    )
            elif field.access == 'POW1':
                port_lines.append(
                    f"    output reg                {pname},"
                )
            elif field.access == 'POR':
                port_lines.append(
                    f"    output reg                {pname},"
                )

    # Strip trailing comma from last port
    if port_lines:
        port_lines[-1] = port_lines[-1].rstrip(',')

    L.extend(port_lines)
    L.append(");")
    L.append("")

    # ==================================================================
    # APB protocol tie-offs / derived signals
    # ==================================================================
    if apb:
        L.append("    // =====================================================")
        L.append("    // APB Protocol")
        L.append("    // =====================================================")
        L.append("    assign PREADY  = 1'b1;  // zero wait-state")
        L.append("    assign PSLVERR = 1'b0;  // no error signaling")
        L.append("")
        L.append("    wire apb_write = PSEL & PENABLE &  PWRITE;")
        L.append("    wire apb_read  = PSEL & PENABLE & ~PWRITE;")
        L.append("")

    # ==================================================================
    # Strobe qualification
    # ==================================================================
    # All bus writes share one qualifier, including ordinary RW fields.
    # Hardware writes and sets remain independent of the bus strobe.
    access = {f.access for reg in registers for f in reg.fields}
    por_exists = any(reg.has_por for reg in registers)
    sync_read = sync and not apb

    need_wr_stb = pulse_mode == 'edge' and bool(access & {'RW', 'RWE', 'W1C', 'POW1'})
    need_rd_stb = pulse_mode == 'edge' and (por_exists or sync_read)

    if need_wr_stb or need_rd_stb:
        L.append("    // =====================================================")
        L.append("    // Strobe Edge Detection (one update per transaction)")
        L.append("    // =====================================================")
        if need_wr_stb:
            L.append("    reg  wr_en_d;")
        if need_rd_stb:
            L.append("    reg  rd_en_d;")
        L.append(f"    always @(posedge {CLK} or negedge {RSTN}) begin")
        L.append(f"        if (!{RSTN}) begin")
        if need_wr_stb:
            L.append("            wr_en_d <= 1'b0;")
        if need_rd_stb:
            L.append("            rd_en_d <= 1'b0;")
        L.append("        end else begin")
        if need_wr_stb:
            L.append(f"            wr_en_d <= {WR_EN};")
        if need_rd_stb:
            L.append(f"            rd_en_d <= {RD_EN};")
        L.append("        end")
        L.append("    end")
        L.append("")
        if need_wr_stb:
            L.append(f"    wire wr_stb = {WR_EN} & ~wr_en_d;")
        if need_rd_stb:
            L.append(f"    wire rd_stb = {RD_EN} & ~rd_en_d;")
        L.append("")

    WR_QUAL = 'wr_stb' if need_wr_stb else WR_EN
    RD_QUAL = 'rd_stb' if need_rd_stb else RD_EN

    # ==================================================================
    # RW Write Logic (Sequential)
    # ==================================================================
    if 'RW' in access:
        L.append("    // =====================================================")
        L.append("    // RW Register Storage")
        L.append("    // =====================================================")
        L.append(f"    always @(posedge {CLK} or negedge {RSTN}) begin")
        L.append(f"        if (!{RSTN}) begin")

        for reg in registers:
            for field in reg.fields:
                if field.access == 'RW':
                    L.append(
                        f"            {_port_name(reg, field)} <= "
                        f"{_reset_literal(field)};"
                    )

        L.append(f"        end else if ({WR_QUAL}) begin")
        L.append(f"            case ({ADDR})")

        for reg in registers:
            rw = [f for f in reg.fields if f.access == 'RW']
            if rw:
                L.append(
                    f"                {_addr_literal(reg.address, addr_width)}: "
                    f"begin // {reg.name}"
                )
                for field in rw:
                    L.append(
                        f"                    {_port_name(reg, field)} <= "
                        f"{WDATA}{_bit_select(field)};"
                    )
                L.append("                end")

        L.append("                default: ;")
        L.append("            endcase")
        L.append("        end")
        L.append("    end")
        L.append("")

    # ==================================================================
    # RWE Logic (Sequential) - RW with external hardware write
    # ==================================================================
    if 'RWE' in access:
        L.append("    // =====================================================")
        L.append("    // RWE Register Storage - HW write (we_i) has priority")
        L.append("    // =====================================================")

        # One always block per RWE field for independent we_i strobes
        for reg in registers:
            for field in reg.fields:
                if field.access == 'RWE':
                    oname = _port_name(reg, field)
                    hw_data = f"{reg.name}_{field.name}_i"
                    hw_we   = _rwe_we_name(reg, field)
                    addr_lit = _addr_literal(reg.address, addr_width)
                    rst_lit = _reset_literal(field)

                    L.append(
                        f"    always @(posedge {CLK} or negedge {RSTN}) begin"
                    )
                    L.append(
                        f"        if (!{RSTN})"
                    )
                    L.append(
                        f"            {oname} <= {rst_lit};"
                    )
                    L.append(
                        f"        else if ({hw_we})"
                    )
                    L.append(
                        f"            {oname} <= {hw_data};"
                    )
                    L.append(
                        f"        else if ({WR_QUAL} && "
                        f"{ADDR} == {addr_lit})"
                    )
                    L.append(
                        f"            {oname} <= "
                        f"{WDATA}{_bit_select(field)};"
                    )
                    L.append(f"    end")
                    L.append("")

    # ==================================================================
    # W1C Logic (Sequential)
    # ==================================================================
    if 'W1C' in access:
        L.append("    // =====================================================")
        L.append("    // W1C Logic - Write-1-to-Clear with Hardware Set")
        L.append("    //")
        L.append("    // Hardware set has precedence over software clear:")
        L.append("    // the clear mask is applied to the *current* value and")
        L.append("    // the hardware set is OR'd on afterwards, so a set that")
        L.append("    // arrives in the same cycle as a clearing write is not")
        L.append("    // lost.  Software can only clear events it has already")
        L.append("    // been able to observe.")
        L.append("    // =====================================================")
        L.append(f"    always @(posedge {CLK} or negedge {RSTN}) begin")
        L.append(f"        if (!{RSTN}) begin")

        for reg in registers:
            for field in reg.fields:
                if field.access == 'W1C':
                    L.append(
                        f"            {_port_name(reg, field)} <= "
                        f"{_reset_literal(field)};"
                    )

        L.append("        end else begin")

        for reg in registers:
            for field in reg.fields:
                if field.access != 'W1C':
                    continue
                oname = _port_name(reg, field)
                sname = f"{reg.name}_{field.name}_set_i"
                addr_lit = _addr_literal(reg.address, addr_width)
                wslice = f"{WDATA}{_bit_select(field)}"
                L.append(
                    f"            {oname} <= "
                    f"(({WR_QUAL} && ({ADDR} == {addr_lit})) ? "
                    f"({oname} & ~{wslice}) : "
                    f"{oname}) | {sname};"
                )

        L.append("        end")
        L.append("    end")
        L.append("")

    # ==================================================================
    # POW1 Pulse Logic (Sequential)
    # ==================================================================
    if 'POW1' in access:
        L.append("    // =====================================================")
        L.append("    // POW1 Pulse Logic - Pulse on Write 1")
        L.append("    // =====================================================")
        L.append(f"    always @(posedge {CLK} or negedge {RSTN}) begin")
        L.append(f"        if (!{RSTN}) begin")

        for reg in registers:
            for field in reg.fields:
                if field.access == 'POW1':
                    L.append(f"            {_port_name(reg, field)} <= 1'b0;")

        L.append("        end else begin")

        # Default all pulses to 0
        for reg in registers:
            for field in reg.fields:
                if field.access == 'POW1':
                    L.append(f"            {_port_name(reg, field)} <= 1'b0;")

        L.append("")
        L.append(f"            if ({WR_QUAL}) begin")
        L.append(f"                case ({ADDR})")

        for reg in registers:
            pow1 = [f for f in reg.fields if f.access == 'POW1']
            if pow1:
                L.append(
                    f"                    {_addr_literal(reg.address, addr_width)}: "
                    f"begin // {reg.name}"
                )
                for field in pow1:
                    L.append(
                        f"                        if ({WDATA}[{field.lsb}]) "
                        f"{_port_name(reg, field)} <= 1'b1;"
                    )
                L.append("                    end")

        L.append("                    default: ;")
        L.append("                endcase")
        L.append("            end")
        L.append("        end")
        L.append("    end")
        L.append("")

    # ==================================================================
    # POR Pulse Logic (Sequential)
    # ==================================================================
    if por_exists:
        L.append("    // =====================================================")
        L.append("    // POR Pulse Logic - Pulse on Read")
        L.append("    // =====================================================")
        L.append(f"    always @(posedge {CLK} or negedge {RSTN}) begin")
        L.append(f"        if (!{RSTN}) begin")

        for reg in registers:
            if reg.has_por:
                L.append(f"            {reg.name}_rd_pulse_o <= 1'b0;")

        L.append("        end else begin")

        for reg in registers:
            if reg.has_por:
                L.append(f"            {reg.name}_rd_pulse_o <= 1'b0;")

        L.append("")
        L.append(f"            if ({RD_QUAL}) begin")
        L.append(f"                case ({ADDR})")

        for reg in registers:
            if reg.has_por:
                L.append(
                    f"                    {_addr_literal(reg.address, addr_width)}: "
                    f"{reg.name}_rd_pulse_o <= 1'b1;"
                )

        L.append("                    default: ;")
        L.append("                endcase")
        L.append("            end")
        L.append("        end")
        L.append("    end")
        L.append("")

    # ==================================================================
    # Read Logic (Combinational)
    # ==================================================================
    L.append("    // =====================================================")
    L.append("    // Read Logic - Combinational Multiplexer")
    L.append("    // =====================================================")
    L.append(f"    reg [{dw_msb}:0] rdata_mux;")
    L.append("")
    L.append("    always @(*) begin")
    L.append(f"        rdata_mux = {dw}'h{0:0{(dw+3)//4}X};")
    L.append("")
    L.append(f"        case ({ADDR})")

    for reg in registers:
        data_fields = [f for f in reg.fields if f.access != 'POR']
        if data_fields:
            L.append(
                f"            {_addr_literal(reg.address, addr_width)}: "
                f"begin // {reg.name}"
            )
            for field in data_fields:
                if field.access == 'RO':
                    src = _port_name(reg, field)
                elif field.access in ('RW', 'RWE', 'W1C'):
                    src = _port_name(reg, field)
                else:
                    continue  # POW1 reads as 0
                L.append(
                    f"                rdata_mux{_bit_select(field)} = {src};"
                )
            L.append("            end")

    L.append(f"            default: rdata_mux = {dw}'h{0:0{(dw+3)//4}X};")
    L.append("        endcase")
    L.append("    end")
    L.append("")

    if sync and not apb:
        # Registered read path: capture once per read transaction
        L.append("    // Registered read output")
        L.append(f"    always @(posedge {CLK} or negedge {RSTN}) begin")
        L.append(f"        if (!{RSTN}) begin")
        L.append(f"            {RDATA}     <= {dw}'h{0:0{(dw+3)//4}X};")
        L.append(f"            rdata_valid <= 1'b0;")
        L.append(f"        end else begin")
        L.append(f"            rdata_valid <= {RD_QUAL};")
        L.append(f"            if ({RD_QUAL})")
        L.append(f"                {RDATA} <= rdata_mux;")
        L.append(f"        end")
        L.append(f"    end")
    elif apb:
        # PRDATA is gated by PSEL.  The APB specification only defines
        # what the *selected* slave drives, so an interconnect must not
        # depend on a deselected slave's read data.  Forcing zero when
        # deselected keeps the block compatible with interconnects that
        # OR all slave read buses together, as well as with mux-style
        # ones that ignore the value.  Gating on PSEL alone (rather than
        # PSEL & PENABLE) keeps the data valid across both the setup and
        # access phases.
        L.append("    // Read data, gated by PSEL (see README: APB interface)")
        L.append(
            f"    assign {RDATA} = PSEL ? rdata_mux : {{{dw}{{1'b0}}}};"
        )
    else:
        L.append(f"    assign {RDATA} = rdata_mux;")
    L.append("")

    # ==================================================================
    # End of module
    # ==================================================================
    L.append("endmodule")
    L.append("")

    return "\n".join(L)


# ============================================================================
# Testbench generation
# ============================================================================

def generate_testbench(registers, module_name, addr_width, data_width, stride,
                       apb=False, sync=False, pulse_mode='edge'):
    """Generate a self-checking Verilog-2005 testbench.

    Tests performed:
      - Reset values for all RW, RWE, and W1C fields
      - RW/RWE write and readback
      - RWE hardware write and simultaneous sw+hw (hw wins)
      - RO input passthrough
      - W1C hardware set, software clear, and simultaneous set+clear
      - POW1 pulse generation and auto-clear
      - POR pulse on read and auto-clear
      - Undefined address reads as 0
      - (sync mode) rdata_valid timing

    Returns:
        Testbench Verilog source as a string.
    """
    L = []
    tb_name = f"{module_name}_tb"
    dw = data_width
    dw_msb = dw - 1
    dw_hex = (dw + 3) // 4

    if apb:
        CLK   = 'PCLK'
        RSTN  = 'PRESETn'
        ADDR  = 'PADDR'
        WDATA = 'PWDATA'
        RDATA = 'PRDATA'
    else:
        CLK   = 'clk'
        RSTN  = 'rst_n'
        ADDR  = 'addr'
        WDATA = 'wdata'
        RDATA = 'rdata'

    # ==================================================================
    # Header
    # ==================================================================
    L.append(f"// Self-checking testbench for {module_name}")
    L.append("// Generated by reg_gen.py -- DO NOT EDIT")
    L.append(f"`timescale 1ns / 1ps")
    L.append("")

    L.append(f"module {tb_name};")
    L.append("")

    # ==================================================================
    # Signal declarations
    # ==================================================================
    L.append(f"    reg                {CLK};")
    L.append(f"    reg                {RSTN};")

    if apb:
        L.append(f"    reg                PSEL;")
        L.append(f"    reg                PENABLE;")
        L.append(f"    reg                PWRITE;")
        L.append(f"    reg  [{addr_width-1:>2d}:0]       {ADDR};")
        L.append(f"    reg  [{dw_msb:>2d}:0]       {WDATA};")
        L.append(f"    wire [{dw_msb:>2d}:0]       {RDATA};")
        L.append(f"    wire               PREADY;")
        L.append(f"    wire               PSLVERR;")
    else:
        L.append(f"    reg  [{addr_width-1:>2d}:0]       {ADDR};")
        L.append(f"    reg                wr_en;")
        L.append(f"    reg                rd_en;")
        L.append(f"    reg  [{dw_msb:>2d}:0]       {WDATA};")
        L.append(f"    wire [{dw_msb:>2d}:0]       {RDATA};")
        if sync:
            L.append(f"    wire               rdata_valid;")
    L.append("")

    # Field port signals
    for reg in registers:
        for field in reg.fields:
            pname = _port_name(reg, field)
            if field.access == 'RO':
                if field.width == 1:
                    L.append(f"    reg                {pname};")
                else:
                    L.append(f"    reg  [{field.width-1:>2d}:0]       {pname};")
            elif field.access in ('RW', 'RWE', 'W1C'):
                if field.width == 1:
                    L.append(f"    wire               {pname};")
                else:
                    L.append(f"    wire [{field.width-1:>2d}:0]       {pname};")
                if field.access == 'W1C':
                    sname = f"{reg.name}_{field.name}_set_i"
                    if field.width == 1:
                        L.append(f"    reg                {sname};")
                    else:
                        L.append(f"    reg  [{field.width-1:>2d}:0]       {sname};")
                if field.access == 'RWE':
                    hw_data = f"{reg.name}_{field.name}_i"
                    hw_we   = _rwe_we_name(reg, field)
                    if field.width == 1:
                        L.append(f"    reg                {hw_data};")
                    else:
                        L.append(f"    reg  [{field.width-1:>2d}:0]       {hw_data};")
                    L.append(f"    reg                {hw_we};")
            elif field.access == 'POW1':
                L.append(f"    wire               {pname};")
            elif field.access == 'POR':
                L.append(f"    wire               {pname};")
    L.append("")

    # Error counter
    L.append("    integer errors;")
    L.append("")

    # ==================================================================
    # DUT instantiation
    # ==================================================================
    L.append(f"    {module_name} dut (")

    inst_lines = []
    if apb:
        inst_lines.append(f"        .{CLK}({CLK}),")
        inst_lines.append(f"        .{RSTN}({RSTN}),")
        inst_lines.append(f"        .PSEL(PSEL),")
        inst_lines.append(f"        .PENABLE(PENABLE),")
        inst_lines.append(f"        .PWRITE(PWRITE),")
        inst_lines.append(f"        .{ADDR}({ADDR}),")
        inst_lines.append(f"        .{WDATA}({WDATA}),")
        inst_lines.append(f"        .{RDATA}({RDATA}),")
        inst_lines.append(f"        .PREADY(PREADY),")
        inst_lines.append(f"        .PSLVERR(PSLVERR),")
    else:
        inst_lines.append(f"        .{CLK}({CLK}),")
        inst_lines.append(f"        .{RSTN}({RSTN}),")
        inst_lines.append(f"        .{ADDR}({ADDR}),")
        inst_lines.append(f"        .wr_en(wr_en),")
        inst_lines.append(f"        .rd_en(rd_en),")
        inst_lines.append(f"        .{WDATA}({WDATA}),")
        inst_lines.append(f"        .{RDATA}({RDATA}),")
        if sync:
            inst_lines.append(f"        .rdata_valid(rdata_valid),")

    for reg in registers:
        for field in reg.fields:
            pname = _port_name(reg, field)
            inst_lines.append(f"        .{pname}({pname}),")
            if field.access == 'W1C':
                sname = f"{reg.name}_{field.name}_set_i"
                inst_lines.append(f"        .{sname}({sname}),")
            if field.access == 'RWE':
                hw_data = f"{reg.name}_{field.name}_i"
                hw_we   = _rwe_we_name(reg, field)
                inst_lines.append(f"        .{hw_data}({hw_data}),")
                inst_lines.append(f"        .{hw_we}({hw_we}),")

    # Remove trailing comma
    if inst_lines:
        inst_lines[-1] = inst_lines[-1].rstrip(',')
    L.extend(inst_lines)
    L.append("    );")
    L.append("")

    # ==================================================================
    # Clock generation
    # ==================================================================
    L.append(f"    always #5 {CLK} = ~{CLK};")
    L.append("")

    # ==================================================================
    # Bus access tasks
    # ==================================================================
    if apb:
        # APB write task
        L.append(f"    task apb_write;")
        L.append(f"        input [{addr_width-1}:0] a;")
        L.append(f"        input [{dw_msb}:0] d;")
        L.append(f"        begin")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            PSEL    <= 1'b1;")
        L.append(f"            PENABLE <= 1'b0;")
        L.append(f"            PWRITE  <= 1'b1;")
        L.append(f"            {ADDR}  <= a;")
        L.append(f"            {WDATA} <= d;")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            PENABLE <= 1'b1;")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            PSEL    <= 1'b0;")
        L.append(f"            PENABLE <= 1'b0;")
        L.append(f"            PWRITE  <= 1'b0;")
        L.append(f"            #1;  // let NBAs settle")
        L.append(f"        end")
        L.append(f"    endtask")
        L.append("")

        # APB read task
        L.append(f"    task apb_read;")
        L.append(f"        input  [{addr_width-1}:0] a;")
        L.append(f"        output [{dw_msb}:0] d;")
        L.append(f"        begin")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            PSEL    <= 1'b1;")
        L.append(f"            PENABLE <= 1'b0;")
        L.append(f"            PWRITE  <= 1'b0;")
        L.append(f"            {ADDR}  <= a;")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            PENABLE <= 1'b1;")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            d = {RDATA};")
        L.append(f"            PSEL    <= 1'b0;")
        L.append(f"            PENABLE <= 1'b0;")
        L.append(f"            #1;  // let NBAs settle")
        L.append(f"        end")
        L.append(f"    endtask")
        L.append("")

        wr_call = "apb_write"
        rd_call = "apb_read"
    else:
        # Simple write task
        L.append(f"    task bus_write;")
        L.append(f"        input [{addr_width-1}:0] a;")
        L.append(f"        input [{dw_msb}:0] d;")
        L.append(f"        begin")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            {ADDR}  <= a;")
        L.append(f"            {WDATA} <= d;")
        L.append(f"            wr_en   <= 1'b1;")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            wr_en   <= 1'b0;")
        L.append(f"            #1;  // let NBAs settle")
        L.append(f"        end")
        L.append(f"    endtask")
        L.append("")

        # Simple read task
        L.append(f"    task bus_read;")
        L.append(f"        input  [{addr_width-1}:0] a;")
        L.append(f"        output [{dw_msb}:0] d;")
        L.append(f"        begin")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            {ADDR}  <= a;")
        L.append(f"            rd_en   <= 1'b1;")
        L.append(f"            @(posedge {CLK});")
        L.append(f"            rd_en   <= 1'b0;")
        if sync:
            # rdata is registered: NBA at this edge updates it.
            # Wait for NBAs to settle before sampling.
            L.append(f"            #1;")
        L.append(f"            d = {RDATA};")
        L.append(f"            #1;  // let NBAs settle")
        L.append(f"        end")
        L.append(f"    endtask")
        L.append("")

        wr_call = "bus_write"
        rd_call = "bus_read"

    # check_val task
    L.append(f"    task check_val;")
    L.append(f"        input [{dw_msb}:0] got;")
    L.append(f"        input [{dw_msb}:0] exp;")
    L.append(f"        input [8*64-1:0] msg;")
    L.append(f"        begin")
    L.append(f"            if (got !== exp) begin")
    L.append(f'                $display("FAIL: %0s: got 0x%0h, exp 0x%0h", msg, got, exp);')
    L.append(f"                errors = errors + 1;")
    L.append(f"            end")
    L.append(f"        end")
    L.append(f"    endtask")
    L.append("")

    # check_bit task (for 1-bit pulse checks)
    L.append(f"    task check_bit;")
    L.append(f"        input got;")
    L.append(f"        input exp;")
    L.append(f"        input [8*64-1:0] msg;")
    L.append(f"        begin")
    L.append(f"            if (got !== exp) begin")
    L.append(f'                $display("FAIL: %0s: got %0b, exp %0b", msg, got, exp);')
    L.append(f"                errors = errors + 1;")
    L.append(f"            end")
    L.append(f"        end")
    L.append(f"    endtask")
    L.append("")

    # ==================================================================
    # Test stimulus
    # ==================================================================
    L.append(f"    reg [{dw_msb}:0] rd_data;")
    L.append("")

    # Pulse-width monitors: count the cycles each strobe output is high
    # so a held wr_en/rd_en can be shown to produce exactly one pulse.
    pw_pow1 = None
    pw_por = None
    if not apb:
        for reg in registers:
            for f in reg.fields:
                if f.access == 'POW1' and pw_pow1 is None:
                    pw_pow1 = (reg, f)
        for reg in registers:
            if reg.has_por and pw_por is None:
                pw_por = reg

    # First W1C field and the sync read-valid, for the held-strobe tests
    pw_w1c = None
    if not apb:
        for reg in registers:
            for f in reg.fields:
                if f.access == 'W1C' and pw_w1c is None:
                    pw_w1c = (reg, f)
    pw_rw = None
    pw_rwe = None
    if not apb:
        for reg in registers:
            for f in reg.fields:
                if f.access == 'RW' and pw_rw is None:
                    pw_rw = (reg, f)
                if f.access == 'RWE' and pw_rwe is None:
                    pw_rwe = (reg, f)
    pw_sync = sync and not apb

    if pw_sync:
        L.append("    integer rv_pulse_cnt;")
        L.append(f"    always @(posedge {CLK})")
        L.append("        if (rdata_valid) rv_pulse_cnt = rv_pulse_cnt + 1;")
        L.append("")
    if pw_pow1 is not None:
        L.append("    integer pow1_pulse_cnt;")
        L.append(f"    always @(posedge {CLK})")
        L.append(f"        if ({_port_name(pw_pow1[0], pw_pow1[1])}) "
                 f"pow1_pulse_cnt = pow1_pulse_cnt + 1;")
        L.append("")
    if pw_por is not None:
        L.append("    integer por_pulse_cnt;")
        L.append(f"    always @(posedge {CLK})")
        L.append(f"        if ({pw_por.name}_rd_pulse_o) "
                 f"por_pulse_cnt = por_pulse_cnt + 1;")
        L.append("")

    L.append("    initial begin")
    L.append(f'        $dumpfile("{tb_name}.vcd");')
    L.append(f'        $dumpvars(0, {tb_name});')
    L.append("")
    L.append("        errors = 0;")
    if pw_pow1 is not None:
        L.append("        pow1_pulse_cnt = 0;")
    if pw_por is not None:
        L.append("        por_pulse_cnt = 0;")
    L.append("")

    # Initialize signals
    L.append("        // Initialize")
    L.append(f"        {CLK}   = 1'b0;")
    L.append(f"        {RSTN}  = 1'b0;")
    L.append(f"        {ADDR}  = {addr_width}'h0;")
    L.append(f"        {WDATA} = {dw}'h{0:0{dw_hex}X};")

    if apb:
        L.append(f"        PSEL    = 1'b0;")
        L.append(f"        PENABLE = 1'b0;")
        L.append(f"        PWRITE  = 1'b0;")
    else:
        L.append(f"        wr_en   = 1'b0;")
        L.append(f"        rd_en   = 1'b0;")

    # Initialize all RO inputs, W1C set inputs, RWE inputs to idle
    for reg in registers:
        for field in reg.fields:
            if field.access == 'RO':
                pname = _port_name(reg, field)
                L.append(f"        {pname} = {field.width}'h0;")
            elif field.access == 'W1C':
                sname = f"{reg.name}_{field.name}_set_i"
                L.append(f"        {sname} = {field.width}'h0;")
            elif field.access == 'RWE':
                hw_data = f"{reg.name}_{field.name}_i"
                hw_we   = _rwe_we_name(reg, field)
                L.append(f"        {hw_data} = {field.width}'h0;")
                L.append(f"        {hw_we} = 1'b0;  // inactive")
    L.append("")

    # Release reset
    L.append("        // Release reset")
    L.append(f"        #20;")
    L.append(f"        {RSTN} = 1'b1;")
    L.append(f"        @(posedge {CLK});")
    L.append(f"        #1;")
    L.append("")

    # ------------------------------------------------------------------
    # Test: Reset values
    # ------------------------------------------------------------------
    L.append("        // =========================================================")
    L.append('        $display("--- Test: Reset values ---");')
    L.append("        // =========================================================")

    for reg in registers:
        # Compute expected reset value
        reset_val = 0
        has_readable = False
        for field in reg.fields:
            if field.access in ('RW', 'RWE'):
                reset_val |= field.reset << field.lsb
                has_readable = True
            elif field.access == 'W1C':
                reset_val |= field.reset << field.lsb
                has_readable = True
            elif field.access == 'RO':
                # RO reads from input, which we set to 0
                has_readable = True
            # POW1 reads as 0, POR has no data effect

        if has_readable or any(f.access in ('RW', 'RWE', 'W1C') for f in reg.fields):
            addr_lit = _addr_literal(reg.address, addr_width)
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{reset_val:0{dw_hex}X}, '
                f'"{reg.name} reset value");'
            )
    L.append("")

    # ------------------------------------------------------------------
    # Test: rdata_valid timing (sync mode only)
    # ------------------------------------------------------------------
    if sync and not apb:
        L.append("        // =========================================================")
        L.append('        $display("--- Test: rdata_valid timing ---");')
        L.append("        // =========================================================")
        L.append(f"        // Wait for rdata_valid to deassert after any prior reads")
        L.append(f"        @(posedge {CLK});")
        L.append(f"        #1;")
        L.append(f'        check_bit(rdata_valid, 1\'b0, "rdata_valid idle");')
        # Do a read: rd_en on cycle N -> rdata_valid on cycle N+1
        first_reg = registers[0]
        addr_lit = _addr_literal(first_reg.address, addr_width)
        L.append(f"        @(posedge {CLK});")
        L.append(f"        {ADDR}  <= {addr_lit};")
        L.append(f"        rd_en   <= 1'b1;")
        L.append(f"        @(posedge {CLK});")
        L.append(f"        rd_en   <= 1'b0;")
        L.append(f"        #1;")
        L.append(f'        check_bit(rdata_valid, 1\'b1, "rdata_valid asserted");')
        L.append(f"        @(posedge {CLK});")
        L.append(f"        #1;")
        L.append(f'        check_bit(rdata_valid, 1\'b0, "rdata_valid deasserted");')
        L.append("")

    # ------------------------------------------------------------------
    # Test: RW/RWE write and readback
    # ------------------------------------------------------------------
    rw_regs = [(reg, [f for f in reg.fields if f.access in ('RW', 'RWE')])
               for reg in registers]
    rw_regs = [(r, fl) for r, fl in rw_regs if fl]

    if rw_regs:
        L.append("        // =========================================================")
        L.append('        $display("--- Test: RW/RWE write and readback ---");')
        L.append("        // =========================================================")

        for reg, rw_fields in rw_regs:
            addr_lit = _addr_literal(reg.address, addr_width)
            # Build a test pattern: set all RW/RWE bits to all-ones
            wr_val = 0
            for field in rw_fields:
                field_max = (1 << field.width) - 1
                wr_val |= field_max << field.lsb

            # Expected read: RW/RWE all-ones, W1C at reset, RO=0
            exp_val = 0
            for field in reg.fields:
                if field.access in ('RW', 'RWE'):
                    field_max = (1 << field.width) - 1
                    exp_val |= field_max << field.lsb
                elif field.access == 'W1C':
                    exp_val |= field.reset << field.lsb

            L.append(
                f"        {wr_call}({addr_lit}, {dw}'h{wr_val:0{dw_hex}X});"
            )
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{exp_val:0{dw_hex}X}, '
                f'"{reg.name} RW all-ones");'
            )

            # Write zeros to RW fields
            wr_val2 = 0  # all zeros
            exp_val2 = 0
            for field in reg.fields:
                if field.access == 'W1C':
                    # W1C: writing 0 doesn't change it, still at reset
                    exp_val2 |= field.reset << field.lsb

            L.append(
                f"        {wr_call}({addr_lit}, {dw}'h{wr_val2:0{dw_hex}X});"
            )
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{exp_val2:0{dw_hex}X}, '
                f'"{reg.name} RW all-zeros");'
            )
        L.append("")

    # ------------------------------------------------------------------
    # Test: RWE hardware write
    # ------------------------------------------------------------------
    rwe_all = [(reg, f) for reg in registers for f in reg.fields
               if f.access == 'RWE']

    if rwe_all:
        L.append("        // =========================================================")
        L.append('        $display("--- Test: RWE hardware write ---");')
        L.append("        // =========================================================")

        rwe_regs_done = set()
        for reg, field in rwe_all:
            if reg.name in rwe_regs_done:
                continue
            rwe_regs_done.add(reg.name)

            rwe_fields = [f for f in reg.fields if f.access == 'RWE']
            addr_lit = _addr_literal(reg.address, addr_width)

            # First: bus-write all-ones to the RW+RWE fields only.  A
            # full-width all-ones write would also acknowledge any W1C
            # field in the same register (clearing a non-zero reset
            # value) and fire its POW1 bits.
            bus_val = 0
            for f in reg.fields:
                if f.access in ('RW', 'RWE'):
                    bus_val |= ((1 << f.width) - 1) << f.lsb
            L.append(
                f"        {wr_call}({addr_lit}, {dw}'h{bus_val:0{dw_hex}X});"
            )

            # Hardware write with a pattern that always differs from the
            # all-ones bus value (bit 0 is 0), whatever the reset value.
            for f in rwe_fields:
                hw_data = f"{reg.name}_{f.name}_i"
                hw_we   = _rwe_we_name(reg, f)
                hw_val = _rwe_hw_pattern(f)
                L.append(f"        {hw_data} = {f.width}'h{hw_val:X};")
                L.append(f"        {hw_we} = 1'b1;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        #1;")
            # Deassert after DUT has sampled
            for f in rwe_fields:
                hw_we = _rwe_we_name(reg, f)
                L.append(f"        {hw_we} = 1'b0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        #1;")

            # Read back - expect hardware-written value
            exp_val = 0
            for f in reg.fields:
                if f.access == 'RWE':
                    exp_val |= _rwe_hw_pattern(f) << f.lsb
                elif f.access in ('RW',):
                    # RW fields still have all-ones from the bus write
                    exp_val |= ((1 << f.width) - 1) << f.lsb
                elif f.access == 'W1C':
                    exp_val |= f.reset << f.lsb
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{exp_val:0{dw_hex}X}, '
                f'"{reg.name} RWE hw write");'
            )

            # Test: simultaneous bus + hw write (hw wins).  Hardware
            # drives 0 against an all-ones bus write, so the two
            # outcomes always differ (the reset value could equal the
            # bus value, e.g. an all-ones reset).
            L.append(f"        // {reg.name}: simultaneous bus + hw write")
            for f in rwe_fields:
                hw_data = f"{reg.name}_{f.name}_i"
                hw_we   = _rwe_we_name(reg, f)
                L.append(f"        {hw_data} = {f.width}'h0;")
                L.append(f"        {hw_we} = 1'b1;")
            # Bus write all-ones at the same time
            L.append(
                f"        {wr_call}({addr_lit}, {dw}'h{bus_val:0{dw_hex}X});"
            )
            for f in rwe_fields:
                hw_we = _rwe_we_name(reg, f)
                L.append(f"        {hw_we} = 1'b0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        #1;")

            # Read back - expect hw value (0), not bus value
            exp_val2 = 0
            for f in reg.fields:
                if f.access == 'RWE':
                    pass  # hardware wrote 0
                elif f.access == 'RW':
                    exp_val2 |= ((1 << f.width) - 1) << f.lsb
                elif f.access == 'W1C':
                    exp_val2 |= f.reset << f.lsb
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{exp_val2:0{dw_hex}X}, '
                f'"{reg.name} RWE hw wins over bus");'
            )

            # Return RW and RWE fields to 0.  The RO and W1C tests that
            # follow compare the whole register and expect every
            # storage field other than W1C to be 0.
            L.append(f"        // {reg.name}: return RW/RWE fields to 0")
            L.append(
                f"        {wr_call}({addr_lit}, {dw}'h{0:0{dw_hex}X});"
            )
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            exp_val3 = 0
            for f in reg.fields:
                if f.access == 'W1C':
                    exp_val3 |= f.reset << f.lsb
            L.append(
                f'        check_val(rd_data, {dw}\'h{exp_val3:0{dw_hex}X}, '
                f'"{reg.name} RW/RWE cleared by bus");'
            )
        L.append("")

    # ------------------------------------------------------------------
    # Test: RO passthrough
    # ------------------------------------------------------------------
    ro_fields_all = [(reg, f) for reg in registers for f in reg.fields
                     if f.access == 'RO']

    if ro_fields_all:
        L.append("        // =========================================================")
        L.append('        $display("--- Test: RO passthrough ---");')
        L.append("        // =========================================================")

        # For each register containing RO fields, drive all-ones on RO inputs
        ro_regs_done = set()
        for reg, field in ro_fields_all:
            if reg.name in ro_regs_done:
                continue
            ro_regs_done.add(reg.name)

            # Drive RO inputs to all-ones
            for f in reg.fields:
                if f.access == 'RO':
                    pname = _port_name(reg, f)
                    f_max = (1 << f.width) - 1
                    L.append(f"        {pname} = {f.width}'h{f_max:X};")

            L.append(f"        #1;")  # combinational settle

            # Compute expected read value
            addr_lit = _addr_literal(reg.address, addr_width)
            exp_val = 0
            for f in reg.fields:
                if f.access == 'RO':
                    f_max = (1 << f.width) - 1
                    exp_val |= f_max << f.lsb
                elif f.access == 'W1C':
                    # not touched yet: still at its reset value
                    exp_val |= f.reset << f.lsb
                # RW/RWE: 0 (written above); POW1: reads 0

            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{exp_val:0{dw_hex}X}, '
                f'"{reg.name} RO all-ones");'
            )

            # Reset RO inputs back to 0
            for f in reg.fields:
                if f.access == 'RO':
                    pname = _port_name(reg, f)
                    L.append(f"        {pname} = {f.width}'h0;")

            L.append(f"        #1;")
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            # Expected: all RO fields are 0 now
            exp_val2 = 0  # RO = 0, RW was written to 0, W1C at reset
            for f in reg.fields:
                if f.access == 'W1C':
                    exp_val2 |= f.reset << f.lsb
            L.append(
                f'        check_val(rd_data, {dw}\'h{exp_val2:0{dw_hex}X}, '
                f'"{reg.name} RO all-zeros");'
            )
        L.append("")

    # ------------------------------------------------------------------
    # Test: W1C
    # ------------------------------------------------------------------
    w1c_all = [(reg, f) for reg in registers for f in reg.fields
               if f.access == 'W1C']

    if w1c_all:
        L.append("        // =========================================================")
        L.append('        $display("--- Test: W1C set, clear, simultaneous ---");')
        L.append("        // =========================================================")

        w1c_regs_done = set()
        for reg, field in w1c_all:
            if reg.name in w1c_regs_done:
                continue
            w1c_regs_done.add(reg.name)

            w1c_fields = [f for f in reg.fields if f.access == 'W1C']
            addr_lit = _addr_literal(reg.address, addr_width)

            # Step 1: Hardware set all W1C bits via _set_i pulse
            L.append(f"        // {reg.name}: hardware set W1C bits")
            for f in w1c_fields:
                sname = f"{reg.name}_{f.name}_set_i"
                f_max = (1 << f.width) - 1
                L.append(f"        {sname} = {f.width}'h{f_max:X};")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        #1;  // settle before changing DUT inputs")
            # Deassert set inputs
            for f in w1c_fields:
                sname = f"{reg.name}_{f.name}_set_i"
                L.append(f"        {sname} = {f.width}'h0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        #1;")

            # Read back - expect all W1C bits set
            exp_set = 0
            for f in reg.fields:
                if f.access == 'W1C':
                    f_max = (1 << f.width) - 1
                    exp_set |= f_max << f.lsb
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{exp_set:0{dw_hex}X}, '
                f'"{reg.name} W1C after hw set");'
            )

            # Step 2: Software clear by writing 1s to W1C field positions
            L.append(f"        // {reg.name}: software clear W1C bits")
            clr_val = 0
            for f in w1c_fields:
                f_max = (1 << f.width) - 1
                clr_val |= f_max << f.lsb
            L.append(
                f"        {wr_call}({addr_lit}, {dw}'h{clr_val:0{dw_hex}X});"
            )
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{0:0{dw_hex}X}, '
                f'"{reg.name} W1C after sw clear");'
            )

            # Step 3: Simultaneous set + clear -- hardware set wins.
            # The clear mask is applied to the value software could have
            # observed; the concurrent set is OR'd on top, so the event
            # survives and the flag stays asserted.
            L.append(f"        // {reg.name}: simultaneous hw set + sw clear")
            L.append(f"        //   hardware set has precedence -> flag stays set")
            for f in w1c_fields:
                sname = f"{reg.name}_{f.name}_set_i"
                f_max = (1 << f.width) - 1
                L.append(f"        {sname} = {f.width}'h{f_max:X};")
            L.append(
                f"        {wr_call}({addr_lit}, {dw}'h{clr_val:0{dw_hex}X});"
            )
            for f in w1c_fields:
                sname = f"{reg.name}_{f.name}_set_i"
                L.append(f"        {sname} = {f.width}'h0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        #1;")
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{exp_set:0{dw_hex}X}, '
                f'"{reg.name} W1C set wins over concurrent clear");'
            )

            # Step 4: with the set input idle, the same clear now works.
            L.append(f"        // {reg.name}: clear again with set input idle")
            L.append(
                f"        {wr_call}({addr_lit}, {dw}'h{clr_val:0{dw_hex}X});"
            )
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            L.append(
                f'        check_val(rd_data, {dw}\'h{0:0{dw_hex}X}, '
                f'"{reg.name} W1C clear after set released");'
            )

        L.append("")

    # ------------------------------------------------------------------
    # Test: POW1
    # ------------------------------------------------------------------
    pow1_all = [(reg, f) for reg in registers for f in reg.fields
                if f.access == 'POW1']

    if pow1_all:
        L.append("        // =========================================================")
        L.append('        $display("--- Test: POW1 pulse ---");')
        L.append("        // =========================================================")

        pow1_regs_done = set()
        for reg, field in pow1_all:
            if reg.name in pow1_regs_done:
                continue
            pow1_regs_done.add(reg.name)

            pow1_fields = [f for f in reg.fields if f.access == 'POW1']
            addr_lit = _addr_literal(reg.address, addr_width)

            for f in pow1_fields:
                pname = _port_name(reg, f)
                # Write 1 to the POW1 bit
                wr_val = 1 << f.lsb
                L.append(
                    f"        // {reg.name}.{f.name}: write 1, expect pulse"
                )
                L.append(
                    f"        {wr_call}({addr_lit}, {dw}'h{wr_val:0{dw_hex}X});"
                )
                # Pulse should be high now (just after write took effect)
                L.append(
                    f'        check_bit({pname}, 1\'b1, '
                    f'"{reg.name}.{f.name} pulse high");'
                )
                # Wait one cycle - pulse should auto-clear
                L.append(f"        @(posedge {CLK});")
                L.append(f"        #1;")
                L.append(
                    f'        check_bit({pname}, 1\'b0, '
                    f'"{reg.name}.{f.name} pulse auto-clear");'
                )

            # Verify POW1 reads as 0
            L.append(
                f"        {rd_call}({addr_lit}, rd_data);"
            )
            # Compute expected: only non-POW1 fields contribute
            exp_val = 0
            for f in reg.fields:
                if f.access == 'RW':
                    # RW was last written with the POW1 write value
                    # but we only wrote to POW1 bit positions; RW bits
                    # got whatever was in those wdata bits (could be 0 or 1)
                    # Actually the last write to this register set all RW
                    # fields to the wdata of the last POW1 write. Let's
                    # just read and check POW1 bits are 0 in the mask.
                    pass
            # Simple check: POW1 bit positions should read as 0
            pow1_mask = 0
            for f in pow1_fields:
                pow1_mask |= 1 << f.lsb
            L.append(
                f'        check_val(rd_data & {dw}\'h{pow1_mask:0{dw_hex}X}, '
                f'{dw}\'h{0:0{dw_hex}X}, '
                f'"{reg.name} POW1 reads as 0");'
            )
        L.append("")

    # ------------------------------------------------------------------
    # Test: POR
    # ------------------------------------------------------------------
    por_regs = [reg for reg in registers if reg.has_por]

    if por_regs:
        L.append("        // =========================================================")
        L.append('        $display("--- Test: POR pulse on read ---");')
        L.append("        // =========================================================")

        for reg in por_regs:
            pname = f"{reg.name}_rd_pulse_o"
            addr_lit = _addr_literal(reg.address, addr_width)

            L.append(f"        // {reg.name}: read, expect pulse")
            # Let a pulse from an earlier read of this register (e.g. the
            # read-back at the end of a W1C or RWE test) drain first.
            L.append(f"        repeat (2) @(posedge {CLK});")
            L.append(f"        #1;")
            # Before read, pulse should be 0
            L.append(
                f'        check_bit({pname}, 1\'b0, '
                f'"{reg.name} POR idle before read");'
            )

            if sync and not apb:
                # In sync mode, bus_read returns after the pulse has
                # already auto-cleared, so drive manually and check
                # the pulse between edges.
                L.append(f"        @(posedge {CLK});")
                L.append(f"        {ADDR} <= {addr_lit};")
                L.append(f"        rd_en  <= 1'b1;")
                L.append(f"        @(posedge {CLK});")
                L.append(f"        rd_en  <= 1'b0;")
                L.append(f"        #1;")
                L.append(
                    f'        check_bit({pname}, 1\'b1, '
                    f'"{reg.name} POR pulse high");'
                )
                L.append(f"        @(posedge {CLK});")
                L.append(f"        #1;")
                L.append(
                    f'        check_bit({pname}, 1\'b0, '
                    f'"{reg.name} POR pulse auto-clear");'
                )
            else:
                L.append(
                    f"        {rd_call}({addr_lit}, rd_data);"
                )
                # Pulse should be high after the read
                L.append(
                    f'        check_bit({pname}, 1\'b1, '
                    f'"{reg.name} POR pulse high");'
                )
                # Next cycle: auto-clear
                L.append(f"        @(posedge {CLK});")
                L.append(f"        #1;")
                L.append(
                    f'        check_bit({pname}, 1\'b0, '
                    f'"{reg.name} POR pulse auto-clear");'
                )
        L.append("")

    # ------------------------------------------------------------------
    # Test: strobe held for several cycles -> exactly one pulse
    # ------------------------------------------------------------------
    exp_pulses = 1 if pulse_mode == 'edge' else 3
    if (pw_pow1 is not None or pw_por is not None or pw_w1c is not None
            or pw_rwe is not None or pw_sync):
        L.append("        // =========================================================")
        L.append(f'        $display("--- Test: 3-cycle strobe -> {exp_pulses} pulse(s) ---");')
        L.append("        // =========================================================")

        if pw_pow1 is not None:
            reg, f = pw_pow1
            addr_lit = _addr_literal(reg.address, addr_width)
            wr_val = 1 << f.lsb
            L.append(f"        // hold wr_en high for 3 cycles over {reg.name}")
            # let any pulse from the previous access drain first
            L.append(f"        repeat (2) @(posedge {CLK});")
            L.append(f"        #1;")
            L.append("        pow1_pulse_cnt = 0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {ADDR}  <= {addr_lit};")
            L.append(f"        {WDATA} <= {dw}'h{wr_val:0{dw_hex}X};")
            L.append(f"        wr_en   <= 1'b1;")
            L.append(f"        repeat (3) @(posedge {CLK});")
            L.append(f"        wr_en   <= 1'b0;")
            L.append(f"        repeat (2) @(posedge {CLK});")
            L.append(f"        #1;")
            L.append(
                f'        check_val(pow1_pulse_cnt, {dw}\'d{exp_pulses}, '
                f'"{reg.name}.{f.name} pulses for 3-cycle wr_en");'
            )

        if pw_por is not None:
            reg = pw_por
            addr_lit = _addr_literal(reg.address, addr_width)
            L.append(f"        // hold rd_en high for 3 cycles over {reg.name}")
            # let any pulse from the previous access drain first
            L.append(f"        repeat (2) @(posedge {CLK});")
            L.append(f"        #1;")
            L.append("        por_pulse_cnt = 0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {ADDR}  <= {addr_lit};")
            L.append(f"        rd_en   <= 1'b1;")
            L.append(f"        repeat (3) @(posedge {CLK});")
            L.append(f"        rd_en   <= 1'b0;")
            L.append(f"        repeat (2) @(posedge {CLK});")
            L.append(f"        #1;")
            L.append(
                f'        check_val(por_pulse_cnt, {dw}\'d{exp_pulses}, '
                f'"{reg.name} pulses for 3-cycle rd_en");'
            )

        if pw_sync:
            reg = registers[0]
            addr_lit = _addr_literal(reg.address, addr_width)
            L.append(f"        // hold rd_en high for 3 cycles: rdata_valid pulses")
            # let any pulse from the previous access drain first
            L.append(f"        repeat (2) @(posedge {CLK});")
            L.append(f"        #1;")
            L.append("        rv_pulse_cnt = 0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {ADDR}  <= {addr_lit};")
            L.append(f"        rd_en   <= 1'b1;")
            L.append(f"        repeat (3) @(posedge {CLK});")
            L.append(f"        rd_en   <= 1'b0;")
            L.append(f"        repeat (2) @(posedge {CLK});")
            L.append(f"        #1;")
            L.append(
                f'        check_val(rv_pulse_cnt, {dw}\'d{exp_pulses}, '
                f'"rdata_valid pulses for 3-cycle rd_en");'
            )

        if pw_w1c is not None:
            # Hold an acknowledge of the whole field for 3 cycles and
            # raise a new event on the field's LSB after the first edge.
            # Edge mode: the ack is applied once, the new event survives.
            # Level mode: the ack repeats and the new event is cleared.
            reg, f = pw_w1c
            addr_lit = _addr_literal(reg.address, addr_width)
            oname = _port_name(reg, f)
            sname = f"{reg.name}_{f.name}_set_i"
            all1 = (1 << f.width) - 1
            ack = all1 << f.lsb
            exp = 1 if pulse_mode == 'edge' else 0
            L.append(f"        // hold a W1C ack of {reg.name}.{f.name} for 3 "
                     f"cycles, new event after the first edge")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {sname} <= {f.width}'h{all1:X};")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {sname} <= {f.width}'h0;")
            L.append(f"        {ADDR}  <= {addr_lit};")
            L.append(f"        {WDATA} <= {dw}'h{ack:0{dw_hex}X};")
            L.append(f"        wr_en   <= 1'b1;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {sname} <= {f.width}'h1;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {sname} <= {f.width}'h0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        wr_en   <= 1'b0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        #1;")
            L.append(
                f'        check_val({oname}, {dw}\'h{exp:X}, '
                f'"{reg.name}.{f.name} after held ack + new event");'
            )
            L.append(f"        {wr_call}({addr_lit}, {dw}'h{ack:0{dw_hex}X});")

        if pw_rwe is not None:
            # Hold a bus write to the field for 3 cycles and do a hardware
            # write after the first edge.  Edge mode: the bus write is
            # applied once, the later hardware value stays.  Level mode:
            # the bus write repeats and overwrites it.
            reg, f = pw_rwe
            addr_lit = _addr_literal(reg.address, addr_width)
            oname = _port_name(reg, f)
            hw_data = f"{reg.name}_{f.name}_i"
            hw_we = _rwe_we_name(reg, f)
            bus_v = (1 << f.width) - 1
            hw_v = bus_v ^ 1                 # differs from bus_v in bit 0
            exp = hw_v if pulse_mode == 'edge' else bus_v
            L.append(f"        // hold a bus write to {reg.name}.{f.name} for 3 "
                     f"cycles, hardware write after the first edge")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {ADDR}  <= {addr_lit};")
            L.append(f"        {WDATA} <= {dw}'h{bus_v << f.lsb:0{dw_hex}X};")
            L.append(f"        wr_en   <= 1'b1;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {hw_data} <= {f.width}'h{hw_v:X};")
            L.append(f"        {hw_we} <= 1'b1;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        {hw_we} <= 1'b0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        wr_en   <= 1'b0;")
            L.append(f"        @(posedge {CLK});")
            L.append(f"        #1;")
            L.append(
                f'        check_val({oname}, {dw}\'h{exp:X}, '
                f'"{reg.name}.{f.name} after held bus write + hw write");'
            )
        L.append("")

    # Run last so writes to neighbouring fields cannot affect earlier checks.
    if pw_rw is not None:
        reg, f = pw_rw
        addr_lit = _addr_literal(reg.address, addr_width)
        mask = (1 << f.width) - 1
        expected = mask if pulse_mode == 'edge' else 0
        oname = _port_name(reg, f)
        L.append("        // Change data without dropping wr_en.")
        L.append(f"        @(posedge {CLK});")
        L.append(f"        {ADDR} <= {addr_lit};")
        L.append(f"        {WDATA} <= {dw}'h{mask << f.lsb:X};")
        L.append("        wr_en <= 1'b1;")
        L.append(f"        @(posedge {CLK});")
        L.append(f"        {WDATA} <= {dw}'h0;")
        L.append(f"        #1; check_val({oname}, {dw}'h{mask:X}, "
                 f'"{reg.name}.{f.name} first RW sample");')
        L.append(f"        repeat (2) @(posedge {CLK});")
        L.append("        wr_en <= 1'b0;")
        L.append(f"        #1; check_val({oname}, {dw}'h{expected:X}, "
                 f'"{reg.name}.{f.name} held RW write ({pulse_mode})");')
        L.append("")

    # ------------------------------------------------------------------
    # Test: Undefined address reads as 0
    # ------------------------------------------------------------------
    L.append("        // =========================================================")
    L.append('        $display("--- Test: Undefined address reads as 0 ---");')
    L.append("        // =========================================================")

    # Find an address that is not used
    used_addrs = {reg.address for reg in registers}
    max_addr = (1 << addr_width) - 1
    undef_addr = None
    # Try addresses just beyond the last register
    candidate = max(used_addrs) + stride if used_addrs else 0
    if candidate <= max_addr:
        undef_addr = candidate
    else:
        # Try address 0 if not used (unlikely but handle it)
        for a in range(0, max_addr + 1):
            if a not in used_addrs:
                undef_addr = a
                break

    if undef_addr is not None:
        addr_lit = _addr_literal(undef_addr, addr_width)
        L.append(
            f"        {rd_call}({addr_lit}, rd_data);"
        )
        L.append(
            f'        check_val(rd_data, {dw}\'h{0:0{dw_hex}X}, '
            f'"undefined addr reads 0");'
        )
    L.append("")

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    L.append("        // =========================================================")
    L.append("        // Summary")
    L.append("        // =========================================================")
    L.append('        if (errors == 0)')
    L.append('            $display("PASS: All tests passed.");')
    L.append('        else')
    L.append('            $display("FAIL: %0d errors.", errors);')
    L.append("")
    L.append("        $finish;")
    L.append("    end")
    L.append("")
    L.append("endmodule")
    L.append("")

    return "\n".join(L)


# ============================================================================
# C header generation
# ============================================================================

# ======================================================================
# HTML documentation
# ======================================================================

# Tags permitted inside the comments column.  Everything else is
# escaped, so a comment containing "count < 256 & mode == RUN" renders
# as text rather than as malformed markup.  None of these take
# attributes, which keeps the whitelist safe without an HTML parser.
HTML_ALLOWED_TAGS = ('br', 'b', 'i', 'code', 'ul', 'ol', 'li', 'sub', 'sup')

_HTML_TAG_RE = re.compile(
    r'&lt;(/?(?:' + '|'.join(HTML_ALLOWED_TAGS) + r')\s*/?)&gt;',
    re.IGNORECASE
)

# Tags that must be balanced; br is void so it is excluded.
_HTML_PAIRED_TAGS = tuple(t for t in HTML_ALLOWED_TAGS if t != 'br')


def check_comment_markup(comment, where):
    """Reject unbalanced whitelist tags in a comment.

    An unclosed <b> silently reflows the rest of the table in a browser,
    so it is better caught here than discovered in the rendered output.
    """
    stack = []
    for m in re.finditer(r'<\s*(/?)\s*([A-Za-z]+)\s*/?\s*>', comment):
        closing, tag = m.group(1), m.group(2).lower()
        if tag not in _HTML_PAIRED_TAGS:
            continue
        if closing:
            if not stack or stack[-1] != tag:
                raise ValueError(
                    f"{where}: comment has a stray closing </{tag}>"
                )
            stack.pop()
        else:
            stack.append(tag)
    if stack:
        raise ValueError(
            f"{where}: comment has an unclosed <{stack[-1]}> tag"
        )


def html_cell(text):
    """Escape a comment, then restore the whitelisted tags."""
    return _HTML_TAG_RE.sub(r'<\1>', html.escape(text, quote=False))


def generate_html(registers, module_name, addr_width, data_width, stride,
                  base_addr, apb=False, sync=False, pulse_mode='edge'):
    """Emit a single self-contained HTML register map table.

    One table, one row per field, with the address and register name
    merged across a register's fields via rowspan.  Opens directly in a
    browser and imports into Word, Excel and LibreOffice; pandoc converts
    it to docx with the comment-column markup intact.
    """
    for reg in registers:
        for field in reg.fields:
            check_comment_markup(
                field.comment, f"Register '{reg.name}', field '{field.name}'"
            )

    iface = 'APB' if apb else ('Simple (registered read)' if sync
                               else 'Simple (combinational read)')
    dw_hex = (data_width + 3) // 4

    L = []
    L.append('<!DOCTYPE html>')
    L.append('<html lang="en">')
    L.append('<head>')
    L.append('<meta charset="utf-8">')
    L.append(f'<title>{html.escape(module_name)} register map</title>')
    L.append('<style>')
    L.append('body { font-family: sans-serif; margin: 2em; }')
    L.append('table { border-collapse: collapse; }')
    L.append('th, td { border: 1px solid #888; padding: 4px 8px;'
             ' vertical-align: top; text-align: left; }')
    L.append('th { background: #eee; }')
    L.append('td.addr, td.reg { font-family: monospace;'
             ' white-space: nowrap; }')
    L.append('td.bits, td.rst { font-family: monospace;'
             ' white-space: nowrap; }')
    L.append('dl.cfg dt { font-weight: bold; float: left;'
             ' width: 12em; clear: left; }')
    L.append('</style>')
    L.append('</head>')
    L.append('<body>')
    L.append(f'<h1>{html.escape(module_name)} register map</h1>')

    # Configuration block: the address map depends on these, and they
    # live only on the command line otherwise.
    L.append('<dl class="cfg">')
    L.append(f'<dt>Bus interface</dt><dd>{iface}</dd>')
    L.append(f'<dt>Data width</dt><dd>{data_width} bits</dd>')
    L.append(f'<dt>Address width</dt><dd>{addr_width} bits</dd>')
    L.append(f'<dt>Base address</dt><dd>0x{base_addr:X}</dd>')
    L.append(f'<dt>Address stride</dt><dd>{stride}</dd>')
    L.append(f'<dt>Strobe qualification</dt><dd>{pulse_mode}-qualified</dd>')
    L.append('</dl>')

    L.append('<table>')
    L.append('<tr><th>Address</th><th>Register</th><th>Field</th>'
             '<th>Bits</th><th>Access</th><th>Reset</th>'
             '<th>Description</th></tr>')

    for reg in registers:
        fields = sorted(reg.fields, key=lambda f: f.lsb, reverse=True)
        span = len(fields)
        for i, field in enumerate(fields):
            L.append('<tr>')
            if i == 0:
                L.append(f'<td class="addr" rowspan="{span}">'
                         f'0x{reg.address:0{(addr_width + 3) // 4}X}</td>')
                L.append(f'<td class="reg" rowspan="{span}">'
                         f'{html.escape(reg.name)}</td>')

            if field.access == 'POR':
                name = '&mdash;'
                bits = 'whole reg'
                rst = '&mdash;'
            else:
                name = html.escape(field.name)
                bits = (f'{field.msb}:{field.lsb}' if field.width > 1
                        else f'{field.lsb}')
                rst = ('&mdash;' if field.access == 'RO'
                       else f'0x{field.reset:0{max(1, (field.width + 3) // 4)}X}')

            L.append(f'<td>{name}</td>')
            L.append(f'<td class="bits">{bits}</td>')
            L.append(f'<td>{field.access}</td>')
            L.append(f'<td class="rst">{rst}</td>')
            L.append(f'<td>{html_cell(field.comment)}</td>')
            L.append('</tr>')

    L.append('</table>')
    L.append(f'<p><small>Generated by reg_gen.py from the register CSV. '
             f'Do not edit.</small></p>')
    L.append('</body>')
    L.append('</html>')
    return '\n'.join(L) + '\n'


def generate_c_header(registers, module_name, data_width):
    """Generate C header with register addresses, field masks, and positions.

    Args:
        registers:   list of Register objects with .address set
        module_name: used for include guard and comment
        data_width:  data bus width (for register-wide mask type)

    Returns:
        C header file content as a string.
    """
    guard = f"{module_name.upper()}_REGS_H"
    L = []

    L.append("/* Generated by reg_gen.py -- DO NOT EDIT */")
    L.append(f"#ifndef {guard}")
    L.append(f"#define {guard}")
    L.append("")

    prefix = module_name.upper()

    # Read-modify-write caveat, emitted only when it applies.  The
    # person writing an RMW is reading this file, not the README.
    w1c_regs = sorted({reg.name for reg in registers
                       for f in reg.fields if f.access == 'W1C'})
    por_regs = sorted({reg.name for reg in registers if reg.has_por})
    if w1c_regs or por_regs:
        L.append("/*")
        L.append(" * Read-modify-write caution")
        L.append(" *")
        if w1c_regs:
            L.append(" * Writing 1 to a W1C bit clears it.  Reading is")
            L.append(" * fine, but a read-modify-write meant to update")
            L.append(" * some other field in these registers also")
            L.append(" * acknowledges every flag set at the time of the")
            L.append(" * read.  Acknowledge by writing a mask of just the")
            L.append(" * flags being cleared:")
            for name in w1c_regs:
                L.append(f" *     {name}")
        if w1c_regs and por_regs:
            L.append(" *")
        if por_regs:
            L.append(" * Reading these registers has a side effect, so the")
            L.append(" * read half of a read-modify-write fires the read")
            L.append(" * pulse:")
            for name in por_regs:
                L.append(f" *     {name}")
        L.append(" */")
        L.append("")

    # Addresses, masks and reset values carry a U suffix so they are
    # unsigned whatever their magnitude (MISRA C:2012 Rule 7.2).  No UL is
    # needed: a U-suffixed hex constant that does not fit unsigned int
    # takes unsigned long (C99 6.4.4.1), so 32-bit masks stay correct on
    # targets with a 16-bit int.  Positions stay plain int shift counts.
    L.append("/* Addresses, masks and reset values are unsigned (U suffix). */")
    L.append("")
    # Register addresses
    L.append("/* Register addresses */")
    for reg in registers:
        name = f"{prefix}_{reg.name.upper()}_ADDR"
        L.append(f"#define {name:<40s} 0x{reg.address:02X}U")
    L.append("")

    # Per-field masks, positions, and reset values
    L.append("/* Field masks, bit positions, and reset values */")
    for reg in registers:
        for field in reg.fields:
            if field.access == 'POR':
                continue  # POR is a side-effect, no data field
            base = f"{prefix}_{reg.name.upper()}_{field.name.upper()}"
            mask = ((1 << field.width) - 1) << field.lsb
            L.append(f"#define {(base + '_MSK'):<40s} 0x{mask:0{(data_width+3)//4}X}U")
            L.append(f"#define {(base + '_POS'):<40s} {field.lsb}")
            rst = f"#define {(base + '_RST'):<40s} 0x{field.reset:0{(field.width+3)//4}X}U"
            if field.access == 'RO':
                # Kept so existing firmware still builds; an RO field has
                # no storage, its value after reset is the input's.
                rst += "  /* RO: no reset, reads the input */"
            L.append(rst)
        L.append("")

    # Register-level reset values
    L.append("/* Register reset values (storage fields only; RO bits read the")
    L.append("   input and are 0 here) */")
    for reg in registers:
        reset_val = 0
        for field in reg.fields:
            if field.access in ('RW', 'RWE', 'W1C'):
                reset_val |= field.reset << field.lsb
        name = f"{prefix}_{reg.name.upper()}_RST"
        L.append(f"#define {name:<40s} 0x{reset_val:0{(data_width+3)//4}X}U")
    L.append("")

    L.append(f"#endif /* {guard} */")
    L.append("")

    return "\n".join(L)


# ============================================================================
# Verilog include generation
# ============================================================================

def generate_vh_include(registers, module_name, addr_width, data_width):
    """Generate Verilog include file with localparam constants.

    Args:
        registers:   list of Register objects with .address set
        module_name: used for comment
        addr_width:  address bus width (for literal formatting)
        data_width:  data bus width (for mask literal formatting)

    Returns:
        Verilog include file content as a string.
    """
    L = []

    L.append("// Generated by reg_gen.py -- DO NOT EDIT")
    L.append("")

    dw_hex = (data_width + 3) // 4

    # Register addresses
    L.append("// Register addresses")
    for reg in registers:
        name = f"{module_name.upper()}_{reg.name.upper()}_ADDR"
        L.append(
            f"localparam {name:<40s} = {_addr_literal(reg.address, addr_width)};"
        )
    L.append("")

    # Per-field masks and positions
    L.append("// Field masks, bit positions, and reset values")
    for reg in registers:
        for field in reg.fields:
            if field.access == 'POR':
                continue
            base = f"{module_name.upper()}_{reg.name.upper()}_{field.name.upper()}"
            mask = ((1 << field.width) - 1) << field.lsb
            L.append(
                f"localparam {(base + '_MSK'):<40s} = "
                f"{data_width}'h{mask:0{dw_hex}X};"
            )
            L.append(
                f"localparam {(base + '_POS'):<40s} = {field.lsb};"
            )
            L.append(
                f"localparam {(base + '_RST'):<40s} = "
                f"{_reset_literal(field)};"
                + ("  // RO: no reset, reads the input"
                   if field.access == 'RO' else "")
            )
        L.append("")

    # Register-level reset values
    L.append("// Register reset values (storage fields only; RO bits read the")
    L.append("// input and are 0 here)")
    for reg in registers:
        reset_val = 0
        for field in reg.fields:
            if field.access in ('RW', 'RWE', 'W1C'):
                reset_val |= field.reset << field.lsb
        name = f"{module_name.upper()}_{reg.name.upper()}_RST"
        L.append(
            f"localparam {name:<40s} = "
            f"{data_width}'h{reset_val:0{dw_hex}X};"
        )
    L.append("")

    return "\n".join(L)


# ============================================================================
# Main
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description='Generate Verilog-2005 register block from CSV description',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='Use --apb for APB slave interface, omit for simple bus.'
    )

    parser.add_argument('csv_file',
                        help='Input CSV file')
    parser.add_argument('module_name',
                        help='Verilog module name')
    parser.add_argument('--apb', action='store_true',
                        help='Generate APB slave interface (default: simple)')
    parser.add_argument('--sync', action='store_true',
                        help='Registered read output (simple only, adds rdata_valid)')
    parser.add_argument('--data-width', type=int, default=8,
                        choices=VALID_DATA_WIDTHS,
                        help='Data bus width in bits (default: 8)')
    parser.add_argument('--base-addr', type=str, default='0x00',
                        help='Base address (default: 0x00)')
    parser.add_argument('--addr-width', type=int, default=8,
                        help='Address bus width in bits (default: 8)')
    parser.add_argument('--addr-stride', type=int, default=None,
                        help='Address stride in bytes (default: data_width/8)')
    parser.add_argument('--pulse-mode', choices=('edge', 'level'),
                        default='edge',
                        help='Strobe qualification for all bus writes, POR '
                             'and the sync read capture: edge (default, one '
                             'update per transaction) or level (one update '
                             'per cycle the strobe is high)')
    parser.add_argument('--output', type=str, default=None,
                        help='Output file (default: <module_name>.v)')
    parser.add_argument('--c-header', type=str, nargs='?', const='',
                        default=None,
                        help='Generate C header (default: <module_name>.h)')
    parser.add_argument('--vh-include', type=str, nargs='?', const='',
                        default=None,
                        help='Generate Verilog include (default: <module_name>.vh)')
    parser.add_argument('--html', type=str, nargs='?', const='',
                        default=None,
                        help='Generate HTML register map (default: <module_name>.html)')
    parser.add_argument('--testbench', type=str, nargs='?', const='',
                        default=None,
                        help='Generate self-checking testbench (default: <module_name>_tb.v)')

    args = parser.parse_args()

    # Parse base address
    try:
        if args.base_addr.startswith(('0x', '0X')):
            base_addr = int(args.base_addr, 16)
        else:
            base_addr = int(args.base_addr, 10)
    except ValueError:
        print(f"Error: Invalid base address '{args.base_addr}'", file=sys.stderr)
        sys.exit(1)

    if base_addr < 0:
        print("Error: base address must be non-negative", file=sys.stderr)
        sys.exit(1)

    if not (1 <= args.addr_width <= 32):
        print("Error: addr_width must be 1..32", file=sys.stderr)
        sys.exit(1)

    # Determine address stride
    stride = args.addr_stride if args.addr_stride is not None else args.data_width // 8
    if stride < 1:
        print("Error: addr_stride must be >= 1", file=sys.stderr)
        sys.exit(1)

    # Check base address alignment
    if base_addr % stride != 0:
        print(
            f"Error: base address 0x{base_addr:X} is not aligned to "
            f"stride {stride}",
            file=sys.stderr
        )
        sys.exit(1)

    # Validate --sync + --apb
    if args.sync and args.apb:
        print("Error: --sync and --apb cannot be combined", file=sys.stderr)
        sys.exit(1)

    output_file = args.output or f"{args.module_name}.v"

    # Generate every requested output in memory first and write only once
    # all of them succeeded.  A validation error therefore never leaves a
    # fresh .v behind next to a non-zero exit status, which make would
    # otherwise take as up to date on the next run.
    try:
        registers = parse_csv(args.csv_file, args.data_width)
        validate_names(registers, args.module_name)
        assign_addresses(registers, base_addr, args.addr_width, stride)

        outputs = [(output_file, generate_verilog(
            registers, args.module_name, args.addr_width,
            args.data_width, stride, apb=args.apb, sync=args.sync,
            pulse_mode=args.pulse_mode
        ))]
        if args.c_header is not None:
            outputs.append((args.c_header or f"{args.module_name}.h",
                            generate_c_header(registers, args.module_name,
                                              args.data_width)))
        if args.vh_include is not None:
            outputs.append((args.vh_include or f"{args.module_name}.vh",
                            generate_vh_include(registers, args.module_name,
                                                args.addr_width,
                                                args.data_width)))
        if args.html is not None:
            outputs.append((args.html or f"{args.module_name}.html",
                            generate_html(registers, args.module_name,
                                          args.addr_width, args.data_width,
                                          stride, base_addr, apb=args.apb,
                                          sync=args.sync,
                                          pulse_mode=args.pulse_mode)))
        if args.testbench is not None:
            outputs.append((args.testbench or f"{args.module_name}_tb.v",
                            generate_testbench(registers, args.module_name,
                                               args.addr_width,
                                               args.data_width, stride,
                                               apb=args.apb, sync=args.sync,
                                               pulse_mode=args.pulse_mode)))
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except IOError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    iface = "APB" if args.apb else ("simple (sync)" if args.sync else "simple")
    try:
        for i, (fname, content) in enumerate(outputs):
            with open(fname, 'w') as f:
                f.write(content)
            if i == 0:
                print(f"Generated {fname}: {len(registers)} registers, "
                      f"{args.data_width}-bit {iface} interface")
            else:
                print(f"Generated {fname}")
    except IOError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
