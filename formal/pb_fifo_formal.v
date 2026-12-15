// Formal wrapper for src/pb_fifo.v (SymbiYosys, see pb_fifo.sby).
//
// The FIFO is compared with a scoreboard: a plain ring buffer and a counter that follow the documented
// behaviour (push when full and pop when empty are ignored, flush empties it, first word falls through).
// Every cycle after reset the FIFO's empty and full flags and its head word must agree with the scoreboard.
// Together this says: nothing is lost, nothing is repeated, order is kept, a full FIFO ignores a push
// (even when a pop happens in the same cycle) and an empty one ignores a pop.
//
// Inputs are free, so the solver chooses every push/pop/flush/reset sequence. Bounded model check: the
// result holds for every sequence up to the depth in the .sby file (12 clocks: the FIFO fills, a pointer
// wraps once, and push and pop meet while it is full; deeper runs take hours with yices), not for all lengths.
`default_nettype none

module pb_fifo_formal (
    input wire       clk,
    input wire       rst_n,
    input wire       flush,
    input wire       push,
    input wire       pop,
    input wire [7:0] din
);
    localparam W = 8, AW = 2, DEPTH = 1 << AW;

    wire [W-1:0] dout;
    wire         empty, full;

    pb_fifo #(.W(W), .AW(AW)) dut (
        .clk(clk), .rst_n(rst_n), .flush(flush), .push(push), .din(din),
        .pop(pop), .dout(dout), .empty(empty), .full(full)
    );

    // the design has no initial values: start with a reset
    reg f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume(!rst_n);

    // scoreboard
    reg [W-1:0]  sb [0:DEPTH-1];
    reg [AW-1:0] head;
    reg [AW:0]   cnt;
    wire         sb_empty = (cnt == 0);
    wire         sb_full  = (cnt == DEPTH);
    wire [AW-1:0] widx    = head + cnt[AW-1:0];
    wire         do_push  = push && !sb_full;
    wire         do_pop   = pop && !sb_empty;

    always @(posedge clk) begin
        if (!rst_n || flush) begin
            head <= {AW{1'b0}};
            cnt  <= {(AW + 1){1'b0}};
        end else begin
            if (do_push) sb[widx] <= din;
            if (do_pop)  head <= head + 1'b1;
            cnt <= cnt + {{AW{1'b0}}, do_push} - {{AW{1'b0}}, do_pop};
        end
    end

    always @(*) begin
        if (f_past_valid) begin
            assert(cnt <= DEPTH);
            assert(empty == sb_empty);
            assert(full  == sb_full);
            assert(!(empty && full));
            if (!sb_empty) assert(dout == sb[head]);
        end
    end

    // the interesting corners are reachable
    always @(posedge clk) begin
        if (f_past_valid) begin
            cover(full);
            cover($past(full) && $past(push) && $past(pop) && !$past(flush) && $past(rst_n));  // push + pop while full
            cover($past(empty) && $past(pop) && !empty);                                       // pop on empty, then data
            cover(cnt == 3 && empty == 1'b0 && !full);
        end
    end
endmodule
