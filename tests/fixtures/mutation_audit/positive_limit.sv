// Fault: saturate positive overflow to 126 instead of 127.
module TopModule (
    input  logic signed [7:0] a,
    input  logic signed [7:0] b,
    output logic signed [7:0] y
);
    logic signed [8:0] sum;
    assign sum = $signed({a[7], a}) + $signed({b[7], b});
    always_comb begin
        if (sum > 9'sd127)
            y = 8'sd126;
        else if (sum < -9'sd128)
            y = 8'sh80;
        else
            y = sum[7:0];
    end
endmodule
