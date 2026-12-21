"""sniff - point it at a logic-analyser CSV and it tells you what bus is on the wires.

Reads a DSView/DSLogic CSV export (or a plain time,ch0,ch1,... CSV), works out each
line's bit period from its edges, decides which lines form a UART, I2C or SPI bus,
decodes the bytes and flags framing errors, I2C NACKs and glitches. No configuration.

Usage:  py sniff.py capture.csv [--json]
Exit codes: 0 = decoded at least one bus, 1 = nothing recognised, 2 = bad input.
Python standard library only.
"""
import argparse
import json
import math
import re
import statistics
import sys
from bisect import bisect_right

BAUDS = [300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 38400, 57600, 76800, 115200,
         230400, 250000, 460800, 500000, 921600, 1000000, 2000000]
LEVELS = {"0": 0, "1": 1, "false": 0, "true": 1, "low": 0, "high": 1}
UNITS = {"": 1, "k": 1e3, "m": 1e6, "g": 1e9}


class Line:
    """One logic channel: its starting level plus every (time, new level) change."""

    def __init__(self, name, level):
        self.name, self.init, self.t, self.v = name, level, [], []
        self.unit, self.fit, self.glitches = None, 0.0, []

    def add(self, t, level):
        # Only real changes are edges; DSView's "original data" export repeats levels.
        if level != (self.v[-1] if self.v else self.init):
            self.t.append(t)
            self.v.append(level)

    def at(self, t):
        """Level of the line at time t (an edge exactly at t already counts)."""
        i = bisect_right(self.t, t)
        return self.v[i - 1] if i else self.init

    def rising(self):
        return [t for t, v in zip(self.t, self.v) if v]


def load_csv(path):
    """Parse a DSView export or a generic CSV into Line objects.

    Rows are treated as "levels hold until the next row", so both DSView's default
    change-only export and full every-sample exports work. Raises ValueError with a
    human message for anything malformed.
    """
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        rows = fh.read().splitlines()
    meta, lines, warnings, last_t, ncol, first = {}, None, [], -math.inf, 0, True
    for num, raw in enumerate(rows, 1):
        row = raw.strip()
        if not row or row[0] in ";#":
            # DSView puts sample rate and sample count in ';' comment lines.
            key = re.match(r"[;#]\s*Sample (rate|count)\s*:(.*)", row, re.I)
            m = re.search(r"([\d.]+)\s*([kKmMgG]?)", key.group(2)) if key else None  # "25 MHz", "2 M Samples"
            if m:
                meta[key.group(1).lower()] = float(m.group(1)) * UNITS[m.group(2).lower()]
            continue
        cells = [c.strip() for c in row.split(",")]
        if lines is None and not _is_number(cells[0]):
            names = [re.sub(r"\s*\(.*\)$", "", c) or f"ch{i}" for i, c in enumerate(cells[1:])]
            names = [n if names.index(n) == i else f"{n}_{i}" for i, n in enumerate(names)]  # keep names unique
            ncol, lines = len(cells), [Line(n, 0) for n in names]
            continue
        if lines is None:  # header-less file: first column is time
            ncol, lines = len(cells), [Line(f"ch{i}", 0) for i in range(len(cells) - 1)]
        if len(cells) == ncol + 1 and _is_number(cells[0] + "." + cells[1]):
            # Old DSView on comma-decimal locales wrote "1,2e-06": glue the time back together.
            cells = [cells[0] + "." + cells[1]] + cells[2:]
            if not warnings:
                warnings.append("comma used as decimal point in the time column; repaired")
        if len(cells) != ncol or ncol < 2:
            raise ValueError(f"line {num}: expected {ncol} columns, found {len(cells)}")
        if not _is_number(cells[0]) or float(cells[0]) < last_t:
            raise ValueError(f"line {num}: time '{cells[0]}' is not a number that keeps increasing")
        last_t = float(cells[0])
        for line, cell in zip(lines, cells[1:]):
            if cell.lower() not in LEVELS:
                raise ValueError(f"line {num}: channel '{line.name}' has '{cell}', expected 0 or 1")
            if first:
                line.init = LEVELS[cell.lower()]  # first row gives the starting levels, not edges
            line.add(last_t, LEVELS[cell.lower()])
        first = False
    if not lines or last_t == -math.inf:
        raise ValueError("no data rows found (is this a logic-analyser CSV export?)")
    # The lines may stay idle after the last row, so trust DSView's sample count when it is given.
    end = max(last_t, meta["count"] / meta["rate"]) if meta.get("rate") and meta.get("count") else last_t
    return {"lines": lines, "end": end, "sample_rate": meta.get("rate"), "warnings": warnings}


def _is_number(text):
    # A plain finite decimal such as 12, -0.5 or 1.2e-06 (no "inf", "nan" or hex forms).
    return bool(re.fullmatch(r"[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", text))


def estimate_period(times):
    """Robust "GCD of noisy intervals": the time unit every edge gap is a multiple of.

    Returns (period, share of gaps that fit). Glitch-sized gaps are dropped first, the
    shortest cluster gives a first guess, then period = sum(gaps) / sum(whole multiples),
    a least-squares fit that averages jitter out instead of trusting one edge.
    """
    gaps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
    if len(gaps) < 2:
        return None, 0.0
    gaps = [g for g in gaps if g >= gaps[len(gaps) // 10] / 3]
    period = statistics.median([g for g in gaps if g <= 1.5 * gaps[0]])
    for _ in range(2):  # second pass refits against the improved period
        fitted = [(g, round(g / period)) for g in gaps
                  if 1 <= round(g / period) <= 12 and abs(g - round(g / period) * period) <= 0.25 * period]
        if fitted:
            period = sum(g for g, _ in fitted) / sum(n for _, n in fitted)
    return period, len(fitted) / len(gaps)


def find_glitches(line):
    """Remove pulses shorter than a third of the line's own bit period; keep a record."""
    keep, i, limit = [], 0, line.unit / 3
    while i < len(line.t):
        if i + 1 < len(line.t) and line.t[i + 1] - line.t[i] < limit:
            line.glitches.append({"time": line.t[i], "width": line.t[i + 1] - line.t[i]})
            i += 2  # dropping both edges of the pulse leaves the level history consistent
            continue
        keep.append(i)
        i += 1
    line.t, line.v = [line.t[k] for k in keep], [line.v[k] for k in keep]


def decode_uart(line, period):
    """8N1: wait for a falling edge, sample each bit in its middle, LSB first."""
    frames, ready = [], -math.inf
    for t, v in zip(line.t, line.v):
        if v or t < ready or line.at(t + period / 2):
            continue  # not a start bit (or still inside the previous frame)
        bits = [line.at(t + (1.5 + k) * period) for k in range(8)]
        ok = line.at(t + 9.5 * period) == 1  # stop bit must be high
        frames.append({"time": t, "byte": sum(b << k for k, b in enumerate(bits)), "ok": ok})
        ready = t + 9.5 * period
    return frames


def decode_i2c(scl, sda):
    """Walk SDA edges and SCL rising edges in time order; SDA moving while SCL is high
    is START (falling) or STOP (rising). Returns transfers and a fit score."""
    events = sorted([(t, 1, v) for t, v in zip(sda.t, sda.v)] + [(t, 0, 1) for t in scl.rising()])
    transfers, bits, start, good, odd, stops = [], None, None, 0, 0, 0
    for t, is_sda, v in events:
        if not is_sda:
            if bits is not None:
                bits.append(sda.at(t))
            continue
        if not scl.at(t):
            continue  # normal data change while the clock is low
        if bits is not None:  # STOP or repeated START ends a transfer
            bits = bits[:-1]  # drop the SCL rise that lifts the clock for the STOP / repeated START
            fits = len(bits) > 0 and len(bits) % 9 == 0  # whole bytes, each with its ACK bit
            transfers.append(_i2c_transfer(start, bits))
        else:
            fits = v == 0  # from idle, only a START makes sense
        good, odd, stops = good + fits, odd + (not fits), stops + v
        bits, start = ([], t) if v == 0 else (None, None)
    score = good / max(1, good + odd) * (1 if stops else 0.8)
    return [x for x in transfers if x], score


def msb_bytes(bits):
    """Pack bits into bytes, most significant bit first (I2C and SPI order); a partial byte is dropped."""
    return [sum(b << (7 - k) for k, b in enumerate(bits[i:i + 8])) for i in range(0, len(bits) - 7, 8)]


def _i2c_transfer(start, bits):
    """Turn bits after a START into address, direction, data bytes and ACK/NACK flags."""
    groups = [bits[i:i + 9] for i in range(0, len(bits) - 8, 9)]
    if not groups:
        return None
    vals = msb_bytes([b for g in groups for b in g[:8]])  # the 9th bit of each group is ACK/NACK
    read, errors = vals[0] & 1, []
    for i, g in enumerate(groups):
        # A read's last byte is NACKed by the master on purpose; that is not an error.
        if g[8] and not (read and i == len(groups) - 1 and i > 0):
            errors.append({"time": start, "error": "NACK on " + ("address" if i == 0 else f"byte {i}")})
    return {"time": start, "address": f"0x{vals[0] >> 1:02X}", "rw": "read" if read else "write",
            "bytes": vals[1:], "errors": errors}


def spi_alignment(clock, data, half):
    """Share of a data line's in-burst edges that land on one clock-edge type.

    SPI data changes on one clock edge and is sampled on the other, so a real data line
    lines up with one edge type. Returns (score, data-change edge is rising)."""
    near, inside = [0, 0], 0  # near = edges landing on [falling, rising] clock edges
    for t in data.t:
        i = bisect_right(clock.t, t)
        if 0 < i < len(clock.t) and t - clock.t[i - 1] < 2 * half and clock.t[i] - t < 2 * half:
            inside += 1
            j = min((i - 1, i), key=lambda k: abs(clock.t[k] - t))
            if abs(clock.t[j] - t) <= 0.3 * half:
                near[clock.v[j]] += 1
    return (max(near) / inside, near[1] >= near[0]) if inside >= 4 else (0.0, True)


def decode_spi(clock, data, cs, half, sample_rising):
    """Read each data line on the sampling edge, MSB first, one frame per CS-low window
    (or per burst of clock edges when there is no CS line)."""
    if cs:
        lows = [t for t, v in zip(cs.t, cs.v) if not v]
        windows = [(t, next((u for u, v in zip(cs.t, cs.v) if v and u > t), math.inf)) for t in lows]
    else:
        windows, first = [], clock.t[0]
        for a, b in zip(clock.t, clock.t[1:] + [math.inf]):
            if b - a > 16 * half:  # a gap of 8 clock periods ends a burst
                windows.append((first - half, a + half))
                first = b
    frames = []
    for lo, hi in windows:
        edges = [t for t, v in zip(clock.t, clock.v) if lo <= t <= hi and v == sample_rising]
        frames.append({"time": lo, "bits": len(edges),
                       "data": {d.name: msb_bytes([d.at(t) for t in edges]) for d in data},
                       "errors": [] if len(edges) % 8 == 0 else [f"{len(edges)} bits is not whole bytes"]})
    return frames


def try_spi(clock, active, lines, used):
    """One SPI attempt with `clock` as SCK: find data lines, chip select and mode.

    Returns (entry, claimed line names); claimed is empty when it is not SPI."""
    period = estimate_period(clock.rising())[0]
    if not period:
        return None, set()
    half = period / 2
    fits = [(d, *spi_alignment(clock, d, half)) for d in active
            if d is not clock and d.name not in used and len(d.t) * 1.5 <= len(clock.t)]
    data = [f for f in fits if f[1] >= 0.7]
    score = statistics.mean(f[1] for f in data) if data else max([f[1] for f in fits], default=0)
    entry = {"protocol": "SPI", "lines": {"sck": clock.name}, "confidence": round(score, 2),
             "reason": f"{score:.0%} of data edges line up with one clock edge type"}
    if not data:
        return (entry if fits else None), set()
    wires = [f[0] for f in data]
    sample_rising, cpol = not data[0][2], clock.init  # data changes on one edge, is sampled on the other
    cpha = int(sample_rising == cpol)  # CPHA=0 means the first edge after idle is the sampling edge

    def low_share(x):  # a real chip-select idles high, is low at every clock edge and has few edges itself
        return sum(1 for t in clock.t if not x.at(t)) / len(clock.t)
    cs = max((x for x in lines if x.name not in used and x is not clock and x not in wires
              and x.init and 2 <= len(x.t) < len(clock.t) / 4), key=low_share, default=None)
    cs = cs if cs and low_share(cs) >= 0.95 else None
    entry["lines"].update(data=[w.name for w in wires], cs=cs.name if cs else None)
    entry.update(rate_hz=round(1 / period), mode=2 * cpol + cpha, cpol=cpol, cpha=cpha,
                 sampling_edge="rising" if sample_rising else "falling",
                 frames=decode_spi(clock, wires, cs, half, sample_rising))
    if len(wires) > 1:
        entry["reason"] += "; MOSI/MISO cannot be told apart from the wires alone"
    return entry, {x.name for x in [clock, cs] + wires if x}


def periodic(line, end):
    """A line that ticks at one steady rate for the whole capture is a clock or a PWM signal, not a bus.

    Bus clocks stop between messages; a free-running one is still ticking when the capture
    ends (its last rising edge is no more than about one period before the end). Steady means every gap
    between rising edges is within about a third of the others (coarse sampling makes gaps
    wobble by one sample). Duty cycle is high time / period. A clock is a square wave (45-55%
    high). A line that is high over 95% of the time with short dips is left alone: that is how a
    chip select looks when the same SPI message repeats, and SPI needs it (found on a real capture)."""
    rises = line.rising()
    gaps = [b - a for a, b in zip(rises, rises[1:])]
    if len(gaps) < 3 or max(gaps) > 1.35 * min(gaps) or end - rises[-1] > 1.35 * max(gaps):
        return None
    period, falls = sum(gaps) / len(gaps), [t for t, v in zip(line.t, line.v) if not v and t > rises[0]]
    high = statistics.mean(f - r for r, f in zip(rises, falls))
    kind = "CLOCK" if 0.45 <= high / period <= 0.55 else "PWM" if 0.05 <= high / period <= 0.95 else None
    return kind and {"protocol": kind, "lines": {"line": line.name}, "rate_hz": 1 / period, "duty": high / period,
            "high_s": high, "confidence": round(1 - (max(gaps) - min(gaps)) / period, 2),
            "reason": f"{len(rises)} rising edges, all evenly spaced, for the whole capture"}


def try_uart(line):
    """One UART attempt on a single line: decode with its own bit period and score it."""
    frames = decode_uart(line, line.unit) if line.init else []
    good, rate = sum(f["ok"] for f in frames), 1 / line.unit
    score = good / len(frames) * line.fit if frames else 0.0
    std = min(BAUDS, key=lambda b: abs(b - rate))  # snap to a standard baud rate only if within 3%
    return {"protocol": "UART", "lines": {"rx_tx": line.name}, "confidence": round(score, 2),
            "reason": f"idles high, {line.fit:.0%} of edge gaps are whole bits, {good}/{len(frames)} have a stop bit",
            "rate_hz": round(rate), "baud": std if abs(std - rate) <= 0.03 * std else None, "frames": frames}


def classify(lines, end):
    """Try I2C on every pair, set aside free-running clocks and PWM, then SPI with each
    remaining line as clock, then UART on what is left.

    Each attempt decodes and scores how well the wires fit the protocol; attempts above
    a threshold win and claim their lines, the rest are kept as rejected candidates."""
    active = [x for x in lines if len(x.t) >= 8 and x.unit]  # too few edges to judge a protocol otherwise
    buses, considered, used = [], [], set()

    def keep(entry, names, accepted):
        """File an attempt as a bus (claiming its lines and their glitches) or as rejected."""
        if accepted:
            entry["glitches"] = [dict(g, line=x.name) for x in lines if x.name in names for g in x.glitches]
            used.update(names)
        (buses if accepted else considered).append(entry)
    tries = [(*decode_i2c(a, b), a, b) for a in active for b in active if a is not b and a.init and b.init]
    for transfers, score, scl, sda in sorted(tries, key=lambda x: -x[1]):
        entry = {"protocol": "I2C", "lines": {"scl": scl.name, "sda": sda.name}, "confidence": round(score, 2),
                 "reason": f"{score:.0%} of SDA moves while SCL is high are clean START/STOP at 9-bit boundaries"}
        accepted = score >= 0.8 and transfers and not {scl.name, sda.name} & used
        if accepted:
            entry.update(rate_hz=round(1 / estimate_period(scl.rising())[0]), transfers=transfers)
        keep(entry, {scl.name, sda.name}, accepted)
    for line, entry in [(x, periodic(x, end)) for x in lines if x.name not in used]:
        if entry:  # claimed before SPI, which would otherwise mistake a free clock for SCK
            keep(entry, {line.name}, True)
    for clock in sorted(active, key=lambda x: -len(x.t)):  # a clock has the most edges
        entry, claimed = try_spi(clock, active, lines, used) if clock.name not in used else (None, set())
        if entry:
            keep(entry, claimed, bool(claimed))
    for line in (x for x in active if x.name not in used):
        entry = try_uart(line)
        keep(entry, {line.name}, entry["confidence"] >= 0.6)
    return buses, considered, used


def analyse(capture):
    """Full pipeline on a loaded capture; returns a plain dict (this is also the --json output)."""
    lines = capture["lines"]
    for line in lines:
        line.unit, line.fit = estimate_period(line.t)
        if line.unit:
            find_glitches(line)
            line.unit, line.fit = estimate_period(line.t) if len(line.t) > 2 else (line.unit, line.fit)
    buses, considered, used = classify(lines, capture["end"])
    return {"file": capture.get("file"), "duration_s": capture["end"], "sample_rate_hz": capture["sample_rate"],
            "warnings": capture["warnings"], "buses": buses,
            "other_lines": [{"line": x.name, "edges": len(x.t), "idle": "high" if x.init else "low",
                             "unit_s": x.unit} for x in lines if x.name not in used],
            "also_considered": sorted(considered, key=lambda c: -c["confidence"])[:3]}


def _bytes_text(values):
    hexes = " ".join(f"{b:02X}" for b in values)
    return f"{hexes}  |{''.join(chr(b) if 32 <= b < 127 else '.' for b in values)}|"


def report(res):
    """Human-readable summary of analyse()'s result."""
    out = [f"sniff: {res['file']}  ({res['duration_s'] * 1e3:.3f} ms captured)"]
    out += [f"  warning: {w}" for w in res["warnings"]]
    for bus in res["buses"]:
        lines = ", ".join(f"{k}={v if isinstance(v, str) else ','.join(v)}" for k, v in bus["lines"].items() if v)
        out.append(f"\n{bus['protocol']} on {lines}  confidence {bus['confidence']:.0%}")
        out.append(f"  why: {bus['reason']}")
        if bus["protocol"] in ("CLOCK", "PWM"):
            out.append(f"  rate: {bus['rate_hz']:.6g} Hz, duty {bus['duty']:.1%}, high {bus['high_s'] * 1e6:.6g} us")
        if bus["protocol"] == "UART":
            snapped = f"{bus['baud']} baud" if bus["baud"] else "non-standard rate"
            out.append(f"  rate: measured {bus['rate_hz']} baud -> {snapped}, 8N1")
            out.append(f"  data: {_bytes_text([f['byte'] for f in bus['frames']])}")
            out += [f"  ERROR framing error at {f['time'] * 1e3:.4f} ms (byte 0x{f['byte']:02X}, stop bit low)"
                    for f in bus["frames"] if not f["ok"]]
        if bus["protocol"] == "I2C":
            out.append(f"  clock: {bus['rate_hz'] / 1e3:.1f} kHz")
            for x in bus["transfers"]:
                out.append(f"  {x['time'] * 1e3:9.4f} ms  {x['rw']:5} {x['address']}  {_bytes_text(x['bytes'])}")
                out += [f"  ERROR {e['error']} at {e['time'] * 1e3:.4f} ms" for e in x["errors"]]
        if bus["protocol"] == "SPI":
            out.append(f"  clock: {bus['rate_hz'] / 1e6:.3f} MHz, mode {bus['mode']} (CPOL={bus['cpol']}, "
                       f"CPHA={bus['cpha']}, samples on {bus['sampling_edge']} edge), MSB first")
            for f in bus["frames"]:
                for name, values in f["data"].items():
                    out.append(f"  {f['time'] * 1e3:9.4f} ms  {name:>6}: {_bytes_text(values)}")
                out += [f"  ERROR {e}" for e in f["errors"]]
        out += [f"  GLITCH on {g['line']} at {g['time'] * 1e3:.4f} ms, {g['width'] * 1e9:.0f} ns wide"
                for g in bus["glitches"]]
    out += [] if res["buses"] else ["\nNo UART, I2C, SPI, clock or PWM signal recognised."]
    for x in res["other_lines"]:
        unit = f", shortest pulse ~{x['unit_s'] * 1e6:.2f} us" if x["unit_s"] else ""
        out.append(f"  line {x['line']}: idle {x['idle']}, {x['edges']} edges{unit} - not part of a known bus")
    for c in res["also_considered"]:
        roles = ", ".join(f"{k}={v}" for k, v in c["lines"].items())
        out.append(f"  rejected {c['protocol']} on {roles}: {c['confidence']:.0%} ({c['reason']})")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Detect and decode UART, I2C and SPI in a logic-analyser CSV.")
    ap.add_argument("csv", help="DSView/DSLogic CSV export or a time,ch0,ch1,... CSV")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)
    try:
        capture = load_csv(args.csv)
    except (OSError, ValueError) as err:
        print(f"sniff: cannot read {args.csv}: {err}", file=sys.stderr)
        return 2
    res = analyse(dict(capture, file=args.csv))
    print(json.dumps(res, indent=2) if args.json else report(res))
    return 0 if res["buses"] else 1


if __name__ == "__main__":
    sys.exit(main())
