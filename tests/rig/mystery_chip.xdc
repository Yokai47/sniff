## Constraints TEMPLATE for the mystery chip. Fill in from your own board files before building.
## Nothing here was checked against the board: the pin names below are placeholders.

## 1. Board clock: copy the clock pin, IOSTANDARD and create_clock lines from a project
##    that already works on this board, renaming the ports to sys_clk_p / sys_clk_n.
# set_property PACKAGE_PIN <clock P pin> [get_ports sys_clk_p]
# set_property IOSTANDARD  <as in your working project> [get_ports sys_clk_p]
# create_clock -period 5.000 [get_ports sys_clk_p]      ;# 5 ns = 200 MHz; change with CLK_HZ

## 2. Eleven outputs on an expansion header whose bank is powered at 3.3 V.
##    Check the bank voltage in the board manual first; the analyser threshold must match it.
# set_property PACKAGE_PIN <header pin 0> [get_ports {pin[0]}]
# ... one line per pin, pin[0] to pin[10] ...
# set_property IOSTANDARD LVCMOS33 [get_ports {pin[*]}]
