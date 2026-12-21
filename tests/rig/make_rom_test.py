"""Build the waveform ROM for the FPGA "mystery chip" test rig, and check it with sniff.

The FPGA plays this ROM on 11 header pins, one 11-bit word every 0.25 us (4 MHz), looping
every 20 ms. Each bit of a word is the level of one pin. The waveforms come from the same
generator the unit tests use (tests/make_samples_test.py), so the bytes on the wire are known.

Run from the project folder:   py tests\\rig\\make_rom_test.py
Writes tests/rig/mystery.mem (for Vivado) and tests/rig/expected_from_rom.csv (what an
ideal analyser would record), then runs sniff on that CSV and prints PASS or FAIL.
This is test equipment, not part of the counted program.
"""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(os.path.dirname(HERE)), os.path.dirname(HERE)]
import make_samples_test as ms  # noqa: E402
import sniff  # noqa: E402

TICK_HZ, TICKS = 4_000_000, 80_000  # 0.25 us per ROM word, 20 ms loop
TEXT = b"Mystery chip\r\n"
# Pin number -> what the FPGA really drives there. This is the answer key.
KEY = ["SPI SCK (1 MHz, mode 0)", "PWM 50 Hz, 1.5 ms high (servo style)", "UART 115200 8N1 with one glitch",
       "I2C SDA", "idle high", "SPI MISO", "PWM 25 kHz, 30% duty", "SPI CS", "clock 125 kHz",
       "I2C SCL (100 kHz)", "SPI MOSI"]


def levels(wave):
    """Turn one generator Wave into a list of TICKS levels on the ROM's time grid."""
    out, level = [], wave.init
    changes = {}
    for t, v in sorted(wave.events, key=lambda e: e[0]):
        changes[max(1, round(t * TICK_HZ))] = v
    for i in range(TICKS):
        level = changes.get(i, level)
        out.append(level)
    return out


def build():
    rng = random.Random(21122026)
    uart, _ = ms.uart(TEXT, 115200, rng, glitch_after=4, lead=120)          # starts at about 1 ms
    scl, sda, _ = ms.i2c(ms.I2C_100K, 100e3, t=4e-3)                        # starts at 4 ms
    spi, _ = ms.spi(ms.SPI_FRAMES, 1e6, 0, t=8e-3)                          # starts at 8 ms
    cs, sck, mosi, miso = (levels(w) for w in spi)
    steady = lambda period, high, start=0: [int((i - start) % period < high and i >= start) for i in range(TICKS)]
    pins = [sck, steady(80_000, 6_000, 4_000), levels(uart), levels(sda), [1] * TICKS, miso,
            steady(160, 48), cs, steady(32, 16), levels(scl), mosi]
    for name, p in zip(KEY, pins):  # the loop must close: each pin ends where it starts, except data lines
        assert p[0] == p[-1] or "MOSI" in name or "MISO" in name or "PWM" in name or "clock" in name, name
    return pins


def main():
    pins = build()
    with open(os.path.join(HERE, "mystery.mem"), "w", newline="\n") as fh:
        for i in range(TICKS):
            fh.write(f"{sum(p[i] << n for n, p in enumerate(pins)):03x}\n")
    # Five loops of the ROM as a DSView-style CSV: what the pins should look like.
    path, last = os.path.join(HERE, "expected_from_rom.csv"), None
    with open(path, "w", newline="\n") as fh:
        fh.write("; CSV, SYNTHETIC: the FPGA rig's ROM played five times, made by tests/rig/make_rom_test.py\n")
        fh.write(f"; Sample rate: 4 MHz\n; Sample count: {5 * TICKS} Samples\nTime(s), " +
                 ", ".join(str(n) for n in range(len(pins))) + "\n")
        for k in range(5 * TICKS):
            row = [p[k % TICKS] for p in pins]
            if row != last:
                fh.write(f"{k / TICK_HZ:0.9g}," + ",".join(map(str, row)) + "\n")
                last = row
    res = sniff.analyse(dict(sniff.load_csv(path), file=path))
    found = {}
    for bus in res["buses"]:
        for role, names in bus["lines"].items():
            for name in ([names] if isinstance(names, str) else names or []):
                found[int(name)] = f"{bus['protocol']} {role}"
    want = {0: "SPI sck", 1: "PWM line", 2: "UART rx_tx", 3: "I2C sda", 5: "SPI data", 6: "PWM line",
            7: "SPI cs", 8: "CLOCK line", 9: "I2C scl", 10: "SPI data"}
    uart = next((b for b in res["buses"] if b["protocol"] == "UART"), None)
    text_ok = uart is not None and bytes(f["byte"] for f in uart["frames"]) == TEXT * 5
    for n, truth in enumerate(KEY):
        print(f"  pin {n:2}: drives {truth:38} sniff says: {found.get(n, 'not part of a known bus')}")
    ok = found == want and text_ok
    print("PASS: sniff labels every ROM pin correctly and reads the UART text" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
