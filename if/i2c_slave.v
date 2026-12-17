`timescale 1ns/1ps
// =============================================================================
// i2c_slave.v  —  I2C slave, maps to reg_gen simple-combinatorial interface.
//
// Supports:
//   - 7-bit device address (input port, allows pin-strapping at top level)
//   - Write:  S | DEV+W | A | REG | A | DATA... | P
//   - Read:   S | DEV+W | A | REG | A | Sr | DEV+R | A | DATA... | N | P
//   - Auto-increment address across consecutive data bytes (saturates at 0x7F)
//   - No clock stretching
//
// SDA open-drain model:
//   sda_oe=1 → pad pulls SDA low   (transmitting 0 / ACK)
//   sda_oe=0 → pad released        (transmitting 1 / NACK / idle)
//   sda_out is wired to 0; OE alone controls the line.
//
// Timing (T = longest sys_clk period, measured at slave inputs):
//   SCL high >= 3T. After a detected master ACK at N, advance the
//   address at N+1 and latch data at N+2. A detected falling edge
//   before N+3 can send the previous byte's MSB.
//   Budget SCL low >= 4T and check SDA valid time separately. Allow
//   up to 3T from SCL falling to the output register update, plus
//   pad delay, bus rise/fall time, skew and receiver setup.
//   Allow margin for jitter and sampling uncertainty on both phases.
//   Frequency ratio alone cannot guarantee either pulse width.
//   START hold and SDA skew requirements below apply independently.
//
//   Data setup: a master may change SDA as little as tSU;DAT before SCL
//   rises (UM10204: 250 ns Standard-mode, 100 ns Fast-mode, 50 ns
//   Fast-mode Plus), which is often less than T.  The slave tolerates the
//   SDA change and the SCL rise landing in the same sys_clk sample (see
//   "START/STOP detection").  It does NOT tolerate SDA reaching the slave
//   after SCL: the bit is then sampled wrong and the late edge can read
//   as START/STOP.  So tSU;DAT at the slave's pins, after SDA rise time
//   and board skew, must stay positive.
//
// START/STOP detection (parameter HOLD_CYC, T = sys_clk period):
//   An SDA edge only counts as a START/STOP candidate if SCL read high
//   both in that sample and in the one before.  An SDA edge seen in the
//   same sample as the SCL rise is a data change that raced the rising
//   edge (setup side) and is ignored.  This costs nothing for a compliant
//   master: tSU;STA and tSU;STO are >= 260 ns even in Fast-mode Plus.
//
//   A candidate only counts as START/STOP once SCL has stayed high for
//   HOLD_CYC further cycles; if SCL falls first, the edge was a data
//   change racing the SCL fall and is ignored.  This is the
//   receiver-side hold that UM10204 requires, since a transmitter may
//   change SDA with zero hold after SCL falls.
//
//     - Tolerates SDA changing up to HOLD_CYC * T before the slave sees
//       SCL fall (pin-to-pin skew, slow SCL fall edge).  UM10204 asks
//       receivers to bridge 300 ns, i.e. HOLD_CYC >= ceil(300 ns / T).
//     - Requires the master's tHD;STA (START to first SCL fall) to exceed
//       (HOLD_CYC + 1) * T.  UM10204 minimum: 4.0 us Standard-mode,
//       0.6 us Fast-mode.
//     - Delays START/STOP recognition by HOLD_CYC cycles; nothing else.
//
//   Example, Fast-mode with the full 300 ns: T = 100 ns (10 MHz) gives
//   HOLD_CYC = 3 and needs tHD;STA > 400 ns -- fine.
//
//   The default (1) needs tHD;STA > 2 T.  At >= 10x that
//   holds for any spec-compliant master (Fast-mode: 2 x 250 ns < 0.6 us).
//   At exactly 8x Fast-mode (T = 312 ns) it does not hold against a
//   master running tHD;STA at its 0.6 us minimum, and the minimum SCL high
//   time also falls short of 3T. Run sys_clk faster.
//   Limits verified over all sys_clk phases by 'make i2c-sweep'; the
//   setup-side case by the late-SDA run in 'make serial'.
//
// Register interface (reg_gen simple combinatorial):
//   addr  [6:0]  — combinatorial, valid when wr_en or rd_en asserted
//   wr_en        — one sys_clk pulse per written byte
//   rd_en        — one sys_clk pulse per byte read: after the ACK of the
//                   device address for the first byte, and one cycle
//                   after the address increment (do_inc) that follows
//                   each master ACK for subsequent bytes.  read_latch
//                   captures rdata on the same edge at which the
//                   register block sees rd_en, so the byte sent and the
//                   POR pulse refer to the same register state.  External
//                   logic driven by <reg>_rd_pulse_o still acts 1-2
//                   cycles later; see README "POR and the serial slaves".
//   wdata [7:0]
//   rdata [7:0]  — combinatorial from register block
// =============================================================================

module i2c_slave #(
    // START/STOP confirmation window, in sys_clk cycles (>= 1).  See the
    // "START/STOP detection" note in the header for how to choose it.
    parameter HOLD_CYC = 1
) (
    input  wire        sys_clk,
    input  wire        rst_n,

    // I2C (open-drain padring: connect sda_out→pad_I, sda_oe→pad_OE)
    input  wire        scl,
    input  wire        sda_in,
    output wire        sda_out,   // always 0
    output reg         sda_oe,    // active-high OE

    // Device address — tie upper bits, strap lower bits to IO pins
    input  wire [6:0]  i2c_addr,

    // Register interface (simple combinatorial)
    output wire [6:0]  addr,
    output reg         wr_en,
    output reg         rd_en,
    output reg  [7:0]  wdata,
    input  wire [7:0]  rdata
);

localparam ADDR_MAX = 7'h7F;

// ---------------------------------------------------------------------------
// 2-FF synchronisers
// ---------------------------------------------------------------------------
reg [1:0] scl_sync, sda_sync;

always @(posedge sys_clk or negedge rst_n) begin
    if (!rst_n) begin
        scl_sync <= 2'b11;
        sda_sync <= 2'b11;
    end else begin
        scl_sync <= {scl_sync[0], scl};
        sda_sync <= {sda_sync[0], sda_in};
    end
end

wire scl_s = scl_sync[1];
wire sda_s = sda_sync[1];

reg scl_prev, sda_prev;
always @(posedge sys_clk or negedge rst_n) begin
    if (!rst_n) begin
        scl_prev <= 1'b1;
        sda_prev <= 1'b1;
    end else begin
        scl_prev <= scl_s;
        sda_prev <= sda_s;
    end
end

wire scl_rise =  scl_s & ~scl_prev;
wire scl_fall = ~scl_s &  scl_prev;

// ---------------------------------------------------------------------------
// START/STOP detection with a confirmation window
//
// START: SDA falls while SCL high  (includes repeated START)
// STOP:  SDA rises while SCL high
//
// Setup side: SCL must already have read high in the previous sample.
// Otherwise an SDA data change made shortly before SCL rises (tSU;DAT can
// be shorter than one sys_clk period) and sampled together with the SCL
// rise would be taken for START/STOP -- and the confirmation window below
// would then confirm it, because SCL stays high for the whole high phase.
//
// Hold side: an SDA edge seen while SCL reads high is only a *candidate*.  The
// transmitter may change SDA with zero hold after SCL falls (UM10204
// tHD;DAT min = 0), and the receiver must bridge the SCL fall itself.
// If SCL is seen to fall within HOLD_CYC cycles of the SDA edge, the edge
// was an ordinary data change racing the SCL fall and is discarded;
// only if SCL stays high for HOLD_CYC further cycles is the condition
// confirmed.  Data sampling on scl_rise is unaffected.
//
// A plain extra delay on SDA would not work: the setup side allows SDA
// to change as little as tSU;DAT (100 ns in Fast-mode) before SCL rises,
// so a delayed SDA would show that change after SCL went high and turn
// ordinary data bits into false START/STOP conditions.
// ---------------------------------------------------------------------------
localparam CW = (HOLD_CYC < 2) ? 1 : $clog2(HOLD_CYC);

// Elaboration-time range check (Verilog-2005 has no $error): an illegal
// HOLD_CYC instantiates a module that does not exist, which every
// simulator and synthesis tool reports as an error naming it.
generate
    if (HOLD_CYC < 1) begin : g_bad_hold_cyc
        i2c_slave_HOLD_CYC_must_be_at_least_1 u_param_error ();
    end
endgenerate

wire scl_held   = scl_s & scl_prev;   // SCL high in this and the last sample
wire cand_start = ~sda_s &  sda_prev & scl_held;
wire cand_stop  =  sda_s & ~sda_prev & scl_held;

reg          cond_pend;   // candidate waiting for confirmation
reg          cond_start;  // 1 = START candidate, 0 = STOP candidate
reg [CW-1:0] cond_cnt;    // cycles still to go, minus one

always @(posedge sys_clk or negedge rst_n) begin
    if (!rst_n) begin
        cond_pend  <= 1'b0;
        cond_start <= 1'b0;
        cond_cnt   <= {CW{1'b0}};
    end else if (cand_start | cand_stop) begin
        cond_pend  <= 1'b1;
        cond_start <= cand_start;
        cond_cnt   <= HOLD_CYC - 1;
    end else if (cond_pend) begin
        if (!scl_s || cond_cnt == {CW{1'b0}})
            cond_pend <= 1'b0;      // discarded, or confirmed this cycle
        else
            cond_cnt  <= cond_cnt - 1'b1;
    end
end

wire cond_ok    = cond_pend & scl_s & (cond_cnt == {CW{1'b0}});
wire i2c_start  = cond_ok &  cond_start;
wire i2c_stop   = cond_ok & ~cond_start;

// ---------------------------------------------------------------------------
// State encoding
// ---------------------------------------------------------------------------
localparam [3:0]
    ST_IDLE       = 4'd0,
    ST_ADDR_DEV   = 4'd1,  // receiving 7-bit dev addr + RW
    ST_ADDR_ACK   = 4'd2,  // driving ACK after matched dev addr
    ST_REG_ADDR   = 4'd3,  // receiving register address byte
    ST_REG_ACK    = 4'd4,  // driving ACK after reg addr byte
    ST_WRITE_DATA = 4'd5,  // receiving write data bytes
    ST_WRITE_ACK  = 4'd6,  // driving ACK after write data byte
    ST_READ_DATA  = 4'd7,  // shifting out read data byte
    ST_READ_ACK   = 4'd8;  // sampling master ACK/NACK

// ---------------------------------------------------------------------------
// Datapath registers
// ---------------------------------------------------------------------------
reg [3:0] state;
reg [2:0] bit_cnt;    // bit position within current byte, counts 7..0
reg [7:0] shift_reg;  // receive shift register
reg [6:0] reg_addr;   // register pointer, auto-increments
reg       rw_bit;     // RW bit captured from address frame
reg       do_inc;     // deferred address increment flag
reg       ack_next;   // set after bit 0 driven; next fall = ACK slot
reg       rd_phase;   // internal: high while in read data phase
reg [7:0] read_latch; // holds rdata stable while shifting out

// Continuous assignments must follow the declarations they reference.
// Placing them above would rely on implicit-net tolerance, which older
// Icarus accepts but newer versions reject with "Unable to bind
// wire/reg/memory ... Check for declaration after use."
assign sda_out = 1'b0;
assign addr    = reg_addr;

// ---------------------------------------------------------------------------
// Read latch: captures rdata once per byte on rd_en pulse.
// rd_en fires when addr is valid (ST_ADDR_ACK for the first byte,
// deferred-increment cycle for subsequent bytes).  Latching only on
// rd_en prevents mid-byte tearing if an RO input changes between
// scl_fall edges within the same byte.
// ---------------------------------------------------------------------------
always @(posedge sys_clk or negedge rst_n) begin
    if (!rst_n)    read_latch <= 8'h00;
    else if (rd_en) read_latch <= rdata;
end

// ---------------------------------------------------------------------------
// Main state machine
// ---------------------------------------------------------------------------
always @(posedge sys_clk or negedge rst_n) begin
    if (!rst_n) begin
        state     <= ST_IDLE;
        bit_cnt   <= 3'd7;
        shift_reg <= 8'h00;
        reg_addr  <= 7'h00;
        rw_bit    <= 1'b0;
        do_inc    <= 1'b0;
        ack_next  <= 1'b0;
        rd_phase  <= 1'b0;
        sda_oe    <= 1'b0;
        wr_en     <= 1'b0;
        rd_en     <= 1'b0;
        wdata     <= 8'h00;
    end else begin
        wr_en  <= 1'b0;
        rd_en  <= 1'b0;
        do_inc <= 1'b0;

        // ---- Deferred address increment --------------------------------
        if (do_inc) begin
            if (reg_addr != ADDR_MAX)
                reg_addr <= reg_addr + 1'b1;
            // Pulse rd_en on the cycle addr updates so reg_gen sees a
            // per-byte strobe at the new (post-increment) address.
            if (rd_phase) rd_en <= 1'b1;
        end

        // ---- Bus conditions (priority over clocked state) --------------
        if (i2c_start) begin
            // START or repeated START: (re)start address phase
            state    <= ST_ADDR_DEV;
            bit_cnt  <= 3'd7;
            sda_oe   <= 1'b0;
            rd_phase <= 1'b0;
            ack_next <= 1'b0;
        end else if (i2c_stop) begin
            state    <= ST_IDLE;
            sda_oe   <= 1'b0;
            rd_phase <= 1'b0;
            ack_next <= 1'b0;
        end else begin

            case (state)

                // ----------------------------------------------------------
                ST_IDLE: begin
                    sda_oe <= 1'b0;
                end

                // ----------------------------------------------------------
                // Receive 7-bit device address + RW
                // Sample on SCL rising edge, MSB first.
                // ----------------------------------------------------------
                ST_ADDR_DEV: begin
                    if (scl_rise) begin
                        shift_reg <= {shift_reg[6:0], sda_s};
                        if (bit_cnt == 3'd0) begin
                            // Byte complete: shift_reg[6:0] = addr bits,
                            // sda_s = RW bit
                            rw_bit  <= sda_s;
                            bit_cnt <= 3'd7;
                            if (shift_reg[6:0] == i2c_addr)
                                state <= ST_ADDR_ACK;
                            else
                                state <= ST_IDLE;  // not our address, ignore
                        end else begin
                            bit_cnt <= bit_cnt - 1'b1;
                        end
                    end
                end

                // ----------------------------------------------------------
                // Drive ACK for device address byte.
                // Pull SDA low on first SCL fall (9th clock low).
                // On SCL rise: master samples ACK, we branch on RW.
                // Release SDA on the SCL fall that opens the next byte.
                // ----------------------------------------------------------
                ST_ADDR_ACK: begin
                    if (scl_fall)
                        sda_oe <= 1'b1;   // pull SDA low = ACK
                    if (scl_rise) begin
                        if (rw_bit) begin
                            // Read path: pulse rd_en for first byte;
                            // rd_phase tracks the read frame internally.
                            rd_en    <= 1'b1;
                            rd_phase <= 1'b1;
                            state    <= ST_READ_DATA;
                            // bit_cnt already 7 from ADDR_DEV exit
                        end else begin
                            state <= ST_REG_ADDR;
                        end
                    end
                end

                // ----------------------------------------------------------
                // Receive register address byte
                // ----------------------------------------------------------
                ST_REG_ADDR: begin
                    if (scl_fall)
                        sda_oe <= 1'b0;   // release for data bits
                    if (scl_rise) begin
                        shift_reg <= {shift_reg[6:0], sda_s};
                        if (bit_cnt == 3'd0) begin
                            reg_addr <= {shift_reg[5:0], sda_s};
                            bit_cnt  <= 3'd7;
                            state    <= ST_REG_ACK;
                        end else begin
                            bit_cnt <= bit_cnt - 1'b1;
                        end
                    end
                end

                // ----------------------------------------------------------
                // ACK the register address byte
                // ----------------------------------------------------------
                ST_REG_ACK: begin
                    if (scl_fall)
                        sda_oe <= 1'b1;   // pull SDA low = ACK
                    if (scl_rise) begin
                        state   <= ST_WRITE_DATA;
                        bit_cnt <= 3'd7;
                    end
                end

                // ----------------------------------------------------------
                // Receive write data bytes
                // ----------------------------------------------------------
                ST_WRITE_DATA: begin
                    if (scl_fall)
                        sda_oe <= 1'b0;   // release during data reception
                    if (scl_rise) begin
                        shift_reg <= {shift_reg[6:0], sda_s};
                        if (bit_cnt == 3'd0) begin
                            wdata   <= {shift_reg[6:0], sda_s};
                            wr_en   <= 1'b1;
                            do_inc  <= 1'b1;
                            bit_cnt <= 3'd7;
                            state   <= ST_WRITE_ACK;
                        end else begin
                            bit_cnt <= bit_cnt - 1'b1;
                        end
                    end
                end

                // ----------------------------------------------------------
                // ACK the write data byte
                // ----------------------------------------------------------
                ST_WRITE_ACK: begin
                    if (scl_fall)
                        sda_oe <= 1'b1;   // pull SDA low = ACK
                    if (scl_rise) begin
                        state   <= ST_WRITE_DATA;
                        bit_cnt <= 3'd7;
                    end
                end

                // ----------------------------------------------------------
                // Shift out read data byte, MSB first.
                // Drive SDA on each SCL falling edge; bit_cnt points to
                // the bit currently being driven.
                // On SCL rising edge: after the last bit (bit_cnt==0)
                // release SDA and move to ACK sampling.
                // ----------------------------------------------------------
                ST_READ_DATA: begin
                    if (scl_fall) begin
                        if (ack_next) begin
                            // This fall is the ACK slot (9th fall after 8 data bits)
                            sda_oe   <= 1'b0;
                            state    <= ST_READ_ACK;
                            ack_next <= 1'b0;
                        end else begin
                            // Drive the current bit
                            sda_oe <= ~read_latch[bit_cnt];
                            if (bit_cnt == 3'd0) begin
                                // Just drove the last bit; next fall = ACK slot
                                ack_next <= 1'b1;
                                bit_cnt  <= 3'd7;   // pre-load for next byte
                            end else begin
                                bit_cnt <= bit_cnt - 1'b1;
                            end
                        end
                    end
                    // scl_rise: master samples driven bit; no slave action.
                end

                // ----------------------------------------------------------
                // Sample master ACK (SDA=0) or NACK (SDA=1)
                // ----------------------------------------------------------
                ST_READ_ACK: begin
                    if (scl_fall)
                        sda_oe <= 1'b0;   // keep released
                    if (scl_rise) begin
                        if (!sda_s) begin
                            // ACK: master wants another byte.
                            // do_inc fires this cycle; addr increments next.
                            // rd_en is pulsed in the deferred-increment block
                            // so reg_gen sees the strobe when addr is valid.
                            do_inc  <= 1'b1;
                            state   <= ST_READ_DATA;
                            bit_cnt <= 3'd7;
                            // read_latch refreshes next cycle via rd_phase
                        end else begin
                            // NACK: master done; wait for STOP or repeated START
                            rd_phase <= 1'b0;
                            state    <= ST_IDLE;
                        end
                    end
                end

                default: state <= ST_IDLE;

            endcase
        end
    end
end

endmodule
