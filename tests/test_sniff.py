"""unittest suite for sniff.py. Run from the project folder:

    py -m unittest discover -s tests -v          (Windows)
    python3 -m unittest discover -s tests -v     (Linux / macOS)

setUpClass regenerates the SYNTHETIC samples first, so the tests always match the generator.
"""
import contextlib
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]
import make_samples_test as ms  # noqa: E402
import sniff  # noqa: E402


def run(name):
    """Analyse one sample file and return sniff's result dict."""
    path = os.path.join(ms.OUT, name)
    capture = sniff.load_csv(path)
    capture["file"] = path
    return sniff.analyse(capture)


def cli(*args):
    return subprocess.run([sys.executable, os.path.join(ROOT, "sniff.py"), *args],
                          capture_output=True, text=True, cwd=ROOT)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with contextlib.redirect_stdout(io.StringIO()):
            ms.main()

    def only_bus(self, res, protocol):
        self.assertEqual([b["protocol"] for b in res["buses"]], [protocol], res["buses"])
        return res["buses"][0]

    def assertRate(self, measured, true):
        self.assertLessEqual(abs(measured - true) / true, 0.02, f"{measured} vs {true}")


class UartTests(Base):
    def check_clean(self, name, baud, text):
        bus = self.only_bus(run(name), "UART")
        self.assertEqual(bus["baud"], baud)
        self.assertRate(bus["rate_hz"], baud)
        self.assertEqual(bytes(f["byte"] for f in bus["frames"]), text)
        self.assertTrue(all(f["ok"] for f in bus["frames"]), "no framing errors expected")
        self.assertEqual(bus["glitches"], [])
        return bus

    def test_9600(self):
        self.check_clean("uart_9600.csv", 9600, ms.UART_TEXT[9600])

    def test_115200(self):
        self.check_clean("uart_115200.csv", 115200, ms.UART_TEXT[115200])

    def test_1000000(self):
        self.check_clean("uart_1000000.csv", 1000000, ms.UART_TEXT[1000000])

    def test_generic_format_every_sample(self):
        self.check_clean("generic_uart_38400.csv", 38400, ms.UART_TEXT[38400])

    def test_comma_decimal_locale_repaired(self):
        self.check_clean("uart_9600_comma_locale.csv", 9600, ms.UART_TEXT[9600])
        self.assertTrue(run("uart_9600_comma_locale.csv")["warnings"])

    def test_framing_error_flagged_at_right_byte(self):
        bus = self.only_bus(run("uart_115200_framing.csv"), "UART")
        self.assertEqual(bus["baud"], 115200)
        self.assertEqual(bytes(f["byte"] for f in bus["frames"]), ms.FRAMING_TEXT)
        bad = [i for i, f in enumerate(bus["frames"]) if not f["ok"]]
        self.assertEqual(bad, [ms.FRAMING_INDEX])

    def test_glitch_flagged_and_removed(self):
        bus = self.only_bus(run("uart_57600_glitch.csv"), "UART")
        self.assertEqual(bus["baud"], 57600)
        self.assertEqual(bytes(f["byte"] for f in bus["frames"]), ms.UART_TEXT[57600])
        self.assertEqual(len(bus["glitches"]), 1)
        self.assertAlmostEqual(bus["glitches"][0]["width"] * 57600, 0.1, delta=0.03)


class I2cTests(Base):
    def check(self, name, rate, expected):
        bus = self.only_bus(run(name), "I2C")
        self.assertEqual(bus["lines"], {"scl": "SCL", "sda": "SDA"})
        self.assertRate(bus["rate_hz"], rate)
        got = [(x["rw"], int(x["address"], 16), x["bytes"], [e["error"] for e in x["errors"]])
               for x in bus["transfers"]]
        self.assertEqual(got, expected)

    def test_100k_write_and_nack(self):
        self.check("i2c_100k.csv", 100e3, ms.I2C_100K)

    def test_400k_repeated_start_read_has_no_false_nack(self):
        self.check("i2c_400k.csv", 400e3, ms.I2C_400K)


class SpiTests(Base):
    def frames(self, bus, line):
        return [f["data"][line] for f in bus["frames"]]

    def test_mode0_with_cs(self):
        bus = self.only_bus(run("spi_mode0.csv"), "SPI")
        self.assertEqual((bus["mode"], bus["lines"]["sck"], bus["lines"]["cs"]), (0, "SCK", "CS"))
        self.assertRate(bus["rate_hz"], 1e6)
        self.assertEqual(self.frames(bus, "MOSI"), [m for m, _ in ms.SPI_FRAMES])
        self.assertEqual(self.frames(bus, "MISO"), [s for _, s in ms.SPI_FRAMES])
        self.assertEqual([e for f in bus["frames"] for e in f["errors"]], [])

    def test_mode3_default_channel_names(self):
        bus = self.only_bus(run("spi_mode3.csv"), "SPI")
        self.assertEqual((bus["mode"], bus["lines"]["sck"], bus["lines"]["cs"]), (3, "1", "0"))
        self.assertRate(bus["rate_hz"], 2e6)
        self.assertEqual(self.frames(bus, "2"), [m for m, _ in ms.SPI_FRAMES])
        self.assertEqual(self.frames(bus, "3"), [s for _, s in ms.SPI_FRAMES])

    def test_mode0_without_cs_generic_format(self):
        bus = self.only_bus(run("generic_spi_mode0_nocs.csv"), "SPI")
        self.assertEqual((bus["mode"], bus["lines"]["cs"]), (0, None))
        self.assertRate(bus["rate_hz"], 1e6)
        self.assertEqual(self.frames(bus, "ch1"), [m for m, _ in ms.SPI_FRAMES])


class MixedAndCliTests(Base):
    def test_two_buses_in_one_file(self):
        res = run("mixed_uart_i2c.csv")
        kinds = {b["protocol"]: b for b in res["buses"]}
        self.assertEqual(set(kinds), {"I2C", "UART"})
        self.assertEqual(kinds["I2C"]["lines"], {"scl": "0", "sda": "2"})
        self.assertEqual(bytes(f["byte"] for f in kinds["UART"]["frames"]), ms.MIXED_TEXT)
        self.assertEqual(kinds["UART"]["baud"], 115200)

    def test_bad_inputs_exit_2_without_traceback(self):
        for name in ("bad_empty.csv", "bad_header_only.csv", "bad_value.csv", "bad_time.csv", "missing.csv"):
            with self.subTest(name=name):
                p = cli(os.path.join("samples", name))
                self.assertEqual(p.returncode, 2)
                self.assertNotIn("Traceback", p.stderr)
                self.assertEqual(len(p.stderr.strip().splitlines()), 1, p.stderr)

    def test_idle_lines_exit_1(self):
        p = cli(os.path.join("samples", "idle_constant.csv"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("No UART, I2C, SPI, clock or PWM", p.stdout)

    def test_json_output(self):
        p = cli("--json", os.path.join("samples", "i2c_100k.csv"))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout)["buses"][0]["protocol"], "I2C")

    def test_human_output_mentions_errors(self):
        self.assertIn("framing error", cli(os.path.join("samples", "uart_115200_framing.csv")).stdout)
        self.assertIn("NACK on address", cli(os.path.join("samples", "i2c_100k.csv")).stdout)
        self.assertIn("GLITCH", cli(os.path.join("samples", "uart_57600_glitch.csv")).stdout)


class PinoutTests(Base):
    """Free-running clocks and PWM beside real buses: each pin must get the right role."""

    def test_mystery_header_every_pin_labelled(self):
        res = run("mystery_header.csv")
        roles = {}
        for bus in res["buses"]:
            for role, names in bus["lines"].items():
                for name in ([names] if isinstance(names, str) else names or []):
                    roles[name] = (bus["protocol"], role)
        self.assertEqual(roles, {"0": ("PWM", "line"), "1": ("I2C", "sda"), "2": ("SPI", "data"),
                                 "4": ("UART", "rx_tx"), "5": ("CLOCK", "line"), "6": ("SPI", "cs"),
                                 "7": ("I2C", "scl"), "8": ("PWM", "line"), "9": ("SPI", "sck"),
                                 "10": ("SPI", "data")})
        self.assertEqual([x["line"] for x in res["other_lines"]], ["3"])  # the idle pin
        by = {b["lines"].get("line"): b for b in res["buses"]}
        self.assertRate(by["5"]["rate_hz"], 125e3)
        self.assertAlmostEqual(by["5"]["duty"], 0.5, delta=0.02)
        self.assertRate(by["0"]["rate_hz"], 25e3)
        self.assertAlmostEqual(by["0"]["duty"], 0.3, delta=0.02)
        self.assertRate(by["8"]["rate_hz"], 50)
        self.assertAlmostEqual(by["8"]["high_s"], 1.5e-3, delta=2e-5)  # a 1.5 ms servo pulse
        spi = next(b for b in res["buses"] if b["protocol"] == "SPI")
        self.assertEqual(spi["mode"], 0)
        self.assertEqual(spi["frames"][0]["data"]["2"], ms.SPI_FRAMES[0][0])  # MOSI bytes survive
        uart = next(b for b in res["buses"] if b["protocol"] == "UART")
        self.assertEqual(bytes(f["byte"] for f in uart["frames"]), ms.MIXED_TEXT)

    def test_coarsely_sampled_clock(self):
        bus = self.only_bus(run("clock_coarse.csv"), "CLOCK")
        self.assertRate(bus["rate_hz"], 1.3e6)

    def test_bus_clocks_are_not_called_free_clocks(self):
        for name in ("spi_mode0.csv", "spi_mode3.csv", "generic_spi_mode0_nocs.csv", "i2c_400k.csv"):
            self.assertNotIn("CLOCK", [b["protocol"] for b in run(name)["buses"]], name)


class RealCaptureTests(unittest.TestCase):
    """A real DSLogic U3Pro32 recording of a Raspberry Pi 5 (10 MHz, 1 s), made on 21 Dec 2026.

    The Pi looped: an I2C write to 0x48 (nothing there, so a real NACK) and an SPI transfer of
    9F 00 A5 5A at 1 MHz, mode 0. Channels were clipped on in no planned order."""

    def test_real_pi_capture(self):
        res = sniff.analyse(dict(sniff.load_csv(os.path.join(ROOT, "samples", "real", "real_pi_i2c_spi.csv")), file="real"))
        by = {b["protocol"]: b for b in res["buses"]}
        self.assertEqual(sorted(by), ["I2C", "SPI"])
        self.assertEqual(by["I2C"]["lines"], {"scl": "0", "sda": "3"})
        self.assertEqual([(t["address"], t["errors"][0]["error"]) for t in by["I2C"]["transfers"]],
                         [("0x48", "NACK on address")] * 13)
        self.assertEqual(by["SPI"]["lines"], {"sck": "6", "data": ["7"], "cs": "5"})
        self.assertEqual(by["SPI"]["mode"], 0)
        self.assertEqual({bytes(f["data"]["7"]) for f in by["SPI"]["frames"]}, {bytes([0x9F, 0x00, 0xA5, 0x5A])})

    def test_real_pi_capture_with_uart(self):
        """Second recording, the UART lead now on TX (pin 8): all three buses at once."""
        res = sniff.analyse(dict(sniff.load_csv(os.path.join(ROOT, "samples", "real", "real_pi_uart_i2c_spi.csv")),
                                 file="real"))
        by = {b["protocol"]: b for b in res["buses"]}
        self.assertEqual(sorted(by), ["I2C", "SPI", "UART"])
        self.assertEqual(by["UART"]["lines"], {"rx_tx": "1"})
        self.assertEqual(by["UART"]["baud"], 115200)
        text = bytes(f["byte"] for f in by["UART"]["frames"])
        self.assertEqual(text, b"Hello sniff\r\n" * 13)
        self.assertTrue(all(f["ok"] for f in by["UART"]["frames"]))
        self.assertEqual(by["SPI"]["lines"], {"sck": "6", "data": ["7"], "cs": "5"})
        self.assertEqual(by["I2C"]["lines"], {"scl": "0", "sda": "3"})


class LoaderTests(unittest.TestCase):
    def load(self, text, encoding="utf-8"):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.csv")
            with open(path, "w", encoding=encoding, newline="") as fh:
                fh.write(text)
            return sniff.load_csv(path)

    def test_headerless_bom_crlf_true_false(self):
        cap = self.load("\ufeff0,true,0\r\n1e-6,false,1\r\n2e-6,true,1\r\n")
        a, b = cap["lines"]
        self.assertEqual((a.name, a.init, a.t, a.v), ("ch0", 1, [1e-6, 2e-6], [0, 1]))
        self.assertEqual((b.init, b.t), (0, [1e-6]))

    def test_dsview_units_and_sample_count_extend_capture(self):
        cap = self.load("; Sample rate: 10 MHz\n; Sample count: 1 M Samples\nTime(s), 0\n0,1\n1e-6,0\n")
        self.assertEqual(cap["sample_rate"], 10e6)
        self.assertAlmostEqual(cap["end"], 0.1)

    def test_wrong_column_count_is_a_clear_error(self):
        with self.assertRaisesRegex(ValueError, "line 3"):
            self.load("time,a,b\n0,1,1\n1e-6,1\n")

    def test_duplicate_names_made_unique(self):
        names = [x.name for x in self.load("time,A,A\n0,1,0\n")["lines"]]
        self.assertEqual(len(set(names)), 2)


class EstimatorTests(unittest.TestCase):
    def test_period_robust_to_jitter_gaps_and_a_glitch(self):
        rng, t, times = random.Random(1), 0.0, []
        for n in [1, 2, 1, 3, 1, 1, 5, 2, 1, 4] * 20 + [40]:  # 40-bit idle gap must be ignored
            t += n * 1e-5 + rng.gauss(0, 3e-7)
            times.append(t)
        times += [t + 1e-5, t + 1.05e-5]  # a 0.5 us spike
        period, fit = sniff.estimate_period(times)
        self.assertAlmostEqual(period, 1e-5, delta=1e-7)
        self.assertGreater(fit, 0.9)

    def test_too_few_edges(self):
        self.assertEqual(sniff.estimate_period([1.0]), (None, 0.0))


class FuzzTests(unittest.TestCase):
    def test_random_files_never_crash(self):
        """Random but well-formed captures and random junk: exit code 0, 1 or 2, never an exception."""
        rng = random.Random(7)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "f.csv")
            for case in range(150):
                ncol, t, rows = rng.randint(1, 4), 0.0, []
                for _ in range(rng.randint(0, 300)):
                    t += rng.choice([0, 1e-7, 1e-6, 1e-5, rng.random() * 1e-4])
                    rows.append(f"{t:.9g}," + ",".join(rng.choice("0011") for _ in range(ncol)))
                if case % 5 == 0:  # sprinkle junk
                    rows.insert(rng.randint(0, len(rows)), rng.choice(["", ";", "x,y", "1,2,3,4,5,6", "nan,1", "\x00"]))
                with open(path, "w") as fh:
                    fh.write("time," + ",".join(f"c{i}" for i in range(ncol)) + "\n" + "\n".join(rows))
                with self.subTest(case=case), contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    self.assertIn(sniff.main([path]), (0, 1, 2))
                    self.assertIn(sniff.main([path, "--json"]), (0, 1, 2))


class LineCountTests(unittest.TestCase):
    def test_counted_lines_within_sprint_limit(self):
        import count_lines_test as count_lines
        total, _ = count_lines.count(ROOT)
        self.assertLessEqual(total, 300)


if __name__ == "__main__":
    unittest.main()
