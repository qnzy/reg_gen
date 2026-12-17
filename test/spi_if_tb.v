// Integration test: spi_slave.v driving a generated reg_gen block.
// Hand-written master BFM, SPI mode 0.
`timescale 1ns/1ps

module spi_if_tb;

    parameter  SYS_HALF = 5;      // 100 MHz sys_clk
    parameter  SCK_HALF = 50;     // sclk half-period
    parameter  PHASE    = 0;      // sclk-vs-sys_clk phase offset (ns)

    parameter SCK_HIGH = SCK_HALF;
    parameter SCK_LOW  = SCK_HALF;

    reg sys_clk = 0, rst_n = 0;
    always #SYS_HALF sys_clk = ~sys_clk;

    reg  sclk = 0, mosi = 0, cs_n = 1;
    wire miso, miso_oe;

    wire [6:0] addr;
    wire       wr_en, rd_en;
    wire [7:0] wdata, rdata;

    spi_slave dut (
        .sys_clk(sys_clk), .rst_n(rst_n),
        .sclk(sclk), .mosi(mosi), .cs_n(cs_n),
        .miso(miso), .miso_oe(miso_oe),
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

    // One SPI byte, mode 0: master drives MOSI while SCLK low,
    // samples MISO at the end of the low phase (i.e. just before the
    // rising edge the slave expects it to be sampled on).
    task spi_byte;
        input  [7:0] d;
        output [7:0] q;
        integer i;
        begin
            for (i = 7; i >= 0; i = i - 1) begin
                sclk = 1'b0;
                mosi = d[i];
                #SCK_LOW;
                q[i] = miso;
                sclk = 1'b1;
                #SCK_HIGH;
            end
            sclk = 1'b0;
        end
    endtask

    reg [7:0] resp;

    task spi_open;  begin cs_n = 1'b0; #(SCK_HALF); end endtask
    task spi_close; begin #(SCK_HALF); cs_n = 1'b1; #(4*SCK_HALF); end endtask

    integer i;
    reg [7:0] got [0:7];

    initial begin
        evt_val = 8'hE7;
        #100 rst_n = 1'b1;
        #100;
        #PHASE;
        #0.25;  // avoid stimulus racing sys_clk on whole-ns phase steps

        // ---------------- write burst --------------------------------
        $display("--- SPI write burst ---");
        spi_open;
        spi_byte(8'h80, resp);       // write, addr 0
        spi_byte(8'h11, resp);
        spi_byte(8'hA2, resp);
        spi_byte(8'h33, resp);
        spi_close;

        chk(r0, 8'h11, "burst write byte 0 -> r0");
        chk(r1, 8'hA2, "burst write byte 1 -> r1 (auto-increment)");
        chk(r2, 8'h33, "burst write byte 2 -> r2");
        chk(r3, 8'h00, "r3 untouched");

        // ---------------- single write -------------------------------
        spi_open;
        spi_byte(8'h83, resp);       // write, addr 3
        spi_byte(8'hAB, resp);
        spi_close;
        chk(r3, 8'hAB, "single write to addr 3");

        // ---------------- read burst ---------------------------------
        $display("--- SPI read burst ---");
        spi_open;
        spi_byte(8'h00, got[0]);     // read, addr 0 -> response is filler
        spi_byte(8'h00, got[1]);
        spi_byte(8'h00, got[2]);
        spi_byte(8'h00, got[3]);
        spi_close;

        chk(got[0], 8'h00, "header response byte is 0x00");
        chk(got[1], 8'h11, "read byte 1 = r0");
        chk(got[2], 8'hA2, "read byte 2 = r1");
        chk(got[3], 8'h33, "read byte 3 = r2");

        // ---------------- read of an RO register ---------------------
        spi_open;
        spi_byte(8'h04, resp);       // read, addr 4 (evt)
        spi_byte(8'h00, got[0]);
        spi_close;
        chk(got[0], 8'hE7, "read of RO register returns input");

        // ---------------- POR side effects ---------------------------
        // Reading N bytes must produce exactly N read pulses at the
        // addresses actually transmitted -- no strobe at addr+N.
        $display("--- POR strobe accounting ---");

        evt_cnt = 0;
        spi_open;
        spi_byte(8'h04, resp);       // read 1 byte from evt
        spi_byte(8'h00, resp);
        spi_close;
        chk(evt_cnt, 1, "1-byte read of evt -> 1 POR pulse");

        // Read one byte from addr 3.  Only addr 3 is transmitted, so
        // evt (addr 4) must not be strobed at all.
        evt_cnt = 0;
        spi_open;
        spi_byte(8'h03, resp);       // read 1 byte from r3
        spi_byte(8'h00, resp);
        spi_close;
        chk(evt_cnt, 0, "1-byte read of r3 -> no POR pulse at addr 4");

        // Two bytes from addr 3: transmits r3 and evt, so exactly one.
        evt_cnt = 0;
        spi_open;
        spi_byte(8'h03, resp);
        spi_byte(8'h00, resp);
        spi_byte(8'h00, got[0]);
        spi_close;
        chk(got[0], 8'hE7, "2-byte read crosses into evt");
        chk(evt_cnt, 1, "2-byte read from r3 -> exactly 1 POR pulse");

        // ---------------- address saturation at 0x7F -----------------
        // A burst that runs off the top must stay at 0x7F, not wrap to 0.
        $display("--- address saturation ---");
        spi_open;
        spi_byte(8'hFE, resp);       // write, addr 0x7E
        spi_byte(8'hC1, resp);       // -> 0x7E (unmapped)
        spi_byte(8'hC2, resp);       // -> 0x7F (unmapped)
        spi_byte(8'hC3, resp);       // -> 0x7F again; a wrap would hit r0
        spi_close;
        chk(r0, 8'h11, "write burst saturates at 0x7F (r0 untouched)");

        spi_open;
        spi_byte(8'h7F, resp);       // read, addr 0x7F
        spi_byte(8'h00, got[0]);
        spi_byte(8'h00, got[1]);     // a wrap would return r0 here
        spi_close;
        chk(got[1], 8'h00, "read burst saturates at 0x7F");

        // ---------------- frame aborted mid-byte ----------------------
        // CS rising after 3 bits of a data byte must discard them; the
        // next frame starts at bit 0 of a fresh header.
        $display("--- CS abort mid-byte ---");
        spi_open;
        spi_byte(8'h81, resp);       // write, addr 1
        for (i = 7; i >= 5; i = i - 1) begin
            sclk = 1'b0; mosi = 1'b1; #SCK_LOW;
            sclk = 1'b1;              #SCK_HIGH;
        end
        sclk = 1'b0;
        spi_close;
        chk(r1, 8'hA2, "partial byte discarded on CS rise");
        spi_open;
        spi_byte(8'h82, resp);       // write, addr 2
        spi_byte(8'h5A, resp);
        spi_close;
        chk(r2, 8'h5A, "next frame realigned after mid-byte abort");
        chk(r1, 8'hA2, "aborted frame left r1 untouched");

        // A reset during a read must not turn dummy bytes into writes.
        spi_open;
        spi_byte(8'h00, resp);
        #1 rst_n = 0;
        #(8*SYS_HALF) rst_n = 1;
        #(8*SYS_HALF);
        spi_byte(8'h81, resp);
        spi_byte(8'hA5, resp);
        spi_close;
        chk(r1, 0, "ignore false write header after reset under CS");

        // A second interrupted frame would otherwise trigger a read pulse.
        evt_cnt = 0;
        spi_open;
        spi_byte(8'h80, resp);
        #1 rst_n = 0;
        #(8*SYS_HALF) rst_n = 1;
        spi_byte(8'h04, resp);
        spi_byte(8'h00, resp);
        spi_close;
        chk(resp, 0, "MISO stays zero for aborted frame");
        chk(evt_cnt, 0, "no read side effects after reset under CS");
        spi_open;
        spi_byte(8'h81, resp);
        spi_byte(8'hA5, resp);
        spi_close;
        chk(r1, 8'hA5, "first fresh frame works after reset");

        // ---------------- miso_oe ------------------------------------
        $display("--- miso_oe gating ---");
        chk(miso_oe, 1'b0, "miso_oe released when cs_n high");

        // Driven from the raw pin, so assertion and release must happen
        // without waiting for the synchroniser.  One sys_clk period of
        // slack here would still pass with ~csn_s; a full 2-3 would not.
        cs_n = 1'b0;  #1;
        chk(miso_oe, 1'b1, "miso_oe asserts within 1ns of cs_n falling");
        cs_n = 1'b1;  #1;
        chk(miso_oe, 1'b0, "miso_oe releases within 1ns of cs_n rising");

        // Must stay released in reset even with cs_n asserted, so a chip
        // held in reset cannot contend on a shared MISO net.
        cs_n  = 1'b0;  #1;
        rst_n = 1'b0;  #1;
        chk(miso_oe, 1'b0, "miso_oe released in reset despite cs_n low");
        rst_n = 1'b1;  #1;
        chk(miso_oe, 1'b1, "miso_oe re-asserts after reset release");
        cs_n  = 1'b1;  #(4*SCK_HALF);

        if (errors == 0) $display("PASS: SPI integration checks passed.");
        else             $display("FAIL: %0d SPI integration errors.", errors);
        $finish;
    end

    initial begin
        #2_000_000;
        $display("FAIL: SPI testbench timeout");
        $finish;
    end
endmodule
