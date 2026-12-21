# sniff: label an unlabelled header from one logic-analyser capture

**Code Olympics Winter Championship 2026, lane: Sprint** (300 of 300 counted lines, Python standard library only).

You clip a logic analyser onto the pins of a board you did not design, record, export a CSV, and then you have to know what you are looking at before any decoder is any use: which pins belong together, which one is a clock, what baud rate, which SPI mode. `sniff` works that out by itself, for every pin in the capture at once. Give it a DSView/DSLogic CSV export (or any `time,ch0,ch1,...` CSV) and, with **no configuration**, it:

- measures each line's bit period from its edges, robust to jitter and stray spikes;
- decides whether the lines form a **UART** (8N1, baud snapped to a standard rate), an **I2C** bus (START/STOP conditions) or an **SPI** bus (clock, data lines, optional chip select, mode 0 to 3), and says **how confident** it is and **why**;
- sets aside lines that are a **free-running clock** or a **PWM signal** (frequency, duty cycle, high time), so they are not mistaken for part of a bus;
- decodes the bytes and flags **UART framing errors**, **I2C NACKs** and **glitches** (pulses shorter than a third of the bit period);
- prints a readable summary, or the same data as JSON with `--json`.

Why: beginners (the author included) waste time guessing settings in a protocol decoder. One command now gives a first answer and shows its reasoning, so the guess can be checked.

What is and is not new: every analyser program decodes these buses once you pick the decoder and its settings by hand, and some can guess a UART baud rate. Pinout finders such as JTAGulator exist, but they are hardware that drives the pins. `sniff` is passive: it works from a recording any logic analyser can make, and labels all pins in one pass.

**Demo video (43 s):** [docs/sniff-demo.mp4](docs/sniff-demo.mp4). The bench, then the tool run on Windows: a real Raspberry Pi 5 capture with UART, I2C and SPI at once, the 11-pin mystery header, a broken file, and the tests.

## Run it (Windows Command Prompt)

Needs Python 3 from python.org (the `py` launcher); nothing to install. Tested with Python 3.8, 3.11, 3.12 and 3.13 on Linux (not yet on Windows). Run the commands from the project folder (the one holding `sniff.py`).

```
py sniff.py samples\uart_115200.csv
py sniff.py samples\i2c_100k.csv
py sniff.py samples\spi_mode0.csv
py sniff.py samples\mixed_uart_i2c.csv
py sniff.py --json samples\spi_mode3.csv
py sniff.py samples\real\real_uart_9600.csv        (after you record it, see samples\real\README.md)
```

Exit codes: `0` a bus was decoded, `1` nothing recognised, `2` bad input (one-line message, no traceback).

Tests and line count:

```
py tests\make_samples_test.py                     (re-creates the synthetic samples; the tests also do this)
py -m unittest discover -s tests -v
py sprint_count.py                           (the organisers' official counter)
py tests\count_lines_test.py                      (our own counter for the same rule, as a cross-check)
```

On Linux or macOS use `python3` instead of `py` and `/` instead of `\`.

### Example output

```
sniff: samples\uart_115200_framing.csv  (2.324 ms captured)

UART on rx_tx=0  confidence 86%
  why: idles high, 91% of edge gaps are whole bits, 18/19 have a stop bit
  rate: measured 115178 baud -> 115200 baud, 8N1
  data: 46 72 61 6D 69 6E 67 3A 20 58 20 6D 61 72 6B 73 20 69 74  |Framing: X marks it|
  ERROR framing error at 1.0928 ms (byte 0x58, stop bit low)
```

## Samples

The two files in `samples/real/` are **real** recordings (see Limits). Everything else directly in `samples/` is **synthetic**, made by `tests/make_samples_test.py` with a fixed random seed, and every file says so in its first lines. They cover UART at 9600, 38400, 57600, 115200 and 1,000,000 baud with 3% edge jitter, one framing error, one glitch, the old DSView comma-decimal bug, I2C at 100 kHz (with a NACKed probe) and 400 kHz (repeated START and a read), SPI mode 0 (with and without CS) and mode 3, a file holding UART and I2C together, an 11-pin "mystery header" with every kind of line at once in shuffled order, a coarsely sampled clock, and broken files. `samples/real/` is for real DSLogic recordings; its README explains how to make them.

## How detection works, in plain words

1. **Read the file.** DSView normally writes a row only when some line changes, so each row means "these levels hold until the next row". The full every-sample export and plain `time,ch0,...` files work the same way. Each line becomes a list of edges (time and new level).
2. **Find each line's time unit.** Every gap between edges should be a whole number of bit times. Ignore tiny gaps (glitches), take the typical shortest gap as a first guess, then work out how many bits each gap holds and divide total time by total bits. Averaging over hundreds of gaps cancels jitter. This is like a greatest common divisor that tolerates noise.
3. **Remove glitches.** A pulse shorter than a third of the line's unit cannot be real data; it is listed and removed.
4. **Try I2C on every pair of lines that idle high.** In I2C, the data line only moves while the clock is high for START (falls) and STOP (rises), and those come after whole 9-bit groups (8 bits + ACK). The score is the share of such moves that land in the right place.
5. **Set aside free-running clocks and PWM.** A bus clock stops between messages. A line whose rising edges are evenly spaced and still going when the capture ends is a plain clock (about half high, half low) or a PWM signal (anything else). These are claimed here, because step 6 would otherwise take a free clock for an SPI clock and any line whose edges happen to line up with it for data.
6. **Try SPI with each remaining busy line as the clock.** A data line changes on one clock edge and is read on the other, so its edges line up with one edge type. Lines that line up are data lines. A quiet line that rests high and is low at every clock edge is chip select. Clock level at rest gives CPOL; the edge the data never changes on is the sampling edge, which gives CPHA.
7. **Try UART on whatever is left.** The line must rest high; decoding 8N1 frames at the measured baud should give stop bits that are high. The score is the share of good frames times the share of edge gaps that fitted whole bits.
8. Attempts above a threshold become buses; the best rejected attempts are printed as "rejected ... (why)", so you can see what else was considered.

## Key decisions

- **Score by decoding.** Instead of a pile of separate heuristics, each protocol guess is decoded and the result is scored on rules the real protocol must obey. One mechanism gives the answer, the confidence and the explanation.
- **I2C first, then free clocks and PWM, then SPI, then UART.** Real I2C data changes just after the clock falls, which also looks like SPI; I2C's START/STOP structure is the stricter test, so it goes first and claims its lines. Free clocks go before SPI for the reason in step 5. This order came from a test: an 11-pin capture with a clock and two PWM lines made the earlier version invent a second SPI bus.
- **Least-squares period, not the smallest gap.** The smallest gap is the one most hurt by jitter; fitting all gaps is not.
- **A read's last NACK is not an error.** In I2C the master NACKs the last byte of a read on purpose, so only address NACKs and write-byte NACKs are flagged.
- **MOSI and MISO are not named.** From the wires alone they look the same; the tool says so rather than guess.
- **Tooling files are named `*_test`.** On Windows, `sprint_count.py` gets file paths from git (which writes `tests/x`) but splits them on `\`, so it does not see the `tests` folder and counted our generator and rig as source (612 lines). Naming them `*_test` makes them free under the counter's file-name rule as well, so it reports 300 on Windows, macOS and Linux.
- **Inside 300 lines honestly:** no packed lines; docstrings and comments are free under the rules and are used to explain why. The sample generator, tests and our own line counter are in `tests/` (free as test tooling; they do none of the program's work).

## Limits (known, not hidden)

- UART is 8N1 only (no parity, no 7 or 9 bits, no inverted lines). Baud is snapped only within 3% of a standard rate; otherwise it says "non-standard".
- I2C 10-bit addresses are shown as 7-bit plus data; clock stretching works only through the period fit, untested.
- SPI assumes MSB first and at least 4 data edges inside bursts; a frame cut by the start of the capture is missed.
- A line with one isolated spike and no other activity has no bit period to compare with, so that spike is not flagged.
- A line that is high over 95% of the time with short regular dips is not called PWM: on the real capture that was the SPI chip select of a repeating message, and the first version mislabelled it. A real PWM signal above 95% or below 5% duty is therefore missed.
- A clock that stops before the capture ends is not seen as free-running. An SPI burst that fills the whole capture with no pause would be seen as a free clock. PWM needs at least 4 pulses in the capture.
- Digital captures only. Reading a scope's voltage export (and reporting each pin's logic voltage) is the next step, not done.
- Real hardware so far: two recordings of a Raspberry Pi 5 on a DSLogic U3Pro32 at 10 MHz, wires clipped on in no planned order. `samples/real/real_pi_uart_i2c_spi.csv` holds all three buses at once and every one is decoded correctly: UART 115200 8N1 (`Hello sniff`, 169 of 169 frames good), I2C at 99.9 kHz with 13 real NACKs, SPI mode 0 at 1 MHz (`9F 00 A5 5A`). `real_pi_i2c_spi.csv` is the first recording, made with the UART lead on the wrong pin. Other boards, voltages and speeds are untested.

## How AI tools were used

Built with AI assistance from Claude (Anthropic) I made the design and system architecture and later brianstomed the idea with claude to check if it can add or modify substance to it and after some Deliberation we reached a conclusion . The commits in this repository were made during the build session.I set the direction: the lane, the move from a single-bus decoder to a whole-header pinout finder, and the FPGA test rig that exposed the clock-versus-SPI bug. I tested it on Windows, where the official counter misreads the `tests` folder (hence the `*_test` file names), and recorded the real captures in `samples/real/`


## How to explain this code

`sniff.py`, top to bottom.

**Constants.** `BAUDS` is the list of standard baud rates we snap to. `LEVELS` maps the text a CSV may hold (`0/1`, `true/false`, `low/high`) to 0 or 1. `UNITS` turns `k`, `M`, `G` in DSView's header into numbers.

**`class Line`** holds one channel: `name`, starting level `init`, and two parallel lists `t` (edge times) and `v` (level after each edge).
- `add(t, level)` records an edge only if the level really changed, so every-sample files collapse to edges.
- `at(t)` answers "what was the level at time t?" with a binary search (`bisect_right`) over the edge times.
- `rising()` returns the times of rising edges (used to measure a clock's full period).

**`load_csv(path)`** reads the file line by line. Lines starting with `;` or `#` are comments, except that DSView's `Sample rate` and `Sample count` are picked out of them. The first non-comment row is a header if its first cell is not a number; otherwise the file has no header and channels are called `ch0`, `ch1`... Duplicate names get a suffix. A row with one extra column whose first two cells join into a number is the old DSView comma-decimal bug, so the time is glued back and a warning is added. Every other problem (wrong column count, time going backwards, a value that is not 0/1, no rows) raises `ValueError` with the line number. Returns the lines, the capture length and the warnings.

**`_is_number(text)`** is True for a plain decimal number (checked with a regular expression, so "inf" and "nan" are not numbers); used to spot headers and bad times.

**`estimate_period(times)`** finds the time unit. It sorts the gaps between edges, drops gaps under a third of the 10th-percentile gap (glitches), takes the median of the shortest cluster as a first guess, then keeps gaps that are close (within a quarter unit) to a whole multiple of 1 to 12 units and sets period = total time / total units. It does this twice. It returns the period and the share of gaps that fitted, which later feeds confidence.

**`find_glitches(line)`** walks the edges; when two edges are closer than a third of the line's unit, it records a glitch (time and width) and skips both edges, which keeps the level history consistent.

**`decode_uart(line, period)`** looks for falling edges (start bits) that are still low half a bit later, reads the 8 data bits at the middle of each bit (1.5, 2.5, ... bit times after the start edge, least significant first), checks the stop bit at 9.5 bit times is high (otherwise `ok` is False, a framing error), and then waits until that point before looking for the next start bit.

**`decode_i2c(scl, sda)`** merges SDA edges and SCL rising edges in time order. On each SCL rise inside a transfer it reads SDA as one bit. An SDA edge while SCL is high is START (falling) or STOP (rising). When a transfer ends, the extra SCL rise that lifted the clock for STOP is dropped, and the transfer "fits" if it holds whole 9-bit groups. The score is good moves / all moves, lowered if no STOP was seen. Returns the transfers and the score.

**`msb_bytes(bits)`** packs a list of bits into bytes, most significant bit first (I2C and SPI order).

**`_i2c_transfer(start, bits)`** splits the bits into 9-bit groups: 8 data bits and an ACK bit. The first byte is the 7-bit address plus the read/write bit. An ACK bit of 1 is a NACK and becomes an error, except on the last byte of a read, where the master NACKs on purpose.

**`spi_alignment(clock, data, half)`** looks at each data edge that sits inside a burst of clock activity and asks whether it is within 0.3 of a half-period of a rising or a falling clock edge. Returns the share that lines up with the more common edge type, and which type that is (the "change" edge).

**`decode_spi(clock, data, cs, half, sample_rising)`** cuts the capture into frames: each chip-select-low window, or, with no chip select, each burst of clock edges separated by more than 8 clock periods. In each frame it reads every data line at each sampling edge and packs the bits into bytes. A frame whose bit count is not a multiple of 8 gets an error.

**`try_spi(clock, active, lines, used)`** is one SPI guess with a given clock. It measures the clock period from its rising edges, scores every other busy line with `spi_alignment` (data lines must have clearly fewer edges than the clock), keeps those scoring 0.7 or more as data, works out CPOL (clock level at rest) and CPHA (is the sampling edge the first edge after rest?), and picks as chip select the quiet line that rests high and is low at 95% or more of the clock edges. Returns the result and the names of the lines it claims.

**`periodic(line, end)`** asks "is this a free-running clock or PWM?". It takes the rising edges and the gaps between them. If there are fewer than 3 gaps, or the longest gap is more than 1.35 times the shortest (not steady), or the last rising edge is more than about one period before the end of the capture (it stopped), the answer is no. Otherwise period = average gap, high time = average time from each rise to the next fall, duty = high time / period. A duty between 45% and 55% is called CLOCK, anything else PWM. Confidence is 1 minus the spread of the gaps relative to the period.

**`try_uart(line)`** is one UART guess on one line: decode with the line's own unit, score = share of frames with a good stop bit times the share of gaps that fitted, and snap the baud to the nearest standard rate if within 3%.

**`classify(lines, end)`** runs the guesses in order: I2C on every pair of busy lines that rest high (best score first, threshold 0.8), then `periodic` on every unclaimed line, then SPI with each remaining line as clock (busiest first), then UART on what is left (threshold 0.6). The inner `keep()` files each guess either as a bus (claiming its lines and attaching their glitches) or as a rejected candidate.

**`analyse(capture)`** estimates each line's unit, removes glitches and re-estimates, calls `classify`, and builds the result dictionary (buses, lines that are not part of any bus, the three best rejected guesses). This dictionary is exactly what `--json` prints.

**`_bytes_text(values)`** formats bytes as hex plus printable ASCII, like a hex dump.

**`report(res)`** turns the result dictionary into the human summary: one block per bus with lines, confidence, reason, rate, decoded data and every error and glitch with its time.

**`main(argv)`** handles the command line with `argparse`, turns any file or format error into a one-line message and exit code 2, prints the report or JSON, and returns 0 if a bus was found, else 1.

**Tests (`tests/`, not counted).** `make_samples_test.py` draws waveforms in time (UART frames with jitter, I2C bit by bit, SPI in each mode), snaps them to the sample grid and writes both CSV styles. `test_sniff.py` checks protocol, rate within 2%, exact bytes, the expected errors and glitches (and no false ones), the mystery header (every pin's role, clock and PWM rate and duty), bad-input exit codes, JSON, loader edge cases, the period estimator, 150 random files that must not crash, and the line count. `count_lines_test.py` applies the Sprint counting rule. `tests/rig/` is the hardware test rig: an FPGA design that plays known waveforms on real pins (see its README).
