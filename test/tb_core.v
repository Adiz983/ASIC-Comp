`default_nettype none
`timescale 1ns / 1ps

// Testbench for pb_core with the real (behavioural) IHP 512x32 SRAM model.
module tb_core ();
  initial begin
    $dumpfile("tb_core.fst");
    $dumpvars(0, tb_core);
    #1;
  end

  reg         clk = 0;
  reg         rst_n = 0;
  reg         prog_we = 0;
  reg  [8:0]  prog_addr = 0;
  reg  [31:0] prog_data = 0;
  reg  [2:0]  thread_sel = 0;
  reg         cfg_we = 0;
  reg  [3:0]  cfg_addr = 0;
  reg  [31:0] cfg_data = 0;
  reg         txf_push = 0;
  reg  [31:0] txf_din = 0;
  wire        txf_full;
  reg         rxf_pop = 0;
  wire [31:0] rxf_dout;
  wire        rxf_empty;
  reg  [15:0] pins_in = 0;
  wire [15:0] pins_out, dirs_out, od_out;

  wire        sram_men, sram_wen, sram_ren;
  wire [8:0]  sram_addr;
  wire [31:0] sram_din, sram_bm, sram_dout;

  pb_core dut (
      .clk(clk), .rst_n(rst_n),
      .prog_we(prog_we), .prog_addr(prog_addr), .prog_data(prog_data),
      .thread_sel(thread_sel), .cfg_we(cfg_we), .cfg_addr(cfg_addr), .cfg_data(cfg_data),
      .txf_push(txf_push), .txf_din(txf_din), .txf_full(txf_full),
      .rxf_pop(rxf_pop), .rxf_dout(rxf_dout), .rxf_empty(rxf_empty),
      .pins_in(pins_in), .pins_out(pins_out), .dirs_out(dirs_out), .od_out(od_out),
      .sram_men(sram_men), .sram_wen(sram_wen), .sram_ren(sram_ren),
      .sram_addr(sram_addr), .sram_din(sram_din), .sram_bm(sram_bm),
      .sram_dout(sram_dout)
  );

  RM_IHPSG13_1P_512x32_c2_bm_bist sram (
      .A_CLK(clk), .A_MEN(sram_men), .A_WEN(sram_wen), .A_REN(sram_ren),
      .A_ADDR(sram_addr), .A_DIN(sram_din), .A_DLY(1'b1), .A_DOUT(sram_dout),
      .A_BM(sram_bm),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
      .A_BIST_REN(1'b0), .A_BIST_ADDR(9'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
  );
endmodule
