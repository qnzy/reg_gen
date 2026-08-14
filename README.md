# reg_gen.py — Register Block Generator

Generates synthesizable Verilog-2005 register blocks from a CSV description.
One script, two bus interfaces, three data widths, with optional C headers,
Verilog includes, and self-checking testbenches.

This script is public domain / CC0.

## Quick start

```
# 8-bit simple bus, all outputs
python reg_gen.py regs.csv my_regs --testbench --c-header --vh-include

# 32-bit APB slave
python reg_gen.py regs.csv my_apb_regs --apb --data-width 32 --addr-width 12

# Simple bus with registered read output
python reg_gen.py regs.csv my_regs --sync --testbench

# Run test suite (requires iverilog)
cd test && make test
```

## Requirements

- Python 3.6+  (stdlib only, no external dependencies)
- Icarus Verilog (`iverilog`, `vvp`) for testbench simulation
- GTKWave for waveform viewing (optional)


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
| `--output FILE`      | `<module>.v`     | Verilog output file                         |
| `--c-header [FILE]`  | off / `<mod>.h`  | Generate C header with defines              |
| `--vh-include [FILE]`| off / `<mod>.vh` | Generate Verilog include with localparams   |
| `--testbench [FILE]` | off / `<mod>_tb.v` | Generate self-checking testbench          |

The `--c-header`, `--vh-include`, and `--testbench` flags accept an optional
filename argument.  If omitted, the default name is derived from the module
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

Like RW, but hardware can also write.  A per-field active-low write
enable (`we_n`) and data input (`_i`) are provided.  When `we_n` is
asserted (low), the hardware data takes priority over a simultaneous
bus write.  Each RWE field gets its own always block so `we_n` strobes
are independent.

```
Ports:   output reg  [w-1:0] <reg>_<field>_o
         input  wire [w-1:0] <reg>_<field>_i
         input  wire         <reg>_<field>_we_n
```

### W1C — Write-1-to-Clear

Interrupt-style status flags.  Hardware sets bits via a dedicated
`_set_i` input.  Software clears individual bits by writing 1 to them;
writing 0 has no effect.

If hardware sets and software clears the same bit in the same cycle,
the clear wins.  (The implementation uses an intermediate wire
`set_tmp = current | hw_set`, then applies `set_tmp & ~wdata` on a
write.  This ensures the hardware set event is captured even during a
simultaneous clear.)

```
Ports:   output reg  [w-1:0] <reg>_<field>_o
         input  wire [w-1:0] <reg>_<field>_set_i
```

### POW1 — Pulse on Write 1

Self-clearing command strobes.  The output pulses high for exactly one
clock cycle when software writes a 1 to the corresponding bit.  Always
reads back as 0.  Multiple POW1 fields may coexist in the same register.

Must be exactly 1 bit wide.  The `reset` column must be `0`.

```
Port:    output reg  <reg>_<field>_p_o
```

### POR — Pulse on Read

Whole-register side-effect on read.  The output pulses high for one
clock cycle when software reads the register.  Does not affect read
data — it is an overlay that coexists with the register's data fields
(RO, RW, RWE, W1C).

The `field_name`, `lsb`, `msb`, and `reset` columns must all be empty
for POR rows — POR is a register-level attribute, not a field.  The
port name is always `<reg>_rd_pulse_o`.  Maximum one POR per register.

```
Port:    output reg  <reg>_rd_pulse_o
```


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
cycle.  Cannot be combined with `--apb`.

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
#define MY_REGS_CONTROL_ADDR            0x00
#define MY_REGS_CONTROL_ENABLE_MSK      0x01
#define MY_REGS_CONTROL_ENABLE_POS      0
#define MY_REGS_CONTROL_ENABLE_RST      0x0
#define MY_REGS_CONTROL_RST             0x0B   /* composite reset */
```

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

### Self-checking testbench (`--testbench`)

A Verilog-2005 testbench that exercises every register and field.
Tests performed:

- **Reset values** — reads all registers immediately after reset,
  verifies against expected composite reset values.
- **rdata_valid timing** (sync mode only) — verifies `rdata_valid`
  asserts one cycle after `rd_en` and deasserts the cycle after.
- **RW/RWE write/readback** — writes all-ones and all-zeros to each
  RW/RWE register, reads back and verifies.
- **RWE hardware write** — drives `_i` and asserts `_we_n`, verifies
  hardware data takes effect.  Then tests simultaneous bus + hardware
  write and verifies hardware wins.
- **RO passthrough** — drives RO input ports to all-ones and all-zeros,
  reads register and verifies passthrough.
- **W1C** — hardware set via `_set_i`, software clear via write-1,
  and simultaneous set+clear (verifies clear wins).
- **POW1** — writes 1 to each POW1 bit, verifies pulse is high for
  exactly one cycle, then auto-clears.  Reads back register and
  verifies POW1 bits are 0.
- **POR** — reads register, verifies pulse is high for one cycle, then
  auto-clears.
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


## Test suite

The `test/` directory contains a Makefile and CSV files that exercise
the generator across 8 configurations:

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

```
cd test
make test       # run all configurations
make clean      # remove generated files
make waves-regs_8s_simple_tb   # open waveform in GTKWave
```

The Makefile expects `reg_gen.py` to be one directory level up (`../reg_gen.py`).


## File layout

```
reg_gen.py              # the generator
README.md               # this file
test/
    Makefile            # test runner
    test_all.csv        # 8-bit CSV with all access modes
    test_16bit.csv      # 16-bit CSV
    test_32bit.csv      # 32-bit CSV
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
