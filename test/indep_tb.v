// Independent (hand-written) testbench for reg_gen v2 semantics.
// Deliberately NOT generated: expectations are written from the spec,
// not derived from the generator's own model.
`timescale 1ns/1ps

module indep_tb;
    reg  clk = 0, rst_n = 0, wr_en = 0, rd_en = 0;
    reg  [7:0] addr = 0, wdata = 0;
    wire [7:0] rdata;

    reg  [3:0] flg_set;
    wire [3:0] flg;
    wire       cmd_go;
    wire       st_rdp;
    reg  [7:0] st_val;
    wire [7:0] cfg;
    wire [7:0] hwv;
    reg  [7:0] hwv_i;
    reg        hwv_we;

    integer errors = 0;
    integer go_cnt = 0, rdp_cnt = 0;

    regs_indep u (
        .clk(clk), .rst_n(rst_n), .addr(addr), .wr_en(wr_en), .rd_en(rd_en),
        .wdata(wdata), .rdata(rdata),
        .irq_flags_o(flg), .irq_flags_set_i(flg_set),
        .cmd_go_p_o(cmd_go),
        .st_val_i(st_val), .st_rd_pulse_o(st_rdp),
        .cfg_val_o(cfg),
        .hw_val_o(hwv), .hw_val_i(hwv_i), .hw_val_we_i(hwv_we)
    );

    always #5 clk = ~clk;
    always @(posedge clk) if (cmd_go) go_cnt  = go_cnt  + 1;
    always @(posedge clk) if (st_rdp) rdp_cnt = rdp_cnt + 1;

    task chk;
        input [31:0] got, exp;
        input [8*64-1:0] msg;
        begin
            if (got !== exp) begin
                $display("FAIL: %0s: got %0d, exp %0d", msg, got, exp);
                errors = errors + 1;
            end else
                $display("  ok: %0s", msg);
        end
    endtask

    // single-cycle strobe write
    task wr;
        input [7:0] a, d;
        begin
            @(posedge clk); #1;
            addr = a; wdata = d; wr_en = 1'b1;
            @(posedge clk); #1;
            wr_en = 1'b0;
        end
    endtask

    task rd;
        input [7:0] a;
        begin
            @(posedge clk); #1;
            addr = a; rd_en = 1'b1;
            @(posedge clk); #1;
            rd_en = 1'b0;
        end
    endtask

    initial begin
        flg_set = 4'h0; st_val = 8'h00;
        hwv_i = 8'h00; hwv_we = 1'b0;
        #23 rst_n = 1'b1;
        @(posedge clk); #1;

        // ---------------- W1C: hardware set has precedence ------------
        $display("--- W1C semantics ---");

        // plain hw set of bits [1:0]
        flg_set = 4'b0011;
        @(posedge clk); #1;
        flg_set = 4'b0000;
        @(posedge clk); #1;
        chk(flg, 4'b0011, "hw set raises flags");

        // write 0 must not clear
        wr(8'h00, 8'h00);
        chk(flg, 4'b0011, "write-0 does not clear");

        // partial clear: clear bit0 only
        wr(8'h00, 8'h01);
        chk(flg, 4'b0010, "write-1 clears only addressed bit");

        // clear remaining
        wr(8'h00, 8'h02);
        chk(flg, 4'b0000, "write-1 clears remaining bit");

        // THE RACE: hw set of bit2 concurrent with sw clear of bit2.
        // Spec: hardware wins, the event survives.
        @(posedge clk); #1;
        addr = 8'h00; wdata = 8'h04; wr_en = 1'b1; flg_set = 4'b0100;
        @(posedge clk); #1;
        wr_en = 1'b0; flg_set = 4'b0000;
        chk(flg, 4'b0100, "concurrent hw set + sw clear -> set wins");

        // and it is still clearable afterwards
        wr(8'h00, 8'h04);
        chk(flg, 4'b0000, "clearable once set input released");

        // clearing bit0 must not disturb a concurrent set of bit1
        @(posedge clk); #1;
        addr = 8'h00; wdata = 8'h01; wr_en = 1'b1; flg_set = 4'b0010;
        @(posedge clk); #1;
        wr_en = 1'b0; flg_set = 4'b0000;
        chk(flg, 4'b0010, "clear of one bit leaves concurrent set of another");
        wr(8'h00, 8'h0F);

        // ---------------- POW1 / POR pulse width ---------------------
        $display("--- pulse width ---");

        // single-cycle strobe: exactly one pulse, in the cycle right
        // after the write edge (same timing as the level-qualified v1)
        go_cnt = 0;
        wr(8'h01, 8'h01);
        chk(cmd_go, 1'b1, "POW1 asserted in cycle after write edge");
        @(posedge clk); #1;
        chk(cmd_go, 1'b0, "POW1 self-clears next cycle");
        chk(go_cnt, 1, "single-cycle write -> 1 pulse");

        // strobe held high for 4 cycles: still exactly one pulse
        go_cnt = 0;
        @(posedge clk); #1;
        addr = 8'h01; wdata = 8'h01; wr_en = 1'b1;
        repeat (4) @(posedge clk);
        #1; wr_en = 1'b0;
        repeat (3) @(posedge clk); #1;
        chk(go_cnt, 1, "4-cycle held wr_en -> 1 pulse");

        // two separate transactions with the strobe dropping between
        go_cnt = 0;
        wr(8'h01, 8'h01);
        wr(8'h01, 8'h01);
        repeat (2) @(posedge clk); #1;
        chk(go_cnt, 2, "two discrete writes -> 2 pulses");

        // writing 0 to the POW1 bit must not pulse
        go_cnt = 0;
        wr(8'h01, 8'h00);
        repeat (2) @(posedge clk); #1;
        chk(go_cnt, 0, "write-0 to POW1 -> no pulse");

        // POR: same three checks on the read strobe
        rdp_cnt = 0;
        rd(8'h02);
        chk(st_rdp, 1'b1, "POR asserted in cycle after read edge");
        @(posedge clk); #1;
        chk(st_rdp, 1'b0, "POR self-clears next cycle");
        chk(rdp_cnt, 1, "single-cycle read -> 1 pulse");

        rdp_cnt = 0;
        @(posedge clk); #1;
        addr = 8'h02; rd_en = 1'b1;
        repeat (4) @(posedge clk);
        #1; rd_en = 1'b0;
        repeat (3) @(posedge clk); #1;
        chk(rdp_cnt, 1, "4-cycle held rd_en -> 1 pulse");

        rdp_cnt = 0;
        rd(8'h00);              // read a different register
        repeat (2) @(posedge clk); #1;
        chk(rdp_cnt, 0, "read of other address -> no POR pulse");

        // POR must not disturb read data
        st_val = 8'hA5; #1;
        rd(8'h02);
        chk(rdata, 8'hA5, "POR register still returns read data");

        // ---------------- RWE: polarity and priority -----------------
        $display("--- RWE semantics ---");

        chk(hwv, 8'h3C, "RWE field holds its declared reset value");

        // hardware write enable is active-high: with it tied/idle at 0
        // the bus owns the field
        wr(8'h04, 8'h11);
        chk(hwv, 8'h11, "RWE bus write takes effect with we_i = 0");

        // hardware write
        @(posedge clk); #1;
        hwv_i = 8'h77; hwv_we = 1'b1;
        @(posedge clk); #1;
        hwv_we = 1'b0;
        chk(hwv, 8'h77, "RWE hardware write with we_i = 1");

        // concurrent bus + hardware write: hardware wins
        @(posedge clk); #1;
        addr = 8'h04; wdata = 8'h99; wr_en = 1'b1;
        hwv_i = 8'h22; hwv_we = 1'b1;
        @(posedge clk); #1;
        wr_en = 1'b0; hwv_we = 1'b0;
        chk(hwv, 8'h22, "concurrent bus + hw write -> hw wins");

        // ---------------- held strobe: one write per transaction -----
        $display("--- held write strobe ---");

        // W1C: flags [1:0] pending, software acks exactly those two with
        // a write strobe held for 3 cycles.  A new bit-0 event arrives
        // after the first edge of the hold.  The ack happened before the
        // event existed, so the event must survive.
        flg_set = 4'b0011;
        @(posedge clk); #1;
        flg_set = 4'b0000;
        @(posedge clk); #1;
        addr = 8'h00; wdata = 8'h03; wr_en = 1'b1;
        @(posedge clk); #1;          // edge 1: ack applied
        flg_set = 4'b0001;           // new event, one cycle
        @(posedge clk); #1;          // edge 2
        flg_set = 4'b0000;
        @(posedge clk); #1;          // edge 3
        wr_en = 1'b0;
        chk(flg, 4'b0001, "held W1C ack: bit1 acked, new bit0 event kept");
        wr(8'h00, 8'h0F);
        chk(flg, 4'b0000, "flags clear after explicit ack");

        // RWE: bus write held for 3 cycles, hardware write after the
        // first edge.  The hardware value is the most recent update and
        // must not be overwritten by a repeat of the same bus write.
        @(posedge clk); #1;
        addr = 8'h04; wdata = 8'h55; wr_en = 1'b1;
        @(posedge clk); #1;          // edge 1: bus write
        hwv_i = 8'hC3; hwv_we = 1'b1;
        @(posedge clk); #1;          // edge 2: hw write
        hwv_we = 1'b0;
        @(posedge clk); #1;          // edge 3
        wr_en = 1'b0;
        chk(hwv, 8'hC3, "held bus write does not clobber later hw write");

        // RW samples only the first data word, even if the bus changes.
        wr(8'h03, 8'hA5);
        @(posedge clk); #1;
        addr = 8'h03; wdata = 8'h3C; wr_en = 1'b1;
        @(posedge clk); #1; wdata = 8'h42;
        repeat (2) @(posedge clk);
        #1; wr_en = 1'b0;
        chk(cfg, 8'h3C, "held RW ignores later data");
        wr(8'h03, 8'hA5);
        chk(cfg, 8'hA5, "fresh RW strobe accepts new data");

        // ---------------- held strobe across an address change -------
        // Edge mode counts one transaction per rising edge of the strobe,
        // whatever the address does while it stays high.  A master that
        // holds the strobe across back-to-back accesses must use
        // --pulse-mode level; pin the edge-mode behaviour down here.
        $display("--- held strobe, address changes ---");
        flg_set = 4'b0101;
        @(posedge clk); #1;
        flg_set = 4'b0000;
        go_cnt = 0;
        @(posedge clk); #1;
        addr = 8'h01; wdata = 8'h01; wr_en = 1'b1;   // cmd.go: edge
        @(posedge clk); #1;
        addr = 8'h00; wdata = 8'h05;                  // irq ack: no edge
        @(posedge clk); #1;
        addr = 8'h03; wdata = 8'h42;                  // cfg: still no edge
        @(posedge clk); #1;
        wr_en = 1'b0;
        @(posedge clk); #1;
        chk(cfg, 8'hA5, "address change cannot start an RW write");
        chk(go_cnt, 1, "held wr_en: POW1 at the rising edge pulses");
        chk(flg, 4'b0101, "held wr_en: W1C ack after the edge not applied");
        wr(8'h00, 8'h05);
        chk(flg, 4'b0000, "flags clear after a fresh ack");

        rdp_cnt = 0;
        @(posedge clk); #1;
        addr = 8'h03; rd_en = 1'b1;                   // cfg (no POR): edge
        @(posedge clk); #1;
        addr = 8'h02;                                 // st (POR): no edge
        @(posedge clk); #1;
        rd_en = 1'b0;
        @(posedge clk); #1;
        chk(rdp_cnt, 0, "held rd_en: no POR pulse without a rising edge");

        // ---------------- reset behaviour ----------------------------
        $display("--- reset ---");

        chk(cfg, 8'hA5, "RW field holds its declared reset value");

        // put both registers into a non-reset state
        wr(8'h03, 8'h5A);
        chk(cfg, 8'h5A, "RW field takes a written value");
        flg_set = 4'b1111;
        @(posedge clk); #1;
        flg_set = 4'b0000;
        @(posedge clk); #1;
        chk(flg, 4'b1111, "W1C flags set before reset");

        // Assert reset BETWEEN clock edges and check that the outputs
        // respond before the next edge.  A synchronous reset would not
        // take effect until the next posedge, so this distinguishes the
        // two -- a plain "reset works" test would not.
        rst_n = 1'b0;
        #1;
        chk(cfg, 8'hA5, "async reset restores RW reset value with no clock edge");
        chk(flg, 4'b0000, "async reset clears W1C flags with no clock edge");
        @(posedge clk); #1;
        rst_n = 1'b1;
        @(posedge clk); #1;
        chk(cfg, 8'hA5, "value still at reset after release");

        // ---------------- summary ------------------------------------
        if (errors == 0) $display("PASS: independent checks all passed.");
        else             $display("FAIL: %0d independent errors.", errors);
        $finish;
    end
endmodule
