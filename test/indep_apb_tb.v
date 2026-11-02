// Independent (hand-written) APB testbench.
// Expectations come from the README and the AMBA APB specification,
// not from the generator's own model.
`timescale 1ns/1ps

module indep_apb_tb;
    reg         PCLK = 0, PRESETn = 0;
    reg         PSEL = 0, PENABLE = 0, PWRITE = 0;
    reg  [7:0]  PADDR = 0, PWDATA = 0;
    wire [7:0]  PRDATA;
    wire        PREADY, PSLVERR;

    reg  [3:0]  flg_set;
    wire [3:0]  flg;
    wire        cmd_go;
    wire        st_rdp;
    reg  [7:0]  st_val;
    wire [7:0]  cfg;
    wire [7:0]  hwv;
    reg  [7:0]  hwv_i = 8'h00;
    reg         hwv_we = 1'b0;

    integer errors = 0;
    integer go_cnt = 0, rdp_cnt = 0;

    regs_indep_apb u (
        .PCLK(PCLK), .PRESETn(PRESETn), .PSEL(PSEL), .PENABLE(PENABLE),
        .PWRITE(PWRITE), .PADDR(PADDR), .PWDATA(PWDATA), .PRDATA(PRDATA),
        .PREADY(PREADY), .PSLVERR(PSLVERR),
        .irq_flags_o(flg), .irq_flags_set_i(flg_set),
        .cmd_go_p_o(cmd_go),
        .st_val_i(st_val), .st_rd_pulse_o(st_rdp),
        .cfg_val_o(cfg),
        .hw_val_o(hwv), .hw_val_i(hwv_i), .hw_val_we_i(hwv_we)
    );

    always #5 PCLK = ~PCLK;
    always @(posedge PCLK) if (cmd_go) go_cnt  = go_cnt  + 1;
    always @(posedge PCLK) if (st_rdp) rdp_cnt = rdp_cnt + 1;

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

    // Standard APB write: IDLE -> SETUP -> ACCESS -> IDLE
    task apb_wr;
        input [7:0] a, d;
        begin
            @(posedge PCLK); #1;
            PSEL = 1'b1; PENABLE = 1'b0; PWRITE = 1'b1;
            PADDR = a; PWDATA = d;
            @(posedge PCLK); #1;
            PENABLE = 1'b1;
            @(posedge PCLK); #1;
            PSEL = 1'b0; PENABLE = 1'b0; PWRITE = 1'b0;
        end
    endtask

    task apb_rd;
        input  [7:0] a;
        output [7:0] d;
        begin
            @(posedge PCLK); #1;
            PSEL = 1'b1; PENABLE = 1'b0; PWRITE = 1'b0; PADDR = a;
            @(posedge PCLK); #1;
            PENABLE = 1'b1;
            @(posedge PCLK);
            d = PRDATA;             // sampled at the end of ACCESS
            #1;
            PSEL = 1'b0; PENABLE = 1'b0;
        end
    endtask

    reg [7:0] rd;

    initial begin
        flg_set = 4'h0; st_val = 8'h00;
        #23 PRESETn = 1'b1;
        @(posedge PCLK); #1;

        // ------------- PRDATA gating ---------------------------------
        $display("--- PRDATA gating ---");

        // cfg resets to 0xA5 and st_val is non-zero, so an ungated
        // read mux would be showing something other than 0 here.
        st_val = 8'hC3;
        PADDR  = 8'h03;             // address of cfg, deliberately valid
        PSEL   = 1'b0; PENABLE = 1'b0; PWRITE = 1'b0;
        @(posedge PCLK); #1;
        chk(PRDATA, 8'h00, "PRDATA is zero while PSEL is low");

        PADDR = 8'h02;              // st (RO input driven to 0xC3)
        @(posedge PCLK); #1;
        chk(PRDATA, 8'h00, "PRDATA stays zero for any address while deselected");

        // and it must still deliver real data when selected
        apb_rd(8'h03, rd);
        chk(rd, 8'hA5, "selected read returns register data");
        apb_rd(8'h02, rd);
        chk(rd, 8'hC3, "selected read returns RO input");

        // deselecting again returns it to zero
        @(posedge PCLK); #1;
        chk(PRDATA, 8'h00, "PRDATA returns to zero after deselect");

        // PRDATA must be valid during SETUP as well as ACCESS, since
        // gating is on PSEL alone
        @(posedge PCLK); #1;
        PSEL = 1'b1; PENABLE = 1'b0; PWRITE = 1'b0; PADDR = 8'h03;
        @(posedge PCLK); #1;
        chk(PRDATA, 8'hA5, "PRDATA valid during SETUP phase");
        PENABLE = 1'b1;
        @(posedge PCLK); #1;
        PSEL = 1'b0; PENABLE = 1'b0;

        // ------------- no write outside ACCESS -----------------------
        $display("--- APB protocol ---");

        // SETUP phase only (PENABLE never asserted): must not write
        @(posedge PCLK); #1;
        PSEL = 1'b1; PENABLE = 1'b0; PWRITE = 1'b1;
        PADDR = 8'h03; PWDATA = 8'h5A;
        @(posedge PCLK); #1;
        PSEL = 1'b0; PWRITE = 1'b0;
        @(posedge PCLK); #1;
        chk(cfg, 8'hA5, "no write commits without PENABLE");

        // PENABLE without PSEL: must not write
        @(posedge PCLK); #1;
        PSEL = 1'b0; PENABLE = 1'b1; PWRITE = 1'b1;
        PADDR = 8'h03; PWDATA = 8'h5A;
        @(posedge PCLK); #1;
        PENABLE = 1'b0; PWRITE = 1'b0;
        @(posedge PCLK); #1;
        chk(cfg, 8'hA5, "no write commits without PSEL");

        // a proper transfer does write
        apb_wr(8'h03, 8'h5A);
        chk(cfg, 8'h5A, "full APB write commits");

        // ------------- strobes over APB ------------------------------
        go_cnt = 0;
        apb_wr(8'h01, 8'h01);
        repeat (2) @(posedge PCLK); #1;
        chk(go_cnt, 1, "one POW1 pulse per APB write transfer");

        rdp_cnt = 0;
        apb_rd(8'h02, rd);
        repeat (2) @(posedge PCLK); #1;
        chk(rdp_cnt, 1, "one POR pulse per APB read transfer");

        // a read of a different register must not pulse POR
        rdp_cnt = 0;
        apb_rd(8'h03, rd);
        repeat (2) @(posedge PCLK); #1;
        chk(rdp_cnt, 0, "no POR pulse for other addresses");

        // ------------- W1C over APB ----------------------------------
        flg_set = 4'b0110;
        @(posedge PCLK); #1;
        flg_set = 4'b0000;
        @(posedge PCLK); #1;
        chk(flg, 4'b0110, "hw set over APB");

        apb_wr(8'h00, 8'h02);       // flags are bits [3:0]
        chk(flg, 4'b0100, "APB write-1 clears one flag");

        // ------------- RWE over APB ----------------------------------
        // hardware write enable is active-high; idle at 0 the bus owns it
        apb_wr(8'h04, 8'h66);
        chk(hwv, 8'h66, "APB write to RWE with we_i = 0");

        chk(PREADY,  1'b1, "PREADY tied high");
        chk(PSLVERR, 1'b0, "PSLVERR tied low");

        if (errors == 0) $display("PASS: independent APB checks all passed.");
        else             $display("FAIL: %0d independent APB errors.", errors);
        $finish;
    end
endmodule
