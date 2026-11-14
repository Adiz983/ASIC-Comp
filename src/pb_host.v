// SPI slave (mode 0, MSB first) that lets the host program the core.
//
// Every frame is 56 clocks with CS_N low:
//   16 command bits | 8 dummy clocks | 32 data bits
// command[15]    1 = write, 0 = read
// command[14:12] space: 0 config register, 1 program memory, 2 TX FIFO,
//                       3 RX FIFO, 4 status, 5 ID
// command[8:0]   program word address (space 1)
// command[7:4]   config register address (space 0)
// command[2:0]   thread (all spaces)
// A write takes effect after the 56th clock. Reads return data during the last
// 32 clocks; a read of the RX FIFO pops it after the 56th clock. Status read:
// bit 0 = TX FIFO full, bit 1 = RX FIFO empty (of the selected thread).
// ID read: 32'h50424D31 ("PBM1").
//
// SCK, MOSI and CS_N are synchronised to clk, so SCK must be at most clk / 16.
// The 8 dummy clocks give the read data time to settle before the first data bit.
`default_nettype none

module pb_host (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        sck,
    input  wire        mosi,
    input  wire        cs_n,
    output wire        miso,
    output reg  [2:0]  thread_sel,
    output reg         cfg_we,
    output reg  [3:0]  cfg_addr,
    output reg         prog_we,
    output reg  [8:0]  prog_addr,
    output reg         txf_push,
    output reg         rxf_pop,
    output reg  [31:0] wdata,
    input  wire        txf_full,
    input  wire [31:0] rxf_dout,
    input  wire        rxf_empty
);
    reg sck_s1, sck_s2, sck_d, mosi_s1, mosi_s2, cs_s1, cs_s2;
    reg [5:0]  n;            // SCK rising edges seen in this frame
    reg [15:0] cmd;
    reg [31:0] rd_sh;
    reg        miso_q;

    wire rise = sck_s2 & ~sck_d;
    wire fall = ~sck_s2 & sck_d;
    wire [15:0] cmd_next = {cmd[14:0], mosi_s2};

    reg [31:0] rd_data;
    always @* begin
        case (cmd[14:12])
            3'd3:    rd_data = rxf_dout;
            3'd4:    rd_data = {30'd0, rxf_empty, txf_full};
            3'd5:    rd_data = 32'h50424D31;
            default: rd_data = 32'd0;
        endcase
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            sck_s1 <= 1'b0; sck_s2 <= 1'b0; sck_d <= 1'b0;
            mosi_s1 <= 1'b0; mosi_s2 <= 1'b0;
            cs_s1 <= 1'b1; cs_s2 <= 1'b1;
            n <= 6'd0; cmd <= 16'd0; rd_sh <= 32'd0; miso_q <= 1'b0;
            thread_sel <= 3'd0; cfg_we <= 1'b0; cfg_addr <= 4'd0;
            prog_we <= 1'b0; prog_addr <= 9'd0; txf_push <= 1'b0; rxf_pop <= 1'b0;
            wdata <= 32'd0;
        end else begin
            sck_s1 <= sck;  sck_s2 <= sck_s1;  sck_d <= sck_s2;
            mosi_s1 <= mosi;  mosi_s2 <= mosi_s1;
            cs_s1 <= cs_n;  cs_s2 <= cs_s1;

            cfg_we <= 1'b0;  prog_we <= 1'b0;  txf_push <= 1'b0;  rxf_pop <= 1'b0;

            if (cs_s2) begin                       // idle: forget the frame
                n <= 6'd0;
                miso_q <= 1'b0;
            end else begin
                if (rise) begin
                    if (n < 6'd60) n <= n + 6'd1;
                    if (n < 6'd16)  cmd <= cmd_next;
                    if (n >= 6'd24 && n < 6'd56) wdata <= {wdata[30:0], mosi_s2};
                    if (n == 6'd15) thread_sel <= cmd_next[2:0];
                    if (n == 6'd55) begin          // 56th clock: frame complete
                        cfg_addr  <= cmd[7:4];
                        prog_addr <= cmd[8:0];
                        if (cmd[15]) begin
                            case (cmd[14:12])
                                3'd0: cfg_we   <= 1'b1;
                                3'd1: prog_we  <= 1'b1;
                                3'd2: txf_push <= 1'b1;
                                default: ;
                            endcase
                        end else if (cmd[14:12] == 3'd3) begin
                            rxf_pop <= 1'b1;
                        end
                    end
                end
                if (fall && n >= 6'd24 && n < 6'd56) begin   // data phase: update MISO
                    if (n == 6'd24) begin
                        miso_q <= rd_data[31];
                        rd_sh  <= {rd_data[30:0], 1'b0};
                    end else begin
                        miso_q <= rd_sh[31];
                        rd_sh  <= {rd_sh[30:0], 1'b0};
                    end
                end
            end
        end
    end

    assign miso = miso_q;
endmodule
