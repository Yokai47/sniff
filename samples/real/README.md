# Real captures (to be recorded by the entrant)

The files in `samples/` are **synthetic** (made by `tests/make_samples_test.py`). This folder is for **real recordings** from a DreamSourceLab DSLogic analyser, so judges can see the tool work on real wires. Aim for 6 to 10 files.

## What you need
- DSLogic (U3Pro32 or any DSLogic) with DSView installed on the PC.
- A Raspberry Pi 5 as the "talker" (any board that speaks UART, I2C and SPI will do).
- Jumper wires. **Always connect a DSLogic ground lead to a Pi ground pin (physical pin 6)** first. Without a shared ground the capture is noise.

## Pi 5 header pins used (3.3 V logic)
| Signal | GPIO | Physical pin |
|---|---|---|
| UART TX | GPIO14 | 8 |
| I2C SDA | GPIO2 | 3 |
| I2C SCL | GPIO3 | 5 |
| SPI MOSI | GPIO10 | 19 |
| SPI MISO | GPIO9 | 21 |
| SPI SCLK | GPIO11 | 23 |
| SPI CE0 (chip select) | GPIO8 | 24 |
| Ground | — | 6 |

Turn on the three interfaces once with `sudo raspi-config` > Interface Options: Serial Port (login shell **No**, hardware **Yes**), I2C **Yes**, SPI **Yes**, then reboot. Only clip the analyser onto pins; never connect a signal generator output to a Pi pin.

## DSView settings
1. Mode: **Logic Analyzer**. Enable only the channels you wired (fewer channels allow higher rates and longer captures).
2. Threshold: set it for **3.3 V logic** in the device options.
3. **Sample rate at least 10x the bit rate**, more is better:
   - UART 9600 / 115200: **10 MHz**
   - I2C 100 kHz / 400 kHz: **10 MHz**
   - SPI 1–2 MHz: **25 MHz or 50 MHz**
4. Duration: 100–200 ms is enough. Use a simple trigger, **falling edge** on the UART TX line, the I2C SDA line or the SPI CS line, press Start, then run the Pi command below.
5. Name the channels in DSView if you like (e.g. TX, SDA, SCL, SCK, MOSI, CS); sniff does **not** need names, it works the lines out itself.
6. Export: **File > Export > CSV**. Either the default (only changed samples) or the original-data option works. Save into this folder.

## Suggested recordings (send known data so you can check the output)
| File name | Pi command (run on the Pi) | Expect |
|---|---|---|
| `real_uart_9600.csv` | `stty -F /dev/serial0 9600 raw -echo; printf 'Hello sniff 9600\r\n' > /dev/serial0` | UART 9600, the text |
| `real_uart_115200.csv` | same with `115200` | UART 115200, the text |
| `real_i2c_probe_100k.csv` | `i2cdetect -y 1` (probes every address; with nothing attached every probe is a NACK) | I2C ~100 kHz, NACKs |
| `real_i2c_write_100k.csv` | `i2cset -y 1 0x48 0x01 0x55` (NACK if nothing at 0x48, ACKs if a sensor is there) | address 0x48 write |
| `real_i2c_400k.csv` | add `dtparam=i2c_arm_baudrate=400000` to `/boot/firmware/config.txt`, reboot, repeat the write | I2C ~400 kHz |
| `real_spi_mode0.csv` | wire a jumper from pin 19 to pin 21 (loopback), then `python3 -c "import spidev;s=spidev.SpiDev();s.open(0,0);s.max_speed_hz=1000000;s.mode=0;print(s.xfer2([0x9F,0x00,0xA5,0x5A]))"` | SPI mode 0, 1 MHz, 9F 00 A5 5A |
| `real_spi_mode3.csv` | same with `s.mode=3` and `s.max_speed_hz=2000000` | SPI mode 3, 2 MHz |

The Python one-liners only produce test signals on the Pi; they are not part of the submitted program. If `import spidev` fails, install it with `sudo apt install python3-spidev`.

## After recording
For each file, add one line below: file name, what was sent, sample rate, and what `py sniff.py <file>` printed. If sniff gets one wrong, keep the file: it is an honest test case.

| File | Sent | Sample rate | sniff result |
|---|---|---|---|
| | | | |
