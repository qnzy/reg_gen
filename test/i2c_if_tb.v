// Integration test: i2c_slave.v driving a generated reg_gen block.
// Hand-written master BFM with a wired-AND open-drain bus model.
`timescale 1ns/1ps

module i2c_if_tb;

    parameter  SYS_HALF = 5;      // 100 MHz sys_clk
    parameter  Q        = 50;     // quarter SCL period
    parameter  PHASE    = 0;      // scl-vs-sys_clk phase offset (ns)
    parameter  SCL_HIGH = 2*Q;
    parameter  SCL_LOW  = 2*Q;
    // Master SDA hold after SCL falls (ns).  UM10204 allows 0 for the
    // transmitter; the receiver must bridge the SCL fall itself.
    parameter  HOLD     = SCL_LOW/2;
    // START hold: SDA fall to SCL fall (ns)
    parameter  THD_STA  = 2*Q;
    // Extra delay on SCL as seen by the slave only (ns): models a slower
    // SCL fall at the slave's input threshold, the case where a zero-hold
    // SDA change reaches the slave while it still sees SCL high.
    parameter  SKEW     = 0;
    // Master SDA setup before SCL rises when transmitting (ns).  0 keeps
    // the default timing (SDA changes HOLD after SCL falls).  A value
    // below the sys_clk period makes the data change and the SCL rise
    // land in the same synchronised sample for some phases -- legal per
    // UM10204 (tSU;DAT down to 50 ns) and must not read as START/STOP.
    parameter  SETUP    = 0;
    // Slave START/STOP confirmation window (sys_clk cycles)
    parameter  HOLD_CYC = 3;
    localparam DEV      = 7'h20;

    reg sys_clk = 0, rst_n = 0;
    always #SYS_HALF sys_clk = ~sys_clk;

    // Open-drain bus: anyone may pull low, pull-up gives the idle high.
    reg  scl_m   = 1'b1;
    reg  sda_m_oe = 1'b0;         // master pulls SDA low when 1
    wire sda_s_oe;                // slave  pulls SDA low when 1
    wire sda = (sda_m_oe | sda_s_oe) ? 1'b0 : 1'b1;
    wire scl_slv;
    assign #(SKEW) scl_slv = scl_m;

    wire [6:0] addr;
    wire       wr_en, rd_en;
    wire [7:0] wdata, rdata;

    i2c_slave #(.HOLD_CYC(HOLD_CYC)) dut (
        .sys_clk(sys_clk), .rst_n(rst_n),
        .scl(scl_slv), .sda_in(sda), .sda_out(), .sda_oe(sda_s_oe),
        .i2c_addr(DEV),
        .addr(addr), .wr_en(wr_en), .rd_en(rd_en),
        .wdata(wdata), .rdata(rdata)
    );

    wire [7:0] r0, r1, r2, r3;
    wire       evt_pulse;
    reg  [7:0] evt_val;

    regs_if regs (
        .clk(sys_clk), .rst_n(rst_n),
        .addr(addr), .wr_en(wr_en), .rd_en(rd_en),
        .wdata(wdata), .rdata(rdata),
        .r0_v_o(r0), .r1_v_o(r1), .r2_v_o(r2), .r3_v_o(r3),
        .evt_val_i(evt_val), .evt_rd_pulse_o(evt_pulse)
    );

    integer errors = 0;
    integer evt_cnt = 0;
    always @(posedge sys_clk) if (evt_pulse) evt_cnt = evt_cnt + 1;

    task chk;
        input [31:0] got, exp;
        input [8*64-1:0] msg;
        begin
            if (got !== exp) begin
                $display("FAIL: %0s: got 0x%0h, exp 0x%0h", msg, got, exp);
                errors = errors + 1;
            end else
                $display("  ok: %0s", msg);
        end
    endtask

    // From idle (SCL high) or after a byte (SCL low): release SDA while
    // SCL is low, raise SCL, then SDA falls while SCL is high.
    task i2c_start;
        begin
            sda_m_oe = 1'b0;               #Q;
            scl_m    = 1'b1;               #(2*Q);
            sda_m_oe = 1'b1;               #(THD_STA); // SDA falls, SCL high
            scl_m    = 1'b0;               #(2*Q);
        end
    endtask

    task i2c_stop;
        begin
            scl_m = 1'b0;    #(HOLD);
            sda_m_oe = 1'b1; #(SCL_LOW - HOLD);
            scl_m = 1'b1;                  #(2*Q);
            sda_m_oe = 1'b0;               #(4*Q);   // SDA rises, SCL high
        end
    endtask

    // Master transmits one byte, returns the slave's ACK bit (0 = ACK)
    task i2c_wr_byte;
        input  [7:0] d;
        output       ack;
        integer i;
        begin
            for (i = 7; i >= 0; i = i - 1) begin
                if (SETUP > 0) begin
                    // late data change: SETUP ns before SCL rises
                    scl_m = 1'b0;      #(SCL_LOW - SETUP);
                    sda_m_oe = ~d[i];  #(SETUP);
                end else begin
                    scl_m = 1'b0;      #(HOLD);
                    sda_m_oe = ~d[i];  #(SCL_LOW - HOLD);   // drive bit while SCL low
                end
                scl_m = 1'b1;      #(SCL_HIGH);
            end
            // ACK slot: master releases, slave drives
            scl_m = 1'b0;     #(HOLD);
            sda_m_oe = 1'b0;  #(SCL_LOW - HOLD);
            scl_m = 1'b1;                  #(SCL_HIGH/2);
            ack = sda;
            #(SCL_HIGH - SCL_HIGH/2);
            scl_m = 1'b0;                  #Q;
        end
    endtask

    // Master receives one byte, then drives ACK (send_ack=1) or NACK
    task i2c_rd_byte;
        output [7:0] d;
        input        send_ack;
        integer i;
        begin
            sda_m_oe = 1'b0;
            for (i = 7; i >= 0; i = i - 1) begin
                scl_m = 1'b0;  #(SCL_LOW);
                scl_m = 1'b1;  #(SCL_HIGH/2);
                d[i]  = sda;              // sample while SCL high
                #(SCL_HIGH - SCL_HIGH/2);
            end
            scl_m = 1'b0;  #(HOLD);
            sda_m_oe = send_ack;  #(SCL_LOW - HOLD);     // ACK = pull low
            scl_m = 1'b1;  #(SCL_HIGH);
            scl_m = 1'b0;  #(HOLD);
            sda_m_oe = 1'b0;  #(SCL_LOW - HOLD);
        end
    endtask

    reg ack;
    reg [7:0] d;

    initial begin
        evt_val = 8'h5C;
        #100 rst_n = 1'b1;
        #200;
        #PHASE;
        #0.25;  // avoid stimulus racing sys_clk on whole-ns phase steps

        // ---------------- write burst --------------------------------
        $display("--- I2C write burst ---");
        i2c_start;
        i2c_wr_byte({DEV, 1'b0}, ack);  chk(ack, 1'b0, "device address ACKed");
        i2c_wr_byte(8'h00, ack);        chk(ack, 1'b0, "register address ACKed");
        i2c_wr_byte(8'h44, ack);        chk(ack, 1'b0, "data byte 0 ACKed");
        i2c_wr_byte(8'hD5, ack);
        i2c_wr_byte(8'h66, ack);
        i2c_stop;

        chk(r0, 8'h44, "burst write byte 0 -> r0");
        chk(r1, 8'hD5, "burst write byte 1 -> r1 (auto-increment)");
        chk(r2, 8'h66, "burst write byte 2 -> r2");
        chk(r3, 8'h00, "r3 untouched");

        // ---------------- wrong device address -----------------------
        i2c_start;
        i2c_wr_byte({7'h55, 1'b0}, ack);
        chk(ack, 1'b1, "wrong device address NACKed");
        i2c_stop;

        // ---------------- read burst ---------------------------------
        $display("--- I2C read burst ---");
        i2c_start;
        i2c_wr_byte({DEV, 1'b0}, ack);
        i2c_wr_byte(8'h00, ack);        // set register pointer
        i2c_start;                      // repeated START
        i2c_wr_byte({DEV, 1'b1}, ack);  chk(ack, 1'b0, "read address ACKed");
        i2c_rd_byte(d, 1'b1);           chk(d, 8'h44, "read byte 0 = r0");
        i2c_rd_byte(d, 1'b1);           chk(d, 8'hD5, "read byte 1 = r1");
        i2c_rd_byte(d, 1'b0);           chk(d, 8'h66, "read byte 2 = r2 (NACK)");
        i2c_stop;

        // ---------------- RO register --------------------------------
        i2c_start;
        i2c_wr_byte({DEV, 1'b0}, ack);
        i2c_wr_byte(8'h04, ack);
        i2c_start;
        i2c_wr_byte({DEV, 1'b1}, ack);
        i2c_rd_byte(d, 1'b0);           chk(d, 8'h5C, "read of RO register");
        i2c_stop;

        // ---------------- POR strobe accounting ----------------------
        $display("--- POR strobe accounting ---");

        evt_cnt = 0;
        i2c_start;
        i2c_wr_byte({DEV, 1'b0}, ack);
        i2c_wr_byte(8'h04, ack);
        i2c_start;
        i2c_wr_byte({DEV, 1'b1}, ack);
        i2c_rd_byte(d, 1'b0);           // single byte, NACK
        i2c_stop;
        chk(evt_cnt, 1, "1-byte read of evt -> 1 POR pulse");

        // Single byte from r3: evt (addr 4) is never transmitted.
        evt_cnt = 0;
        i2c_start;
        i2c_wr_byte({DEV, 1'b0}, ack);
        i2c_wr_byte(8'h03, ack);
        i2c_start;
        i2c_wr_byte({DEV, 1'b1}, ack);
        i2c_rd_byte(d, 1'b0);
        i2c_stop;
        chk(evt_cnt, 0, "1-byte read of r3 -> no POR pulse at addr 4");

        // Two bytes from r3 crosses into evt: exactly one pulse.
        evt_cnt = 0;
        i2c_start;
        i2c_wr_byte({DEV, 1'b0}, ack);
        i2c_wr_byte(8'h03, ack);
        i2c_start;
        i2c_wr_byte({DEV, 1'b1}, ack);
        i2c_rd_byte(d, 1'b1);
        i2c_rd_byte(d, 1'b0);           chk(d, 8'h5C, "2-byte read crosses into evt");
        i2c_stop;
        chk(evt_cnt, 1, "2-byte read from r3 -> exactly 1 POR pulse");

        // ---------------- address saturation at 0x7F -----------------
        // A burst that runs off the top must stay at 0x7F, not wrap to 0.
        $display("--- address saturation ---");
        i2c_start;
        i2c_wr_byte({DEV, 1'b0}, ack);
        i2c_wr_byte(8'h7E, ack);
        i2c_wr_byte(8'hC1, ack);        // -> 0x7E (unmapped)
        i2c_wr_byte(8'hC2, ack);        // -> 0x7F (unmapped)
        i2c_wr_byte(8'hC3, ack);        // -> 0x7F again; a wrap would hit r0
        i2c_stop;
        chk(r0, 8'h44, "write burst saturates at 0x7F (r0 untouched)");

        i2c_start;
        i2c_wr_byte({DEV, 1'b0}, ack);
        i2c_wr_byte(8'h7F, ack);
        i2c_start;
        i2c_wr_byte({DEV, 1'b1}, ack);
        i2c_rd_byte(d, 1'b1);
        i2c_rd_byte(d, 1'b0);           // a wrap would return r0 here
        i2c_stop;
        chk(d, 8'h00, "read burst saturates at 0x7F");

        chk(sda_s_oe, 1'b0, "slave releases SDA when idle");

        if (errors == 0) $display("PASS: I2C integration checks passed.");
        else             $display("FAIL: %0d I2C integration errors.", errors);
        $finish;
    end

    initial begin
        #50_000_000;
        $display("FAIL: I2C testbench timeout");
        $finish;
    end
endmodule
