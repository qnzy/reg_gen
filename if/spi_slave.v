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
// Timing:
//   sys_clk >= 4 * sclk.  SPI inputs synchronised with 2-FF chains.
//
// Register interface (reg_gen simple combinatorial):
//   addr  [6:0]  — combinatorial from addr_reg; stable when wr_en pulses
//   wr_en        — one sys_clk pulse per written byte
//   rd_en        — one sys_clk pulse per byte read (on header decode
//                   and on each do_inc cycle for subsequent bytes)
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
        csn_sync  <= 2'b11;
    end else begin
        sclk_sync <= {sclk_sync[0], sclk};
        mosi_sync <= {mosi_sync[0], mosi};
        csn_sync  <= {csn_sync[0],  cs_n};
    end
end

wire sclk_s = sclk_sync[1];
wire mosi_s = mosi_sync[1];
wire csn_s  = csn_sync[1];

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

reg [7:0] shift_out;  // MISO shift register (read path)

assign addr    = addr_reg;
assign miso_oe = ~csn_s;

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
        wr_en     <= 1'b0;
        rd_en     <= 1'b0;
        wdata     <= 0;
        miso      <= 1'b0;
    end else begin
        wr_en  <= 1'b0;
        rd_en  <= 1'b0;
        do_inc <= 1'b0;

        // ---- Deferred address increment ----
        if (do_inc) begin
            if (addr_reg != ADDR_MAX)
                addr_reg <= addr_reg + 1'b1;
            // Pulse rd_en so reg_gen sees a per-byte strobe at the
            // new (post-increment) address.
            if (!rw_reg && hdr_done) rd_en <= 1'b1;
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
        if (!csn_s && sclk_rise) begin
            shift_in <= {shift_in[6:0], mosi_s};

            if (bit_cnt == 3'd7) begin
                bit_cnt <= 0;

                if (!hdr_done) begin
                    // Header byte complete: latch RW + ADDR
                    rw_reg   <= shift_in[6];
                    addr_reg <= {shift_in[5:0], mosi_s};
                    hdr_done <= 1'b1;
                    // rd_en: one-cycle pulse; rd_phase tracks the read frame
                    rd_en    <= ~shift_in[6];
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
        // rd_en pulses exactly when addr_reg is valid (header decode for
        // byte 0; deferred-increment cycle for subsequent bytes), so
        // shift_out is loaded with stable rdata and held for the full
        // byte transmission.
        if (rd_en) begin
            shift_out <= rdata;
        end

        // ---- Falling SCLK: drive MISO ----
        if (!csn_s && sclk_fall) begin
            if (!hdr_done || rw_reg) begin
                miso <= 1'b0;
            end else begin
                miso <= shift_out[7 - bit_cnt];
            end
        end
    end
end

endmodule
