`timescale 1ns/1ps
// =============================================================================
// spi_slave.v  —  SPI Mode-0 slave, bulk transfer, auto-increment address.
//
// Protocol (MSB first, CS_N gated):
//
//   Write:
//     MOSI: [1|ADDR[6:0]] [DATA0] [DATA1] ...
//     MISO: [0x00        ] [0x00 ] [0x00 ] ...
//
//   Read:
//     MOSI: [0|ADDR[6:0]] [dummy ] [dummy ] ...
//     MISO: [0x00        ] [RDATA0] [RDATA1] ...
//
//   - Byte 0 is always the header: RW (bit 7) + ADDR[6:0].
//   - On writes: each subsequent MOSI byte written to addr, addr+1, ...
//     wr_en pulses one sys_clk per completed data byte.
//   - On reads:  MISO byte N (N>=1) carries rdata at addr+N-1.
//     MISO is 0x00 during the header byte.
//   - Address saturates at 7'h7F (no wrap).
//
// Frame format is fixed: 1 RW bit + 7 address bits + 8 data bits per byte.
// These are protocol constants; parameterising them would break the framing.
//
// Timing (T = longest sys_clk period, mode 0):
//   SCLK high >= 3T for burst prefetch. After the detected last rising
//   edge, increment at N+1, load at N+2 and launch at N+3 or later.
//   SCLK low >= 3T plus MISO clock-to-pad, board delay and master setup.
//   Allow for input skew, jitter and sampling uncertainty on both phases.
//   Start with >= 4T per phase and check actual pad timing.
//   Keep CS high for >= 2T after reset release and between frames.
//   Assert CS >= T before the first rising edge and hold through the
//   final falling edge. Keep MOSI stable around rising edges, allowing
//   for relative input delays. See README for integration assumptions.
//   Reset aborts a frame. No sampling resumes until CS is seen high.
//   Raw pad OE still follows CS and rst_n, with MISO data zero while
//   waiting for deselection.
//
// Register interface (reg_gen simple combinatorial):
//   addr  [6:0]  — combinatorial from addr_reg; stable when wr_en pulses
//   wr_en        — one sys_clk pulse per written byte
//   rd_en        — one sys_clk pulse per data byte actually transmitted,
//                   asserted on that byte's first sclk rising edge.
//                   Read data is prefetched separately (see below), so
//                   rd_en is NOT pulsed for the speculative fetch at
//                   addr+N after the final byte of a burst.  This keeps
//                   read side effects (reg_gen POR) confined to the
//                   addresses the master actually read.
//                   The price is that rdata is captured about one SCLK
//                   period BEFORE rd_en fires.  A value that changes in
//                   that window is not sent, but the side effect still
//                   happens: clear-on-read logic driven by the POR pulse
//                   drops events that arrive in the window, and a FIFO
//                   popped by it discards an entry pushed after an empty
//                   head was captured.  See README "POR and the serial
//                   slaves".
//   wdata [7:0]
//   rdata [7:0]  — combinatorial output from register block
// =============================================================================

module spi_slave (
    input  wire        sys_clk,
    input  wire        rst_n,

    input  wire        sclk,
    input  wire        mosi,
    input  wire        cs_n,
    output reg         miso,
    output wire        miso_oe,   // active-high; connect to pad OE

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
reg [1:0] sclk_sync, mosi_sync, csn_sync;

always @(posedge sys_clk or negedge rst_n) begin
    if (!rst_n) begin
        sclk_sync <= 2'b00;
        mosi_sync <= 2'b00;
        csn_sync  <= 2'b00;  // reset must not fabricate a deselection
    end else begin
        sclk_sync <= {sclk_sync[0], sclk};
        mosi_sync <= {mosi_sync[0], mosi};
        csn_sync  <= {csn_sync[0],  cs_n};
    end
end

wire sclk_s = sclk_sync[1];
wire mosi_s = mosi_sync[1];
wire csn_s  = csn_sync[1];

// Require a real, synchronised idle sample before accepting a frame.
// In particular, ignore SCLK and MOSI if reset ends with CS still low.
reg armed;
always @(posedge sys_clk or negedge rst_n) begin
    if (!rst_n)     armed <= 1'b0;
    else if (csn_s) armed <= 1'b1;
end

reg sclk_prev, csn_prev;
always @(posedge sys_clk or negedge rst_n) begin
    if (!rst_n) begin
        sclk_prev <= 1'b0;
        csn_prev  <= 1'b1;
    end else begin
        sclk_prev <= sclk_s;
        csn_prev  <= csn_s;
    end
end

wire sclk_rise = ( sclk_s & ~sclk_prev);
wire sclk_fall = (~sclk_s &  sclk_prev);
wire csn_rise  = ( csn_s  & ~csn_prev);

// ---------------------------------------------------------------------------
// Internal state
// ---------------------------------------------------------------------------
reg [2:0] bit_cnt;    // 0..7, counts bits within current byte
reg [7:0] shift_in;

reg       hdr_done;
reg       rw_reg;
reg [6:0] addr_reg;

// Deferred increment: pulse to advance addr_reg one cycle after byte-done,
// ensuring addr_reg is stable on the same cycle as wr_en.
reg       do_inc;
reg       rd_phase;  // internal: high while in read data phase
reg       prefetch;  // load shift_out from rdata (no external strobe)

reg [7:0] shift_out;  // MISO shift register (read path)

assign addr    = addr_reg;

// Output enable is driven from the raw cs_n pin, not the synchronised
// copy, so the pad releases as soon as the master deselects us.  Using
// csn_s would hold the driver on for 2-3 sys_clk after cs_n rises and
// contend with the next slave on a shared MISO net.  There is no
// metastability concern: this feeds a pad enable, not a flip-flop, and
// the data path remains fully synchronised.  The rst_n term keeps the
// pad released while the chip is in reset even if cs_n is held low.
//
// NOTE: this is a combinational input-to-output path and needs an STA
// constraint (e.g. set_max_delay from cs_n to the pad OE).
assign miso_oe = ~cs_n & rst_n;

// ---------------------------------------------------------------------------
// Main logic
// ---------------------------------------------------------------------------
always @(posedge sys_clk or negedge rst_n) begin
    if (!rst_n) begin
        bit_cnt   <= 0;
        shift_in  <= 0;
        shift_out <= 0;
        hdr_done  <= 1'b0;
        rw_reg    <= 1'b0;
        addr_reg  <= 0;
        do_inc    <= 1'b0;
        rd_phase  <= 1'b0;
        prefetch  <= 1'b0;
        wr_en     <= 1'b0;
        rd_en     <= 1'b0;
        wdata     <= 0;
        miso      <= 1'b0;
    end else begin
        wr_en    <= 1'b0;
        rd_en    <= 1'b0;
        do_inc   <= 1'b0;
        prefetch <= 1'b0;

        // ---- Deferred address increment ----
        if (do_inc) begin
            if (addr_reg != ADDR_MAX)
                addr_reg <= addr_reg + 1'b1;
            // Prefetch rdata at the new address.  MISO must present the
            // MSB of the next byte on the falling edge immediately after
            // this one, so the fetch cannot wait until we know whether
            // the master will actually clock that byte out.  It carries
            // no external strobe, so a speculative fetch past the end of
            // a burst has no side effects on the register block.
            if (rd_phase) prefetch <= 1'b1;
        end

        // ---- CS_N deasserted: reset ----
        if (csn_rise) begin
            hdr_done <= 1'b0;
            rd_phase <= 1'b0;
            bit_cnt  <= 0;
            do_inc   <= 1'b0;   // cancel any pending increment
            miso     <= 1'b0;
        end

        // ---- Rising SCLK: sample MOSI ----
        if (armed && !csn_s && sclk_rise) begin
            shift_in <= {shift_in[6:0], mosi_s};

            // First bit of a data byte in a read frame: this byte is
            // definitely being transmitted, so strobe the register block
            // now.  Doing it here rather than on the prefetch cycle is
            // what keeps the trailing fetch side-effect free.
            if (hdr_done && !rw_reg && bit_cnt == 3'd0)
                rd_en <= 1'b1;

            if (bit_cnt == 3'd7) begin
                bit_cnt <= 0;

                if (!hdr_done) begin
                    // Header byte complete: latch RW + ADDR
                    rw_reg   <= shift_in[6];
                    addr_reg <= {shift_in[5:0], mosi_s};
                    hdr_done <= 1'b1;
                    // Prefetch the first read byte; rd_phase tracks the frame.
                    prefetch <= ~shift_in[6];
                    rd_phase <= ~shift_in[6];

                end else begin
                    // Data byte complete
                    if (rw_reg) begin
                        wdata <= {shift_in[6:0], mosi_s};
                        wr_en <= 1'b1;
                    end
                    do_inc <= 1'b1;
                end

            end else begin
                bit_cnt <= bit_cnt + 1'b1;
            end
        end

        // ---- Latch read data once per byte ----
        // prefetch pulses exactly when addr_reg is valid (header decode
        // for byte 0; deferred-increment cycle for subsequent bytes), so
        // shift_out is loaded with stable rdata and held for the full
        // byte transmission.
        if (prefetch) begin
            shift_out <= rdata;
        end

        // ---- Falling SCLK: drive MISO ----
        if (armed && !csn_s && sclk_fall) begin
            if (!hdr_done || rw_reg) begin
                miso <= 1'b0;
            end else begin
                miso <= shift_out[7 - bit_cnt];
            end
        end
    end
end

endmodule
