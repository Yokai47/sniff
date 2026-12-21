// Mystery chip: test rig for sniff. NOT part of the counted program (see README.md here).
//
// Plays a ROM of recorded-style waveforms on 11 header pins so a logic analyser can record
// them and sniff can be checked against a known answer. One 11-bit word (bit n = pin n) is
// put on the pins every 0.25 us; the 80,000-word ROM loops every 20 ms.
// The ROM contents (mystery.mem) are made by make_rom_test.py.
//
// CLK_HZ must match the board clock. The tick is CLK_HZ / 4 MHz clock cycles long.
module mystery_chip #(
    parameter integer CLK_HZ = 200_000_000,
    parameter integer TICKS  = 80_000
) (
    input  wire        sys_clk_p,   // differential board clock
    input  wire        sys_clk_n,
    output reg  [10:0] pin = 11'h7FF
);
    localparam integer DIV = CLK_HZ / 4_000_000;   // clock cycles per ROM word (50 at 200 MHz)

    wire clk_in, clk;
    IBUFDS u_ibuf (.I(sys_clk_p), .IB(sys_clk_n), .O(clk_in));
    BUFG   u_bufg (.I(clk_in), .O(clk));

    (* rom_style = "block" *) reg [10:0] rom [0:TICKS-1];
    initial $readmemh("mystery.mem", rom);

    reg [7:0]  div  = 0;
    reg [16:0] addr = 0;

    always @(posedge clk) begin
        if (div == DIV - 1) begin
            div  <= 0;
            pin  <= rom[addr];                               // all 11 pins change on the same clock edge
            addr <= (addr == TICKS - 1) ? 17'd0 : addr + 17'd1;
        end else begin
            div <= div + 8'd1;
        end
    end
endmodule
