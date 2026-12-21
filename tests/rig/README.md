# Hardware test rig: the "mystery chip"

Test equipment for `sniff`, kept under `tests/` because it does none of the program's work. It is not counted toward the Sprint limit; `sprint_count.py` skips `tests/`.

## What it is

An FPGA design that drives 11 header pins with known signals, all at once: a UART, an I2C bus, an SPI bus, a clock, two PWM signals and an idle pin. A logic analyser records the pins, and `sniff` has to label them without being told which is which. All signals come from one clock, so their edges line up with each other. That is the hardest case for telling a free clock from an SPI clock.

| File | What it is |
|---|---|
| `make_rom_test.py` | Builds `mystery.mem` from the same waveform generator the unit tests use, writes `expected_from_rom.csv`, runs `sniff` on it and prints PASS or FAIL |
| `mystery.mem` | The ROM: 80,000 words of 11 bits, one word per 0.25 us, looping every 20 ms |
| `mystery_chip_test.v` | The player: a clock divider, an address counter and the ROM (about 20 lines of logic) |
| `mystery_chip.xdc` | Constraint **template**. The pin names must be filled in from the board's own files |
| `expected_from_rom.csv` | Synthetic: what an ideal analyser would record from the pins |

## Answer key (which pin carries what)

| Pin | Signal |
|---|---|
| 0 | SPI SCK, 1 MHz, mode 0 |
| 1 | PWM 50 Hz, 1.5 ms high (servo style) |
| 2 | UART 115200 8N1, text `Mystery chip\r\n`, with one 0.75 us glitch after the fifth byte |
| 3 | I2C SDA |
| 4 | idle high |
| 5 | SPI MISO |
| 6 | PWM 25 kHz, 30% duty |
| 7 | SPI CS |
| 8 | clock 125 kHz |
| 9 | I2C SCL, 100 kHz (write to 0x48, then a probe of 0x3C that gets a NACK) |
| 10 | SPI MOSI |

The I2C lines are driven push-pull by the FPGA, with no second device, so the ACK bits are part of the played pattern.

## Status

- `make_rom_test.py` runs and prints PASS: `sniff` labels all 11 pins of the ROM correctly.
- `mystery_chip_test.v` has **not** been simulated or built yet. Results from real pins go in `samples/real/`.

## Build (Vivado)

1. New RTL project for the board's FPGA part. Add `mystery_chip_test.v` as the top module and `mystery.mem` as a design source (memory file).
2. Fill in `mystery_chip.xdc` and add it. Set `CLK_HZ` if the board clock is not 200 MHz.
3. Generate the bitstream and program the board.
4. Clip the analyser onto the 11 pins and a ground pin. Threshold 3.3 V, 50 MHz or more, 100 ms or longer. Export CSV into `samples/real/`.
5. `py sniff.py samples\real\<file>.csv` and compare with the answer key.
