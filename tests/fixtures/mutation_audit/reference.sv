module ReferenceModule (
    input  logic signed [7:0] a,
    input  logic signed [7:0] b,
    output logic signed [7:0] y
);
    integer total;
    always_comb begin
        total = int'(a) + int'(b);
        if (total > 127)
            y = 8'sd127;
        else if (total < -128)
            y = 8'sh80;
        else
            y = total[7:0];
    end
endmodule
