/*
 * Copyright (c) 2026 Adiz Fazilov, Jason Evans
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// Barrel-threaded protocol emulator, top level. See docs/info.md.
//
//   ui[0:2]  host SPI (SCK, MOSI, CS_N); uo[7] is MISO
//   Protocol pins P0..P7 are the bidirectional uio pins, P8..P12 are inputs
//   ui[3:7], and P8..P14 are outputs uo[0:6] (always driven, directions are
//   ignored there). The open-drain mask only applies to P0..P7.
module tt_um_adiz983 (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  // Two-flop synchroniser on the 13 protocol input pins
  reg [12:0] in_s1, in_s2;
  always @(posedge clk) begin
    if (!rst_n) begin
      in_s1 <= 13'd0;
      in_s2 <= 13'd0;
    end else begin
      in_s1 <= {ui_in[7:3], uio_in};
      in_s2 <= in_s1;
    end
  end

  wire [15:0] pin_in = {3'b000, in_s2};
  wire [15:0] pin_out, pin_dir, pin_od;

  wire        bus_wr, bus_rd, bus_rlate_v, miso;
  wire [6:0]  bus_addr;
  wire [31:0] bus_wdata, bus_rdata, bus_rlate;

  pb_host host (
      .clk(clk), .rst_n(rst_n),
      .sck(ui_in[0]), .mosi(ui_in[1]), .cs_n(ui_in[2]), .miso(miso),
      .bus_wr(bus_wr), .bus_rd(bus_rd), .bus_addr(bus_addr), .bus_wdata(bus_wdata),
      .bus_rdata(bus_rdata), .bus_rlate_v(bus_rlate_v), .bus_rlate(bus_rlate)
  );

  wire        sram_men, sram_wen, sram_ren;
  wire [8:0]  sram_addr;
  wire [31:0] sram_din, dout;

  pb_core core (
      .clk(clk), .rst_n(rst_n),
      .bus_wr(bus_wr), .bus_rd(bus_rd), .bus_addr(bus_addr), .bus_wdata(bus_wdata),
      .bus_rdata(bus_rdata), .bus_rlate_v(bus_rlate_v), .bus_rlate(bus_rlate),
      .pin_in(pin_in), .pin_out(pin_out), .pin_dir(pin_dir), .pin_od(pin_od),
      .sram_men(sram_men), .sram_wen(sram_wen), .sram_ren(sram_ren),
      .sram_addr(sram_addr), .sram_din(sram_din), .sram_dout(dout)
  );

  // The instance name ("sram") is referenced by MACROS and PDN_MACRO_CONNECTIONS in src/config.json
  RM_IHPSG13_1P_512x32_c2_bm_bist sram (
      .A_CLK      (clk),
      .A_MEN      (sram_men),
      .A_WEN      (sram_wen),
      .A_REN      (sram_ren),
      .A_ADDR     (sram_addr),
      .A_DIN      (sram_din),
      .A_DLY      (1'b1),               // must be tied high (see the macro datasheet)
      .A_DOUT     (dout),
      .A_BM       (32'hFFFFFFFF),       // whole-word writes
      .A_BIST_CLK (1'b0),
      .A_BIST_EN  (1'b0),
      .A_BIST_MEN (1'b0),
      .A_BIST_WEN (1'b0),
      .A_BIST_REN (1'b0),
      .A_BIST_ADDR(9'd0),
      .A_BIST_DIN (32'd0),
      .A_BIST_BM  (32'd0)
  );

  // P0..P7: open-drain pins pull low when dir = 1 and out = 0, and release otherwise
  assign uio_out = pin_out[7:0];
  assign uio_oe  = (pin_od[7:0] & (pin_dir[7:0] & ~pin_out[7:0])) | (~pin_od[7:0] & pin_dir[7:0]);
  assign uo_out  = {miso, pin_out[14:8]};

  // List all unused inputs to prevent warnings
  wire _unused = &{ena, pin_out[15], pin_dir[15:8], pin_od[15:8], 1'b0};

endmodule
