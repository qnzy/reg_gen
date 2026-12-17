# reg_gen.py — Register Block Generator

Generates synthesizable Verilog-2005 register blocks from a CSV description.
One script, two bus interfaces, three data widths, with optional C headers,
Verilog includes, and self-checking testbenches.

This script is public domain / CC0.

## Quick start

```
# 8-bit simple bus, all outputs
python reg_gen.py regs.csv my_regs --testbench --c-header --vh-include --html

# 32-bit APB slave
python reg_gen.py regs.csv my_apb_regs --apb --data-width 32 --addr-width 12

# Simple bus with registered read output
python reg_gen.py regs.csv my_regs --sync --testbench

# Run test suite (requires iverilog)
cd test && make test

# Static checks: Yosys on all generated variants + C99 header compile
cd test && make lint
```

## Requirements

- Python 3.6+  (stdlib only, no external dependencies)
- Icarus Verilog (`iverilog`, `vvp`) for testbench simulation
- GTKWave for waveform viewing (optional)
- Yosys and a C99 compiler for `make lint` (optional)


## Command-line reference

```
python reg_gen.py <csv_file> <module_name> [options]
```

| Option               | Default          | Description                                 |
|----------------------|------------------|---------------------------------------------|
| `--apb`              | off              | Generate APB slave instead of simple bus     |
| `--sync`             | off              | Registered read output (simple only)         |
| `--data-width W`     | 8                | Data bus width: 8, 16, or 32                |
| `--base-addr ADDR`   | 0x00             | Base address (hex or decimal)               |
| `--addr-width W`     | 8                | Address bus width in bits (1–32)            |
| `--addr-stride N`    | data_width / 8   | Address stride in bytes                     |
| `--pulse-mode MODE`  | `edge`           | Strobe qualification for all bus writes, POR and synchronous reads: `edge` or `level` |
| `--output FILE`      | `<module>.v`     | Verilog output file                         |
| `--c-header [FILE]`  | off / `<mod>.h`  | Generate C header with defines              |
| `--vh-include [FILE]`| off / `<mod>.vh` | Generate Verilog include with localparams   |
| `--html [FILE]`      | off / `<mod>.html` | Generate HTML register map                |
| `--testbench [FILE]` | off / `<mod>_tb.v` | Generate self-checking testbench          |

The `--c-header`, `--vh-include`, `--html`, and `--testbench` flags accept an
optional filename argument.  If omitted, the default name is derived from the module
name.  If the flag itself is omitted, the file is not generated.


## CSV format

| Column       | Required | Description                                       |
|--------------|----------|---------------------------------------------------|
| `reg_name`   | yes      | Register name (empty = inherit from previous row)  |
| `field_name` | yes      | Field name within the register                     |
| `lsb`        | yes      | Least significant bit (0 to data_width−1)          |
| `msb`        | yes      | Most significant bit (0 to data_width−1)           |
| `access`     | yes      | Access mode (see below)                            |
| `reset`      | yes      | Reset value: decimal, `0x` hex, or `0b` binary     |
| `comments`   | no       | Ignored by generator                               |

Example (8-bit):

```csv
reg_name,field_name,lsb,msb,access,reset,comments
control,enable,0,0,RW,0,Enable bit
control,mode,1,3,RWE,0x5,Mode with HW override
,irq_en,7,7,RW,1,Inherits 'control' register
status,ready,0,0,RO,,Ready flag
status,flags,4,7,W1C,0,Interrupt flags
command,start,0,0,POW1,0,Start pulse
irq_ack,data,0,7,RO,,IRQ source
irq_ack,,,,POR,,Read pulse
config,value,0,7,RW,0b10101010,Config byte
```

Rules:

- Empty lines are skipped.
- If `reg_name` is empty, the field is added to the previous register.
  The first row must have a non-empty `reg_name`.
- `lsb` must be ≤ `msb`.
- Fields within a register must not overlap (except POR, which is an
  overlay).
- Registers are assigned addresses in order of first appearance.
- RO fields: `reset` must be empty (no storage in register block).
- POW1 fields: `reset` must be `0`.
- POR rows: `field_name`, `lsb`, `msb`, and `reset` must all be empty.

### The comments column

The `comments` column carries the register-map documentation and is
emitted by `--html`. It is ignored by every other output.

**Always quote it.** A comment containing a comma, a double quote or a
newline must be quoted per normal CSV rules, and quoting one that does
not need it costs nothing — `"simple"` parses identically to `simple`.
Quoting unconditionally removes the judgement call, and an unquoted
comma is rejected rather than silently truncating the text:

```
adc_ctrl,mode,1,3,RW,0,"Operating mode.<br>0 = idle<br>1 = run"
adc_ctrl,en,0,0,RW,0,"Enable. Assert only when count < 256 & mode == RUN."
```

A small set of HTML tags may be used inside a comment and passes through
to the generated table: `br`, `b`, `i`, `code`, `ul`, `ol`, `li`, `sub`,
`sup`. Everything else is escaped, so `count < 256 & mode == RUN`
renders as written rather than as broken markup. Tags that must be
paired are checked for balance; an unclosed `<b>` is an error, since it
would otherwise reflow the rest of the table.

Quoting and markup do not interact — the CSV quotes are consumed by the
parser and never reach the HTML.

### Name rules

Ports are named `<reg>_<field>_<suffix>`, so register and field names
share one flat namespace. Both must match `[A-Za-z_][A-Za-z0-9_]*`, and
the generator rejects anything that would produce broken or ambiguous
Verilog:

- duplicate field names within one register
- any two fields producing the same port name — for example register
  `a_b` field `c` and register `a` field `b_c` both yield `a_b_c_o`
- the field name `rd_pulse`, reserved for the POR port
- port names colliding with bus or internal signals

Names are **case-sensitive in the Verilog but case-folded in the C
header and `.vh` include**, which gives that second namespace its own
collisions:

- registers named `ctrl` and `CTRL` generate distinct, legal Verilog
  ports but a single `<MOD>_CTRL_ADDR` define with two different values
- register `ctrl` field `x` and register `ctrl_x` both generate
  `<MOD>_CTRL_X_RST` — the field's reset and the register's composite
  reset — with no Verilog port collision at all

A duplicate `localparam` is a Verilog compile error, so the `.vh` case
is at least loud. A duplicate `#define` is only a warning, and the last
definition silently wins, so firmware would read the wrong mask or
address. Both are rejected, whether or not `--c-header` and
`--vh-include` were requested, so that adding those flags later cannot
break a CSV that previously worked.

Consistent casing throughout a register map is the simplest way to stay
clear of all of this; mixed casing is accepted as long as nothing
collides.

Verilog reserved words *are* allowed as register and field names, because
they only ever appear as part of a larger identifier: a register named
`config` produces `config_value_o`, which is a perfectly legal port name.
The module name itself must not be a reserved word.


## Access modes

### RO — Read-Only

External status inputs.  No storage inside the register block; the read
mux connects directly to an input port.  The `reset` column must be
empty.

```
Port:    input wire [w-1:0] <reg>_<field>_i
```

### RW — Read-Write

Configuration and control registers.  Stored in flip-flops with
asynchronous reset.  Software writes via the bus; the current value is
available on the output port at all times.

```
Port:    output reg [w-1:0] <reg>_<field>_o
```

### RWE — Read-Write External

Like RW, but hardware can also write.  A per-field active-high write
enable (`_we_i`) and data input (`_i`) are provided.  When `_we_i` is
high, the hardware data takes priority over a simultaneous bus write.
Each RWE field gets its own always block so the enables are independent.

The enable is active-high so that the usual tie-off of an unused input
(0) leaves the bus in control.  Earlier versions used an active-low
`_we_n`; tied to 0 that made the field permanently hardware-owned and
silently discarded every bus write.  **Breaking change:** existing
instantiations must invert their enable.

```
Ports:   output reg  [w-1:0] <reg>_<field>_o
         input  wire [w-1:0] <reg>_<field>_i
         input  wire         <reg>_<field>_we_i
```

### W1C — Write-1-to-Clear

Interrupt-style status flags.  Hardware sets bits via a dedicated
`_set_i` input.  Software clears individual bits by writing 1 to them;
writing 0 has no effect.

**Hardware set has precedence over software clear.** If hardware sets a
bit in the same cycle a write clears it, the bit stays set:

```verilog
q <= ((wr_en && addr == A) ? (q & ~wdata_slice) : q) | set_i;
```

The clear mask is applied to the *current* value — the value software
could actually have observed — and the hardware set is OR'd on
afterwards. Software can therefore only clear events it has already had
the chance to see, which is what keeps the read-modify-write in an
interrupt handler from silently discarding an event that arrived while
the handler was running.

```
Ports:   output reg  [w-1:0] <reg>_<field>_o
         input  wire [w-1:0] <reg>_<field>_set_i
```

### POW1 — Pulse on Write 1

Self-clearing command strobes.  The output pulses high for exactly one
clock cycle per write transaction in which software writes a 1 to the
corresponding bit.  Always reads back as 0.  Multiple POW1 fields may
coexist in the same register.

The pulse is qualified by a rising-edge detect on the write strobe, not
by its level, so holding `wr_en` high across several cycles still
produces a single pulse.  See [Strobe qualification](#strobe-qualification).

Must be exactly 1 bit wide.  The `reset` column must be `0`.

Note that a POW1 field shares its register with any other fields you put
there, so the write that fires the strobe also rewrites every RW field in
that register.  Command strobes are usually best kept in a dedicated
register.

```
Port:    output reg  <reg>_<field>_p_o
```

### POR — Pulse on Read

Whole-register side-effect on read.  The output pulses high for exactly
one clock cycle per read transaction addressing the register, using the
same rising-edge detect on `rd_en` as POW1 (see
[Strobe qualification](#strobe-qualification)).  Does not affect read
data — it is an overlay that coexists with the register's data fields
(RO, RW, RWE, W1C).

The `field_name`, `lsb`, `msb`, and `reset` columns must all be empty
for POR rows — POR is a register-level attribute, not a field.  The
port name is always `<reg>_rd_pulse_o`.  Maximum one POR per register.

```
Port:    output reg  <reg>_rd_pulse_o
```

The pulse is registered: it is high in the cycle after the read
strobe, and logic driven by it acts one cycle later still. Read data is
captured before that (with the SPI slave, about one SCLK period before,
see [POR and the serial slaves](#por-and-the-serial-slaves)). POR suits
side effects on state that cannot change in between, such as advancing
a FIFO that nothing else pops. For event flags, prefer W1C: a
clear-on-read built on the POR pulse loses an event that arrives
between capture and clear.


### Software access patterns

Not every field can be written with a read-modify-write. Firmware and
bench scripts commonly reach for

```c
v = read(ADDR); v = (v & ~MSK) | (val << POS); write(ADDR, v);
```

which is correct for RO, RW and RWE, and wrong for the rest:

| Mode | Read-modify-write | Correct access |
| ---- | ----------------- | -------------- |
| RO   | n/a               | read only |
| RW   | safe              | RMW |
| RWE  | safe              | RMW |
| W1C  | **destructive**   | write an explicit acknowledge mask |
| POW1 | safe by accident  | write only the bits to pulse |
| POR  | **side effect**   | avoid RMW on the register |

**W1C is the dangerous one.** Reading a W1C register is entirely normal
— it is how software learns which events fired. The hazard is writing
back a value that came from a read, because writing 1 to a W1C bit
clears it. A read-modify-write intended to update some *other* field in
the same register therefore acknowledges every flag that happened to be
set at the time of the read:

```c
v = read(STAT);                      /* flags 0b1010 are pending  */
write(STAT, (v & 0x0F) | (5 << 4));  /* meant to set cfg = 5 ...  */
                                     /* ... also cleared both flags */
```

The normal acknowledge idiom is safe, and is worth distinguishing from
the above. Reading the register and writing back exactly the bits you
observed clears those and only those. A flag that arrives after the
read is not present in the value written, so it is not cleared, and the
hardware precedence rule preserves one arriving in the same cycle as the
write.

The practical rules: give W1C fields their own register wherever
possible, and when acknowledging, write a mask of the flags being
acknowledged rather than a read-back of the whole register.

**POR** makes the read half of an RMW a side effect: an attempted write
to any field in that register also fires the read pulse. Prefer keeping
POR registers free of writable fields.

**POW1** happens to be safe under RMW because the bits always read as 0,
but a direct masked write is clearer and does not depend on that.

The generated C header and `.vh` provide masks and positions but no
access logic, so these rules are the caller's responsibility. When a
design contains W1C or POR registers, the C header repeats this caution
at the top and names the affected registers.

## Bus interfaces

### Simple (default)

Active-low async reset.  Directly exposed write/read enable strobes.

| Signal              | Dir | Description                          |
|---------------------|-----|--------------------------------------|
| `clk`               | in  | Clock                                |
| `rst_n`             | in  | Active-low asynchronous reset        |
| `addr[W-1:0]`       | in  | Address bus                          |
| `wr_en`             | in  | Write enable (1-cycle strobe)        |
| `rd_en`             | in  | Read enable (1-cycle strobe)         |
| `wdata[D-1:0]`      | in  | Write data                           |
| `rdata[D-1:0]`      | out | Read data                            |
| `rdata_valid`        | out | Read data valid (`--sync` only)      |

By default, the read path is purely combinational — `rdata` reflects
whatever `addr` points at, regardless of `rd_en`.  The `rd_en` signal
is only used to trigger POR side-effects.

With `--sync`, `rdata` is registered: valid one clock cycle after
`rd_en` is asserted, indicated by `rdata_valid` going high for one
cycle.  The capture follows `--pulse-mode` (see Strobe qualification):
with the default `edge`, a held `rd_en` captures once and gives one
`rdata_valid` pulse.  Cannot be combined with `--apb`.

### APB (`--apb`)

Standard ARM AMBA APB (APB3) interface.  Zero wait-state, no error
signaling.

| Signal              | Dir | Description                          |
|---------------------|-----|--------------------------------------|
| `PCLK`              | in  | Clock                                |
| `PRESETn`           | in  | Active-low asynchronous reset        |
| `PSEL`              | in  | Peripheral select                    |
| `PENABLE`           | in  | Enable (access phase)                |
| `PWRITE`            | in  | 1 = write, 0 = read                 |
| `PADDR[W-1:0]`      | in  | Address bus                          |
| `PWDATA[D-1:0]`     | in  | Write data                           |
| `PRDATA[D-1:0]`     | out | Read data                            |
| `PREADY`            | out | Always 1 (zero wait-state)           |
| `PSLVERR`           | out | Always 0 (no error reporting)        |

`PSTRB` is not implemented.  This is permitted by the APB4 spec (PSTRB
is optional), but it means every write is a full-width write.  Software
must use full-word accesses; narrow writes (e.g. byte stores to a 32-bit
slave) will overwrite adjacent fields with stale PWDATA bits.

Internal write/read enables are derived as:

```verilog
wire apb_write = PSEL & PENABLE &  PWRITE;
wire apb_read  = PSEL & PENABLE & ~PWRITE;
```

`PRDATA` is gated by `PSEL` and reads as zero while the block is
deselected:

```verilog
assign PRDATA = PSEL ? rdata_mux : {D{1'b0}};
```

The APB specification only defines what the *selected* slave drives, so
what an unselected slave presents is unspecified and no interconnect may
depend on it.  Forcing zero therefore works with interconnects that OR
all slave read buses together as well as with mux-style ones that ignore
the value, at a cost of one gate level on a path that has the whole
setup-plus-access window to settle.

The gate is on `PSEL` alone rather than `PSEL & PENABLE`, so read data is
valid throughout both bus phases.  Narrowing it to the access phase
would still satisfy the specification but leaves no margin for a bridge
that samples early.


## Strobe qualification

Some updates must happen once per bus transaction, not once per cycle
the strobe is high.  A master that holds `wr_en` for three cycles would
otherwise fire a command strobe three times, or — worse — re-apply a
W1C acknowledge after a new event arrived and silently discard it.  By
default the generator therefore inserts a rising-edge detect:

```verilog
always @(posedge clk or negedge rst_n)
    if (!rst_n) wr_en_d <= 1'b0;
    else        wr_en_d <= wr_en;

wire wr_stb = wr_en & ~wr_en_d;
```

In edge mode the following use `wr_stb` / `rd_stb`:

| Update | Why it is edge-qualified |
| ------ | ------------------------ |
| RW bus write | sample address and data once, even if they change during the hold |
| POW1 pulse | one pulse per transaction |
| W1C clear | a repeated clear would erase an event set after the first edge |
| RWE bus write | a repeated bus write would overwrite a later hardware write |
| POR pulse | one pulse per transaction |
| `--sync` read capture, `rdata_valid` | one capture and one valid per read |

**Compatibility change.** Earlier versions updated ordinary RW fields on
every active clock. In default edge mode, all bus writes now sample address
and data on the first clock with `wr_en` high. Later address and data
changes are ignored until a clock samples `wr_en` low. Use
`--pulse-mode level` for a write on every active clock. The choice applies
to the entire block, including side effects.

Hardware RWE writes and W1C sets remain active independently on every
clock. Combinational read data still follows the address. Legal APB
transfers are unchanged because each setup phase drops `PENABLE`.

For a single-cycle strobe the timing is **identical** to the
level-qualified version: on the first edge at which `wr_en` is high,
`wr_en_d` is still 0, so the update happens in exactly the same cycle.
The cost is up to two flip-flops (`wr_en_d`, `rd_en_d`), emitted only
when a field or option above needs them.

The assumption this introduces is that the strobe returns low between
transactions.  That always holds for APB, where `PENABLE` drops between
transfers, and for any conventional single-cycle strobe.  It does *not*
hold for a master that keeps `wr_en` asserted across back-to-back
writes — under `--pulse-mode edge` such a master gets one update for the
whole burst.  If your bus works that way, use `--pulse-mode level`,
which qualifies on the raw strobe level.

| `--pulse-mode` | Qualifier | 1-cycle strobe | 3-cycle strobe | Extra flops |
| -------------- | --------- | -------------- | -------------- | ----------- |
| `edge` (default) | `wr_en & ~wr_en_d` | 1 update | 1 update | ≤ 2 |
| `level`          | `wr_en`            | 1 update | 3 updates | 0 |

## HTML register map

`--html` writes one self-contained file: a configuration block followed
by a single table, one row per field, with the address and register name
merged across each register's fields using `rowspan`.

The configuration block records the bus interface, data width, address
width, base address, stride and strobe mode. These determine the address
map but otherwise exist only on the command line, so without them the
document cannot be regenerated or checked — the CSV alone does not
describe where the registers are.

The file opens in a browser and imports directly into Word, Excel and
LibreOffice. `pandoc -f html -t docx map.html -o map.docx` converts it
with the comment-column markup intact, including line breaks and lists
inside cells.

Only the `comments` column supports markup; every other cell is
generated. There is no Markdown output: GitHub-flavoured pipe tables
cannot hold multi-line cells, and an HTML table embedded in Markdown is
silently dropped by pandoc's docx writer.

## Addressing

Registers are assigned sequential byte-addresses starting at `--base-addr`
with a stride of `--addr-stride` (default: `data_width / 8`):

| Data width | Default stride | Example addresses              |
|------------|----------------|--------------------------------|
| 8          | 1              | 0x00, 0x01, 0x02, ...         |
| 16         | 2              | 0x00, 0x02, 0x04, ...         |
| 32         | 4              | 0x00, 0x04, 0x08, ...         |

Override with `--addr-stride` for non-standard layouts (e.g. `--addr-stride 1`
for register-index addressing on a 32-bit bus).

The base address must be aligned to the stride.


## Port naming convention

| Access | Port name                            | Direction  |
|--------|--------------------------------------|------------|
| RO     | `<reg>_<field>_i`                    | input      |
| RW     | `<reg>_<field>_o`                    | output reg |
| RWE    | `<reg>_<field>_o`, `<reg>_<field>_i`, `<reg>_<field>_we_i` | out reg, in, in |
| W1C    | `<reg>_<field>_o`, `<reg>_<field>_set_i` | out reg, in |
| POW1   | `<reg>_<field>_p_o`                  | output reg |
| POR    | `<reg>_rd_pulse_o`                   | output reg |


## Generated outputs

### Verilog module (`<module>.v`)

The primary output.  Contains the full register block with ANSI-style
module declaration, register map comment header, and clearly separated
always blocks per access mode.  Synthesizable, Yosys-clean, Verilog-2005.

### C header (`--c-header`)

Contains `#define`s for register addresses, field masks (shifted to
position), field bit positions, field reset values, and whole-register
reset values.  The prefix is `<MODULE_NAME>_<REG>_<FIELD>_`.

```c
#define MY_REGS_CONTROL_ADDR            0x00U
#define MY_REGS_CONTROL_ENABLE_MSK      0x01U
#define MY_REGS_CONTROL_ENABLE_POS      0
#define MY_REGS_CONTROL_ENABLE_RST      0x0U
#define MY_REGS_CONTROL_RST             0x0BU  /* composite reset */
```

Addresses, masks and reset values carry a `U` suffix (MISRA C:2012
Rule 7.2); positions are plain `int` shift counts.  `UL` is not needed:
a `U`-suffixed hex constant that does not fit `unsigned int` takes
`unsigned long` (C99 6.4.4.1), so 32-bit masks are correct on targets
with a 16-bit `int`.

RO fields have no storage. Their `_RST` define is kept (as 0) so that
code referring to it still builds, but it carries a
`/* RO: no reset, reads the input */` comment, and the composite
register `_RST` covers storage fields only. The `.vh` include and the
register-map comment in the generated Verilog follow the same rule.

Masks are shifted to position, ready for use in read-modify-write:

```c
val = (val & ~MY_REGS_CONTROL_MODE_MSK)
    | ((new_mode << MY_REGS_CONTROL_MODE_POS) & MY_REGS_CONTROL_MODE_MSK);
```

### Verilog include (`--vh-include`)

Same information as the C header, but as Verilog `localparam` declarations
with properly sized literals:

```verilog
localparam MY_REGS_CONTROL_ADDR        = 8'h00;
localparam MY_REGS_CONTROL_ENABLE_MSK  = 8'h01;
localparam MY_REGS_CONTROL_ENABLE_POS  = 0;
localparam MY_REGS_CONTROL_ENABLE_RST  = 1'b0;
localparam MY_REGS_CONTROL_RST         = 8'h0B;
```

### HTML register map (`--html`)

A single self-contained table covering every register and field, with
the generation settings recorded alongside it. See
[HTML register map](#html-register-map) for the layout and for how the
`comments` column is handled.

### Self-checking testbench (`--testbench`)

A Verilog-2005 testbench that exercises every register and field.
Tests performed:

- **Reset values** — reads all registers immediately after reset,
  verifies against expected composite reset values.
- **rdata_valid timing** (sync mode only) — verifies `rdata_valid`
  asserts one cycle after `rd_en` and deasserts the cycle after.
- **RW/RWE write/readback** — writes all-ones and all-zeros to each
  RW/RWE register, reads back and verifies.
- **RWE hardware write** — bus-writes all-ones to the RW/RWE fields,
  then drives an alternating pattern (bit 0 clear, so never equal to the
  bus value) on `_i` with `_we_i` asserted and verifies it takes effect.
  Then drives 0 against a simultaneous all-ones bus write and verifies
  hardware wins, and finally returns the RW/RWE fields to 0 so the
  whole-register checks that follow are exact.
- **RO passthrough** — drives RO input ports to all-ones and all-zeros,
  reads register and verifies passthrough.
- **W1C** — hardware set via `_set_i`, software clear via write-1,
  simultaneous set+clear (verifies the hardware set wins and the flag
  stays asserted), and a follow-up clear once the set input is released.
- **POW1** — writes 1 to each POW1 bit, verifies pulse is high for
  exactly one cycle, then auto-clears.  Reads back register and
  verifies POW1 bits are 0.
- **POR** — reads register, verifies pulse is high for one cycle, then
  auto-clears.
- **Held strobe** — holds `wr_en`/`rd_en` high for three cycles and
  counts the resulting POW1/POR pulses and, with `--sync`, the
  `rdata_valid` pulses.  Also holds a W1C acknowledge while a new event
  arrives after the first edge, and holds a bus write to an RWE field
  while hardware writes it after the first edge: in edge mode the event
  and the hardware value must survive.  Finally changes the data of a
  held RW write after the first edge: edge mode keeps the first sample,
  level mode takes the last.
  (Simple interface only; a legal APB transfer cannot hold the strobe.)
- **Undefined address** — reads an unallocated address, verifies 0.

The testbench prints `PASS` or `FAIL` with a count of errors.  VCD
waveform output is enabled by default.


## Error detection

The generator validates and reports errors for:

- Missing required CSV columns
- Invalid access types
- Bit indices out of range
- `lsb` > `msb`
- Overlapping fields in the same register
- POW1 not exactly 1 bit wide
- POR with non-empty `field_name`, `lsb`, `msb`, or `reset`
- RO with non-empty `reset`
- POW1 with `reset` ≠ 0
- RW, RWE, or W1C with empty `reset`
- Multiple POR fields in the same register
- Empty `reg_name` on first field definition
- Address overflow for given address width
- Reset value does not fit in field width
- Base address not aligned to stride
- Register or field names that are not usable in a Verilog identifier
- Duplicate field names within a register
- Two fields generating the same port name
- Field named `rd_pulse` (reserved for POR)
- Module name that is a Verilog-2005 reserved word
- Names that collide once folded to upper case for the C header or `.vh`
- Rows with more fields than the header declares (unquoted comma in a comment)
- Unbalanced markup tags in the comments column (checked whether or not
  `--html` is requested)

All outputs are generated in memory and written only once every one of
them has succeeded, so a rejected CSV leaves no file behind.


## Test suite

The `test/` directory contains a Makefile and CSV files that exercise
the generator across 9 configurations, plus two checks that are not
generated from the same model as the RTL:

| Config                | Data | Interface | Notes                  |
|-----------------------|------|-----------|------------------------|
| `regs_8s_simple`      | 8    | simple    | + C header, Verilog include |
| `regs_8a_apb`         | 8    | APB       | + C header, Verilog include |
| `regs_8s_sync`        | 8    | sync      | rdata_valid timing     |
| `regs_32s_simple`     | 32   | simple    | 12-bit addr, + headers |
| `regs_32a_apb`        | 32   | APB       | 12-bit addr, + headers |
| `regs_32s_sync`       | 32   | sync      | 12-bit addr            |
| `regs_16s_simple_base`| 16   | simple    | base=0x20, 12-bit addr |
| `regs_16a_apb_stride` | 16   | APB       | stride=4               |
| `regs_8s_level`       | 8    | simple    | `--pulse-mode level`   |

### Independent checks

The generated testbenches derive their expected values from the same
Python code that emits the RTL. That catches implementation slips — a
wrong bit slice, a wrong address literal — but it structurally cannot
catch a mistake in the *specification*, because the checker and the
design agree by construction — a generated testbench cannot tell you
that the specification it encodes is the one you meant.

Two targets exist to cover that gap:

- `make indep` builds `test/indep_tb.v`, a hand-written testbench whose
  expectations come from this README rather than from the generator. It
  covers W1C set/clear priority (including partial and concurrent
  cases), POW1/POR pulse timing and width, write-0 and wrong-address
  non-effects, RWE enable polarity and hardware priority, and the
  held-strobe cases: one POW1/POR pulse, a W1C acknowledge that must not
  erase an event raised mid-hold, and a held bus write that must not
  overwrite a later hardware write to an RWE field.
- `make indep-apb` builds `test/indep_apb_tb.v`, the APB counterpart.
  It covers `PRDATA` gating, validity across both bus phases, that no
  write commits without `PSEL` and `PENABLE` together, and one strobe
  pulse per transfer.
- `make serial` builds `test/spi_if_tb.v` and `test/i2c_if_tb.v`, master
  bus-functional models for `if/spi_slave.v` and `if/i2c_slave.v` driving
  a generated register block. They cover burst read and write with
  address auto-increment, saturation at 0x7F, read side-effect
  accounting, device-address matching, and pad-enable gating. The SPI
  model also checks reset under CS, recovery on the first new frame,
  and a frame aborted in the middle of a byte. The I2C model is also run
  with zero SDA hold and the slave seeing SCL late, with a
  minimum-length START hold, and with the master changing SDA only 4 ns
  (less than one sys_clk period) before SCL rises, to exercise both
  sides of START/STOP detection.
- `make serial-sweep` (part of `make test`) checks both slaves with
  independently varied high and low times, including the table
  boundaries, and the I2C slave with SDA changing 1, 4 and 9 ns before
  SCL rises, each over ten phase offsets. Burst data alternates MSBs.
- `make i2c-sweep` (not part of `make test`) sweeps the I2C slave's
  `HOLD_CYC` against skew, tHD;STA and clock ratio over every sys_clk
  phase and asserts the limits documented in `if/i2c_slave.v`.
- `make lint` (not part of `make test`) runs Yosys over every test CSV
  in every interface and pulse mode, plus both serial slaves, and fails
  on any warning; it also compiles every generated C header as C99 with
  `-Wall -Wextra -pedantic -Werror`.
- `make errors` runs `test/run_errors.sh`, which asserts that every
  malformed CSV is rejected with a non-zero exit status *and* that legal
  ones — such as a register named `config` — are still accepted.

Coverage is measured by mutation testing. `make mutate` injects
thirty deliberate bugs into a throwaway copy of the generator (or of
`if/spi_slave.v` / `if/i2c_slave.v`), one at a time, and reports which
target catches each. `make mutate` exits
non-zero if any survives or does not apply. It is not part of
`make test` because it rebuilds the suite once per mutant. Results
worth knowing:

- An off-by-one in `assign_addresses` is caught **only** by the
  hand-written testbenches (`indep_tb.v`, `indep_apb_tb.v`, and the
  serial BFMs). The generated testbenches compute their expected
  addresses with the same code the RTL uses, so both move together and
  the bug is invisible to them.
- Both `PRDATA` gating mutants — removing the gate, and narrowing it to
  `PSEL && PENABLE` — are caught **only** by `indep_apb_tb.v`. The
  generated testbenches never look at `PRDATA` outside the access phase,
  so they cannot see either one.
- Changing the async reset to a synchronous one is only detectable by
  asserting reset *between* clock edges and checking the outputs before
  the next edge. A plain "reset works" test passes either way, so
  `indep_tb.v` does it the discriminating way.
- Removing the I2C START/STOP confirmation window is caught **only** by
  the zero-hold, skewed-SCL run in `make serial`. With ideal zero-delay
  wiring and a non-zero SDA hold, the unprotected slave passes.
- Dropping the setup-side check (SCL high in the previous sample) is
  caught **only** by the late-SDA runs. A master that changes SDA right
  after SCL falls never exposes it.
- Address saturation and the bit-counter reset on CS rise are caught
  only by dedicated cases; ordinary bursts never reach 0x7F and
  ordinary frames end on a byte boundary.

```
cd test
make test       # all configurations + independent + validation checks
make indep      # hand-written semantic checks (simple interface)
make indep-apb  # hand-written semantic checks (APB)
make serial     # SPI/I2C interface integration checks
make errors     # CSV validation checks only
make lint       # Yosys + C99 header checks (needs yosys, gcc)
make serial-sweep  # SPI/I2C pulse widths and I2C late SDA (in 'make test')
make i2c-sweep  # I2C timing characterisation (not part of 'make test')
make mutate     # mutation testing (slow, not part of 'make test')
make clean      # remove generated files
make waves-regs_8s_simple_tb   # open waveform in GTKWave
```

The Makefile expects `reg_gen.py` to be one directory level up (`../reg_gen.py`).
Note that `make clean` deliberately removes only generated files;
`indep_tb.v` is checked in.


## Status and limitations

The generator produces correct RTL for the access modes, bus interfaces
and data widths described above, verified as described under
[Test suite](#test-suite). What follows is what it deliberately does not
do, and where the verification stops.

### Not implemented

- **`PSTRB` is ignored.** Every APB write is full-width; there is no
  byte-enable support on either interface.
- **The address compare is exact and full-width.** The block cannot sit
  behind a decoder that passes upper address bits through as a chip
  select; drive it with the local offset only.
- **No hierarchy.** One flat address map per CSV: no register arrays, no
  nested address maps, no parameterised instances of the same block at
  different base addresses. This is the design point, not an oversight —
  hierarchy is where register-description tooling gets expensive, and a
  design that needs it is better served by a SystemRDL or IP-XACT flow.
- **No parameters on the generated module.** Widths and addresses are
  resolved at generation time.
- Access modes are limited to the six documented. There is no
  write-only, read-clear, sticky, or locked/shadowed field type.

### Verification boundaries

- Everything is simulated with Icarus Verilog and synthesised with
  Yosys (`make lint`, warning-free). No other simulator or synthesis
  tool has been run against the output.
- The HTML output is checked for escaping, `rowspan` and address
  content, but not rendered or diffed against a reference. Its
  appearance in a browser or after conversion is unverified by the
  suite.
- The **values in the C header and Verilog include are not tested.**
  Name collisions are rejected and the header is compiled as C99 by
  `make lint`, but nothing checks
  that the masks, positions and reset values they contain agree with the
  register block. Firmware consumes these defines, so a mismatch would
  surface late; cross-check them if you rely on them.
- There are no randomised or constrained-random tests, no formal
  properties, and no APB protocol-compliance assertions. Coverage
  outside the parameter combinations in `test/` is unmeasured.
- The serial timing tests use ideal digital pads. See the pulse-width
  requirements below when integrating either slave.

### Serial interface timing

Use the **longest** system clock period T, including oscillator tolerance.
Check high and low times independently at the slave inputs. A frequency
ratio alone cannot guarantee either pulse width.

| Interface | High time | Low time |
|---|---:|---:|
| SPI mode 0 | ≥ 3T | ≥ 3T plus MISO output delay, flight time and master setup |
| I2C | ≥ 3T | Budget ≥ 4T and check SDA timing separately |

These are RTL timing budgets. Allow additional margin for jitter, input
skew, synchronizer uncertainty and pad delays. For SPI, start with at
least 4T per phase. In both slaves, a short high pulse can launch the
previous byte's MSB on a burst read. With I2C at 400 kHz and 600 ns
minimum high time, 4 MHz gives only 2.4T. At 10 MHz the same pulse
gives 6T. Slowing the bus helps only if the short phase gets longer.

**SPI reset and framing.** Hold CS high for at least 2T after reset
release and between frames. Assert CS at least T before the first rising
edge and keep it low through the last falling edge. Provide MOSI setup
and hold around rising edges accounting for input path skew. Reset
aborts the transfer. The slave ignores clocks until it samples CS high,
then accepts the next frame. MISO output enable follows raw CS and reset.
With CS held low after reset release, the pad drives zero until deselection.

**I2C.** Allow up to 3T from SCL falling to the SDA output register
update. Include pad and bus delays when checking data and ACK valid
deadlines and receiver setup. The START/STOP confirmation window still
requires START hold greater than (HOLD_CYC + 1)T. Choose HOLD_CYC to
cover the expected SDA lead over SCL falling. For a 300 ns window at
10 MHz, set HOLD_CYC to 3 and allow more than 400 ns START hold.
`HOLD_CYC` below 1 is an elaboration error.

On the setup side, a master may change SDA as little as tSU;DAT before
SCL rises (250 / 100 / 50 ns in Standard / Fast / Fast-mode Plus), often
less than T. The slave accepts the SDA change and the SCL rise landing
in the same sample: an SDA edge only counts towards START/STOP if SCL
was already high in the previous sample. It cannot accept SDA reaching
its synchroniser *after* SCL, so tSU;DAT at the slave's pins, after SDA
rise time and board skew, must stay positive.
See `if/i2c_slave.v` for details.

### POR and the serial slaves

Both slaves pulse `rd_en` only for bytes the master actually clocks out,
but neither can make data capture and side effect a single event:

- **I2C** captures `rdata` on the same edge at which the register block
  sees `rd_en`. `<reg>_rd_pulse_o` follows one cycle later, so external
  logic acts 1–2 cycles after the capture.
- **SPI** must present the next byte's MSB on the falling edge right
  after the previous byte, before it knows whether the master will
  clock that byte out. It therefore captures `rdata` about one SCLK
  period *before* `rd_en` fires.

Anything that changes in that window is not sent but still sees the
side effect. Clear-on-read status built on the POR pulse loses events
that arrive in the window, and a FIFO popped by it discards an entry
pushed after an empty head was captured. Two rules keep POR safe with
either slave: use W1C rather than clear-on-read for event flags, and
read a pop-on-read FIFO register only after an *earlier* transaction
(a separate count or status read) has shown the FIFO non-empty — then
nothing can change the head between capture and pop.

The generated RTL is short, flat and readable by design. Reviewing the
output for a new register map is cheap and is the recommended safety
net.

## File layout

```
reg_gen.py              # the generator
README.md               # this file
test/
    Makefile            # test runner
    test_all.csv        # 8-bit CSV with all access modes
    test_16bit.csv      # 16-bit CSV
    test_32bit.csv      # 32-bit CSV
    indep.csv           # CSV for the hand-written testbenches
    indep_tb.v          # hand-written testbench, simple interface
    indep_apb_tb.v      # hand-written testbench, APB
    if_regs.csv         # CSV for the serial interface tests
    spi_if_tb.v         # SPI master BFM + integration checks
    i2c_if_tb.v         # I2C master BFM + integration checks
    run_errors.sh       # CSV validation checks
    lint.sh             # Yosys + C99 header checks ('make lint')
    serial_sweep.py     # SPI and I2C pulse-width checks
    i2c_sweep.py        # I2C timing characterisation ('make i2c-sweep')
    mutate.py           # mutation testing harness
if/
    i2c_slave.v         # I2C slave compatible with simple combinatorial registers
    spi_slave.v         # SPI slave compatible with simple combinatorial registers
```

Generated files (not checked in):

```
<module>.v              # Verilog register block
<module>.h              # C header (optional)
<module>.vh             # Verilog include (optional)
<module>_tb.v           # testbench (optional)
```
