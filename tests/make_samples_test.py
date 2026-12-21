"""Synthetic capture generator for sniff's tests (test tooling only; not part of the program).

Writes SYNTHETIC logic-analyser captures into samples/ in two formats:
  * DSView style: ';' header lines, 'Time(s), A, B' header, one row only when a line changes
  * generic style: 'time,ch0,...' header, one row per sample (like DSView's "original data")
Every file says "synthetic" in its header. A fixed random seed keeps the files identical
between runs. Run:  py tests\\make_samples_test.py   (or python3 tests/make_samples_test.py)
"""
import os
import random

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "samples")

# Expected results, imported by test_sniff.py so the tests and the samples cannot drift apart.
UART_TEXT = {9600: b"Hello sniff 9600\r\n", 115200: b"UART at 115200 baud, jittery edges.\r\n",
             1000000: b"Fast 1 Mbaud line\r\n", 38400: b"generic 38400\r\n", 57600: b"glitch test\r\n"}
FRAMING_TEXT, FRAMING_INDEX = b"Framing: X marks it", 9  # byte 9 ('X') gets a low stop bit
I2C_100K = [("write", 0x48, [0x01, 0x55], []), ("write", 0x3C, [], ["NACK on address"])]
I2C_400K = [("write", 0x50, [0x00, 0x10], []), ("read", 0x50, [0xDE, 0xAD, 0xBE], [])]
SPI_FRAMES = [([0x9F, 0x00, 0xA5, 0x5A], [0xFF, 0xEF, 0x40, 0x18]), ([0x03, 0x00, 0x10], [0x00, 0x12, 0x34])]
MIXED_TEXT = b"mixed bus file\r\n"


class Wave:
    """One channel being drawn: a start level and a list of (time, level) changes."""

    def __init__(self, level=1):
        self.init, self.events = level, []

    def set(self, t, level):
        self.events.append((t, level))


def uart(text, baud, rng, jitter=0.03, bad_stop=None, glitch_after=None, lead=20):
    """8N1 frames, LSB first, Gaussian edge jitter (sigma = jitter x bit), random idle gaps."""
    w, bit, t = Wave(1), 1.0 / baud, lead / baud
    for i, byte in enumerate(text):
        bits = [0] + [(byte >> k) & 1 for k in range(8)] + [0 if i == bad_stop else 1]
        for b in bits:
            w.set(t + rng.gauss(0, jitter * bit), b)
            t += bit
        if i == bad_stop:
            w.set(t + rng.gauss(0, jitter * bit), 1)  # line recovers after the broken stop bit
            t += 2 * bit
        if i == glitch_after:
            w.set(t + 2 * bit, 0)  # a 1/10-bit spike on the idle line
            w.set(t + 2.1 * bit, 1)
            t += 5 * bit
        t += rng.choice([0, 0, 1, 2.5, 3.7]) * bit  # real senders leave uneven idle gaps
    return w, t + 20 * bit


def i2c(transfers, rate, t=20e-6):
    """Open-drain I2C drawn bit by bit: SDA changes mid-way through SCL low."""
    scl, sda, h = Wave(1), Wave(1), 0.5 / rate
    for n, (rw, addr, data, errors) in enumerate(transfers):
        repeated = n > 0 and transfers[n - 1][0] == "write" and rw == "read"
        if repeated:  # repeated START: release SDA, raise SCL, then pull SDA low while SCL is high
            sda.set(t + h / 2, 1), scl.set(t + h, 1), sda.set(t + 1.5 * h, 0), scl.set(t + 2 * h, 0)
            t += 2 * h
        else:
            sda.set(t, 0), scl.set(t + h / 2, 0)
            t += h / 2
        nack_addr = bool(errors)
        frames = [((addr << 1) | (rw == "read"), int(nack_addr))]
        frames += [(b, int(rw == "read" and k == len(data) - 1)) for k, b in enumerate(data)]
        for value, ack in frames:
            for bit in [(value >> (7 - k)) & 1 for k in range(8)] + [ack]:
                sda.set(t + h / 2, bit), scl.set(t + h, 1), scl.set(t + 2 * h, 0)
                t += 2 * h
        ends = n == len(transfers) - 1 or transfers[n + 1][0] != "read" or rw == "read"
        if ends:  # STOP: SDA low, SCL high, then SDA rises while SCL is high
            sda.set(t + h / 2, 0), scl.set(t + h, 1), sda.set(t + 1.5 * h, 1)
            t += 1.5 * h + 40 * h
    return scl, sda, t + 20 * h


def spi(frames, freq, mode, t=2e-6):
    """SPI master + slave, MSB first, CS low around each frame."""
    cpol, cpha, h = mode >> 1, mode & 1, 0.5 / freq
    sck, mosi, miso, cs = Wave(cpol), Wave(0), Wave(0), Wave(1)
    for out_bytes, in_bytes in frames:
        cs.set(t, 0)
        bits = [[(b >> (7 - k)) & 1 for b in pair for k in range(8)] for pair in (out_bytes, in_bytes)]
        bits = list(zip(*bits))
        if cpha == 0:  # first bit must be on the wire before the first (sampling) edge
            mosi.set(t, bits[0][0]), miso.set(t, bits[0][1])
        t += h
        for k, (o, i) in enumerate(bits):
            sck.set(t, 1 - cpol)  # leading edge
            if cpha == 1:
                mosi.set(t, o), miso.set(t, i)
            t += h
            sck.set(t, cpol)  # trailing edge
            if cpha == 0 and k + 1 < len(bits):
                mosi.set(t, bits[k + 1][0]), miso.set(t, bits[k + 1][1])
            t += h
        cs.set(t + h, 1)
        t += 30 * h
    return [cs, sck, mosi, miso], t + 10 * h


def steady(freq, duty, end, start=0.0):
    """A free-running clock or PWM line: high for duty x period, repeating until the capture ends."""
    w, t, period = Wave(0), start, 1.0 / freq
    while t + duty * period < end:
        w.set(t + 1e-9, 1), w.set(t + duty * period, 0)
        t += period
    return w


def rasterise(waves, rate, end):
    """Snap every change to the sample grid; returns starting levels and {sample index: levels}."""
    changes = {}
    for c, w in enumerate(waves):
        for t, level in sorted(w.events, key=lambda e: e[0]):
            changes.setdefault(max(1, round(t * rate)), []).append((c, level))
    levels, rows = [w.init for w in waves], {0: [w.init for w in waves]}
    for idx in sorted(changes):
        for c, level in changes[idx]:
            levels[c] = level
        rows[idx] = list(levels)
    return rows, round(end * rate)


def rate_text(rate):
    for div, unit in ((1e6, "MHz"), (1e3, "kHz"), (1, "Hz")):
        if rate >= div:
            return f"{rate / div:g} {unit}"


def write_dsview(name, names, waves, rate, end, note, comma_decimal=False):
    rows, count = rasterise(waves, rate, end)
    with open(os.path.join(OUT, name), "w", newline="\n") as fh:
        fh.write("; CSV, SYNTHETIC test capture in DSView export format, made by tests/make_samples_test.py\n")
        fh.write(f"; synthetic: {note}\n; Channels ({len(names)}/16)\n; Sample rate: {rate_text(rate)}\n")
        fh.write(f"; Sample count: {count} Samples\nTime(s), " + ", ".join(names) + "\n")
        for idx, levels in rows.items():
            t = f"{idx / rate:0.15g}"
            fh.write((t.replace(".", ",") if comma_decimal else t) + "," + ",".join(map(str, levels)) + "\n")
        fh.write(f"{count / rate:0.15g}," + ",".join(map(str, rows[max(rows)])) + "\n")


def write_generic(name, waves, rate, end, note):
    rows, count = rasterise(waves, rate, end)
    with open(os.path.join(OUT, name), "w", newline="\n") as fh:
        fh.write(f"# SYNTHETIC test capture (generic format, every sample), made by tests/make_samples_test.py: {note}\n")
        fh.write("time," + ",".join(f"ch{i}" for i in range(len(waves))) + "\n")
        levels = rows[0]
        for idx in range(count + 1):
            levels = rows.get(idx, levels)
            fh.write(f"{idx / rate:.9f}," + ",".join(map(str, levels)) + "\n")


def main():
    os.makedirs(OUT, exist_ok=True)
    rng = random.Random(2026)
    for baud, rate in ((9600, 480e3), (115200, 2.5e6), (1000000, 20e6)):
        w, end = uart(UART_TEXT[baud], baud, rng)
        write_dsview(f"uart_{baud}.csv", ["TX"], [w], rate, end, f"UART {baud} 8N1, 3% edge jitter")
    w, end = uart(FRAMING_TEXT, 115200, rng, bad_stop=FRAMING_INDEX)
    write_dsview("uart_115200_framing.csv", ["0"], [w], 2.5e6, end, "UART 115200, byte 9 has a low stop bit")
    w, end = uart(UART_TEXT[57600], 57600, rng, glitch_after=4)
    write_dsview("uart_57600_glitch.csv", ["RX"], [w], 2.88e6, end, "UART 57600, one 1/10-bit spike")
    w, end = uart(UART_TEXT[38400], 38400, rng)
    write_generic("generic_uart_38400.csv", [w], 768e3, end, "UART 38400 8N1")
    w, end = uart(UART_TEXT[9600], 9600, rng)
    write_dsview("uart_9600_comma_locale.csv", ["TX"], [w], 480e3, end, "old DSView comma decimal", True)
    scl, sda, end = i2c(I2C_100K, 100e3)
    write_dsview("i2c_100k.csv", ["SDA", "SCL"], [sda, scl], 10e6, end, "I2C 100 kHz, write 0x48 then NACKed probe 0x3C")
    scl, sda, end = i2c(I2C_400K, 400e3)
    write_dsview("i2c_400k.csv", ["SCL", "SDA"], [scl, sda], 20e6, end, "I2C 400 kHz, write, repeated START, read")
    waves, end = spi(SPI_FRAMES, 1e6, 0)
    write_dsview("spi_mode0.csv", ["SCK", "MISO", "MOSI", "CS"], [waves[1], waves[3], waves[2], waves[0]],
                 25e6, end, "SPI mode 0, 1 MHz, two frames")
    waves, end = spi(SPI_FRAMES, 2e6, 3)
    write_dsview("spi_mode3.csv", ["0", "1", "2", "3"], waves, 50e6, end, "SPI mode 3, 2 MHz, default channel names")
    waves, end = spi(SPI_FRAMES, 1e6, 0)
    write_generic("generic_spi_mode0_nocs.csv", waves[1:3], 10e6, end, "SPI mode 0, 1 MHz, clock + MOSI only, no CS")
    u, uend = uart(MIXED_TEXT, 115200, rng)
    scl, sda, iend = i2c(I2C_100K, 100e3)
    write_dsview("mixed_uart_i2c.csv", ["0", "1", "2"], [scl, u, sda], 10e6, max(uend, iend), "UART + I2C together")
    # An unlabelled header: every kind of line at once, in shuffled order. The clock and both PWM
    # lines run at exact fractions of the SPI clock, the hardest case (their edges line up with it).
    u, _ = uart(MIXED_TEXT, 115200, rng)
    scl, sda, _ = i2c(I2C_100K, 100e3)
    waves, _ = spi(SPI_FRAMES, 1e6, 0)
    end = 0.1
    pins = [steady(25e3, 0.3, end), sda, waves[2], Wave(1), u, steady(125e3, 0.5, end), waves[0], scl,
            steady(50, 0.075, end, 1e-3), waves[1], waves[3]]
    write_dsview("mystery_header.csv", [str(i) for i in range(len(pins))], pins, 10e6, end,
                 "11 unlabelled pins: fan PWM, SDA, MOSI, idle, UART, clock, CS, SCL, servo, SCK, MISO")
    write_dsview("clock_coarse.csv", ["0"], [steady(1.3e6, 0.5, 2e-3)], 10e6, 2e-3,
                 "1.3 MHz clock sampled only 7.7x too fast, so its gaps wobble by one sample")
    bad = {"bad_empty.csv": "", "bad_header_only.csv": "Time(s), 0, 1\n",
           "bad_value.csv": "time,ch0\n0,1\n1e-6,0\n2e-6,maybe\n",
           "bad_time.csv": "time,ch0\n0,1\n2e-6,0\n1e-6,1\n",
           "idle_constant.csv": "; synthetic: two lines that never change\nTime(s), 0, 1\n0,1,0\n0.001,1,0\n"}
    for name, text in bad.items():
        with open(os.path.join(OUT, name), "w", newline="\n") as fh:
            fh.write(text)
    print(f"wrote synthetic samples to {OUT}")


if __name__ == "__main__":
    main()
