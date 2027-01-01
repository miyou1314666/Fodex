// Fault: truncate an overflowing sum instead of saturating it.
module TopModule (
    input  logic signed [7:0] a,
    input  logic signed [7:0] b,
    output logic signed [7:0] y
);
    assign y = a + b;
endmodule
