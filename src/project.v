/*
 * Barrel-threaded protocol emulator: 4 threads, one pipeline, one 512 x 32 SRAM
 * macro for instructions, an SPI slave to program it. See design/isa.md.
 *
 * Pin map
 *   ui[0..2]  host SCK, MOSI, CS_N          uo[7]  host MISO
 *   uio[0..7] protocol pins 0..7 (bidirectional, per-pin open-drain mask)
 *   uo[0..6]  protocol output pins 8..14    ui[3..7] protocol input pins 8..12
 * Protocol pin n of the ISA means: output n = uio[n] (n < 8) or uo[n-8],
 * input n = uio[n] (n < 8) or ui[n-5] (8 <= n < 13).
 */

`default_nettype none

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
    localparam NT  = 4;         // threads (at most 8)
    localparam FAW = 2;         // FIFO depth = 2**FAW words

    // host interface
    wire        miso;
    wire [2:0]  thread_sel;
    wire        cfg_we, prog_we, txf_push, rxf_pop, txf_full, rxf_empty;
    wire [3:0]  cfg_addr;
    wire [8:0]  prog_addr;
    wire [31:0] wdata, rxf_dout;

    pb_host u_host (
        .clk(clk), .rst_n(rst_n),
        .sck(ui_in[0]), .mosi(ui_in[1]), .cs_n(ui_in[2]), .miso(miso),
        .thread_sel(thread_sel), .cfg_we(cfg_we), .cfg_addr(cfg_addr),
        .prog_we(prog_we), .prog_addr(prog_addr), .txf_push(txf_push),
        .rxf_pop(rxf_pop), .wdata(wdata),
        .txf_full(txf_full), .rxf_dout(rxf_dout), .rxf_empty(rxf_empty)
    );

    // core and instruction memory
    wire [15:0] pins_out, dirs_out, od_out;
    // The protocol input pins are asynchronous to clk: two flip-flops before
    // the core, so a pin that changes at a clock edge cannot upset it.
    reg  [15:0] pins_meta, pins_in;
    always @(posedge clk) begin
        pins_meta <= {3'b000, ui_in[7:3], uio_in};
        pins_in   <= pins_meta;
    end
    wire        sram_men, sram_wen, sram_ren;
    wire [8:0]  sram_addr;
    wire [31:0] sram_din, sram_bm, sram_dout;

    pb_core #(.NT(NT), .FAW(FAW)) u_core (
        .clk(clk), .rst_n(rst_n),
        .prog_we(prog_we), .prog_addr(prog_addr), .prog_data(wdata),
        .thread_sel(thread_sel), .cfg_we(cfg_we), .cfg_addr(cfg_addr), .cfg_data(wdata),
        .txf_push(txf_push), .txf_din(wdata), .txf_full(txf_full),
        .rxf_pop(rxf_pop), .rxf_dout(rxf_dout), .rxf_empty(rxf_empty),
        .pins_in(pins_in), .pins_out(pins_out), .dirs_out(dirs_out), .od_out(od_out),
        .sram_men(sram_men), .sram_wen(sram_wen), .sram_ren(sram_ren),
        .sram_addr(sram_addr), .sram_din(sram_din), .sram_bm(sram_bm),
        .sram_dout(sram_dout)
    );

    // The instance name ("sram") is referenced by MACROS and PDN_MACRO_CONNECTIONS in src/config.json
    RM_IHPSG13_1P_512x32_c2_bm_bist sram (
        .A_CLK(clk), .A_MEN(sram_men), .A_WEN(sram_wen), .A_REN(sram_ren),
        .A_ADDR(sram_addr), .A_DIN(sram_din), .A_DLY(1'b1), .A_DOUT(sram_dout),
        .A_BM(sram_bm),
        .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0),
        .A_BIST_REN(1'b0), .A_BIST_ADDR(9'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
    );

    // pads: uio[n] drives low when open-drain and the thread wrote 0
    assign uio_out = pins_out[7:0];
    assign uio_oe  = (od_out[7:0] & dirs_out[7:0] & ~pins_out[7:0]) |
                     (~od_out[7:0] & dirs_out[7:0]);
    assign uo_out  = {miso, pins_out[14:8]};

    wire _unused = &{ena, pins_out[15], dirs_out[15:8], od_out[15:8], 1'b0};
endmodule
