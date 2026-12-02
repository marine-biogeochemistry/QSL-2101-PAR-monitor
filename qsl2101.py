#!/usr/bin/env python3
"""
qsl2101.py - talk to a Biospherical Instruments QSL-2101 scalar PAR sensor.

The QSL-2101 is a 2100-series ("BIC") digital sensor: RS-232, 9600-8-N-1,
no flow control, powered from the serial port itself. Units with model
numbers 210x/211x answer on tag "2", so the presence command is *2P!.

The sensor replies to a polled read with a binary frame:

    b'#' + tag + header_byte + 4 bytes per hi-res channel + CR LF

Each 4-byte group packs a 24-bit ADC value, most significant byte first,
with flag bits in the top byte:

    counts = b4 + b3*16 + b2*4096 + (b1 & 0x0F)*1048576
    volts  = counts / 3355443            # 2**24 / 5 V
    if (b1 & 0x20) == 0: volts = 5 - volts
    b1 & 0x10 flags the extended ADC range.

Usage
-----
    python qsl2101.py --port COM26 --probe
    python qsl2101.py --port COM26 --cal
    python qsl2101.py --port COM26 --interval 1 --csv par_log.csv
    python qsl2101.py --port COM26 --cal --save-cal qsl2101_cal.json
    python qsl2101.py --port COM26 --cal-file qsl2101_cal.json --auto-zero 20
    python qsl2101.py --port COM26 --cal-file qsl2101_cal.json --csv par_log.csv

Requires: pip install pyserial
"""

import argparse
import csv
import datetime as dt
import json
import os
import shutil
import sys
import time

import serial

BAUD = 9600
TAG = "2"                    # 210x/211x units ship with tag "2"
COUNT_DIVISOR = 3355443.0    # 2**24 / 5 V  ->  counts to volts
BYTES_PER_CHANNEL = 4


def cmd(ser, text, wait=0.25, nbytes=4096):
    """Send a BIC command and return whatever comes back."""
    ser.reset_input_buffer()
    ser.write(text.encode("ascii"))
    ser.flush()
    time.sleep(wait)
    return ser.read(nbytes)


def open_port(port, timeout=1.0):
    ser = serial.Serial(
        port=port, baudrate=BAUD, bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE,
        timeout=timeout, rtscts=False, dsrdtr=False, xonxoff=False,
    )
    # The sensor draws its power from the handshake lines - assert them and
    # give it a moment to wake up.
    ser.dtr = True
    ser.rts = True
    time.sleep(0.5)
    ser.reset_input_buffer()
    return ser


def probe(ser):
    """Ask for identification. Tries tag 2 first, then a few others."""
    for tag in (TAG, "a", "1", "0"):
        reply = cmd(ser, f"*{tag}P!", wait=0.5)
        if reply.strip():
            return tag, reply.decode("ascii", "replace").strip()
    return None, ""



def read_frame(ser, deadline=1.0):
    """Read one complete binary frame.

    A frame is b'#' + tag + header byte + 4 bytes per hi-res channel + CR LF.
    Data bytes are binary and can themselves be 0x0D or 0x0A, so the
    terminator cannot be found by searching - only the last two bytes are
    the terminator, and the payload must be a whole number of 4-byte groups.
    """
    buf = bytearray()
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        chunk = ser.read(ser.in_waiting or 1)
        if not chunk:
            continue
        buf += chunk
        i = buf.find(b"#")
        if i < 0:
            continue
        frame = buf[i:]
        if (len(frame) >= 9 and frame.endswith(b"\r\n")
                and (len(frame) - 5) % 4 == 0):
            return bytes(frame)
    return bytes(buf)


def decode_channel(group, divisor=COUNT_DIVISOR):
    """One 4-byte group -> (counts, volts, flags dict)."""
    b1, b2, b3, b4 = group
    counts = b4 + b3 * 16 + b2 * 4096 + (b1 & 0x0F) * 1048576
    volts = counts / divisor
    if (b1 & 0x20) == 0:                  # bit 5 is the sign bit
        volts = 5.0 - volts
    flags = {"sign": bool(b1 & 0x20), "extended_range": bool(b1 & 0x10), "b1": b1}
    return counts, volts, flags


def read_sample(ser, tag=TAG, divisor=COUNT_DIVISOR):
    """Polled read: *Q0! starts the conversion, *aD! fetches it.

    Returns (list of (counts, volts, flags), raw_bytes).
    """
    ser.reset_input_buffer()
    ser.write(b"*Q0!")          # no response; starts conversion on all units
    ser.flush()
    time.sleep(0.22)            # conversion takes ~200 ms
    ser.reset_input_buffer()
    ser.write(f"*{tag}D!".encode("ascii"))
    ser.flush()
    raw = read_frame(ser)

    start = raw.find(b"#")
    if start < 0 or not raw.endswith(b"\r\n"):
        return [], raw
    body = raw[start + 3:-2]    # skip '#', tag, header byte; drop CR LF only
    n, rem = divmod(len(body), BYTES_PER_CHANNEL)
    if rem or not n:
        return [], raw
    return [decode_channel(body[i * 4:i * 4 + 4], divisor) for i in range(n)], raw



# ---------------------------------------------------------------------------
# Calibration file (local JSON - the sensor does NOT apply its own cal)
# ---------------------------------------------------------------------------
CAL_KEYS = {"offset": "offset", "scale": "scale", "immersion": "immersion",
            "units": "units", "label": "label"}


def parse_cal_dump(text):
    """Turn a *2R! dump into a dict. Tolerant: unknown rows are kept as-is."""
    meta, per_channel = {}, {}
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2 or not parts[0]:
            continue
        key = parts[0].lower().replace(" ", "")
        values = [v for v in parts[1:] if v != ""]
        if key in CAL_KEYS:
            per_channel[CAL_KEYS[key]] = values
        else:
            meta[parts[0]] = values[0] if len(values) == 1 else values

    n = max((len(v) for v in per_channel.values()), default=0)
    channels = []
    for i in range(n):
        def pick(field, default):
            vals = per_channel.get(field, [])
            return vals[i] if i < len(vals) else default
        channels.append({
            "label": pick("label", f"ch{i}"),
            "offset": _num(pick("offset", 0.0)),
            "scale": _num(pick("scale", 1.0)),
            "immersion": _num(pick("immersion", 1.0)),
            "units": pick("units", ""),
        })
    return {"meta": meta, "channels": channels, "raw": text}


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def save_cal(cal, path):
    """Write the cal file, archiving any existing copy first."""
    if os.path.exists(path):
        stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
        backup = f"{os.path.splitext(path)[0]}.{stamp}.bak.json"
        shutil.copy2(path, backup)
        print(f"archived previous calibration to {backup}")
    with open(path, "w") as fh:
        json.dump(cal, fh, indent=2)
    print(f"wrote {path}")


def load_cal(path):
    with open(path) as fh:
        return json.load(fh)


def auto_zero(ser, tag, divisor, n=20, interval=0.5):
    """Average n dark readings per channel -> new offsets, in volts."""
    print(f"averaging {n} dark readings - keep the collector covered...")
    sums, count = {}, 0
    for _ in range(n):
        chans, _raw = read_sample(ser, tag, divisor)
        if chans:
            for ch, (_c, volts, _f) in enumerate(chans):
                sums[ch] = sums.get(ch, 0.0) + volts
            count += 1
        time.sleep(interval)
    if not count:
        raise RuntimeError("no readings during auto-zero")
    return {ch: total / count for ch, total in sums.items()}


def to_par(volts, offset=0.0, scale=None, immersion=1.0):
    """E = (volts - offset) / (scale * immersion), per the BIC cal equation.

    scale is volts per engineering unit and offset is the dark reading;
    both come off the calibration certificate or the *2R! dump.
    """
    if scale is None:
        return None
    return (volts - offset) / (scale * immersion)


def main():
    p = argparse.ArgumentParser(description="Read a Biospherical QSL-2101 PAR sensor.")
    p.add_argument("--port", default="COM26", help="serial port (default COM26)")
    p.add_argument("--probe", action="store_true", help="identify the sensor and exit")
    p.add_argument("--cal", action="store_true", help="dump the stored calibration file and exit")
    p.add_argument("--raw", action="store_true", help="also print the raw reply bytes")
    p.add_argument("--interval", type=float, default=1.0, help="seconds between samples")
    p.add_argument("--count", type=int, default=0, help="number of samples (0 = until Ctrl-C)")
    p.add_argument("--csv", help="append readings to this CSV file")
    p.add_argument("--divisor", type=float, default=COUNT_DIVISOR, help="counts per volt scaling")
    p.add_argument("--offset", type=float, default=0.0, help="dark offset, volts")
    p.add_argument("--scale", type=float, default=None, help="volts per engineering unit")
    p.add_argument("--immersion", type=float, default=1.0, help="immersion (wet) coefficient")
    p.add_argument("--cal-file", help="local JSON calibration file to apply")
    p.add_argument("--save-cal", metavar="PATH", help="with --cal, parse the dump into this JSON file")
    p.add_argument("--auto-zero", type=int, metavar="N", help="average N dark readings into --cal-file offsets")
    args = p.parse_args()

    try:
        ser = open_port(args.port)
    except serial.SerialException as e:
        sys.exit(f"could not open {args.port}: {e}  "
                 "(is uLogger or another program holding the port?)")

    with ser:
        tag, ident = probe(ser)
        if tag is None:
            sys.exit(f"no reply on {args.port}. Check that the adapter supplies "
                     "~7.75 V on DB9 pin 4 and that nothing else holds the port open.")
        print(f"{args.port}: {ident}  [tag '{tag}']")
        if args.probe:
            return

        if args.cal:
            reply = cmd(ser, f"*{tag}R!", wait=1.5, nbytes=8192)
            text = reply.decode("ascii", "replace").strip()
            print(text)
            if args.save_cal:
                cal = parse_cal_dump(text)
                cal["read_from_sensor_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
                cal["port"] = args.port
                save_cal(cal, args.save_cal)
                for i, ch in enumerate(cal["channels"]):
                    print(f"  ch{i} {ch['label']:>8}  offset={ch['offset']}  "
                          f"scale={ch['scale']}  immersion={ch['immersion']}  {ch['units']}")
            else:
                print(f"\nraw: {reply!r}")
            return

        # ---- calibration to apply, host-side ------------------------------
        cal = load_cal(args.cal_file) if args.cal_file else None

        if args.auto_zero:
            if not cal:
                sys.exit("--auto-zero needs --cal-file to write the offsets into")
            offsets = auto_zero(ser, tag, args.divisor, args.auto_zero)
            for ch, v in offsets.items():
                while len(cal["channels"]) <= ch:
                    cal["channels"].append({"label": f"ch{ch}", "offset": 0.0,
                                            "scale": 1.0, "immersion": 1.0, "units": ""})
                print(f"  ch{ch}: offset {cal['channels'][ch]['offset']} -> {v:.6f} V")
                cal["channels"][ch]["offset"] = round(v, 6)
            cal["auto_zero_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
            cal["auto_zero_samples"] = args.auto_zero
            save_cal(cal, args.cal_file)
            return

        def cal_for(ch):
            """Per-channel (offset, scale, immersion, units, label); CLI wins."""
            c = cal["channels"][ch] if cal and ch < len(cal["channels"]) else {}
            return (args.offset if args.offset else _num(c.get("offset"), 0.0),
                    args.scale if args.scale is not None else (
                        _num(c.get("scale"), 0.0) or None),
                    args.immersion if args.immersion != 1.0 else _num(c.get("immersion"), 1.0),
                    c.get("units", ""), c.get("label", f"ch{ch}"))

        writer = fh = None
        if args.csv:
            fh = open(args.csv, "a", newline="")
            writer = csv.writer(fh)
            if fh.tell() == 0:
                writer.writerow(["utc_iso", "channel", "counts", "volts", "par", "ext_range"])

        n = 0
        try:
            while args.count == 0 or n < args.count:
                t0 = time.monotonic()
                stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")
                chans, raw = read_sample(ser, tag, args.divisor)
                if not chans:
                    print(f"{stamp}  no data  {raw!r}")
                else:
                    for ch, (counts, volts, flags) in enumerate(chans):
                        offset, scale, immersion, units, label = cal_for(ch)
                        par = to_par(volts, offset, scale, immersion)
                        par_txt = f"{par:12.4f} {units}" if par is not None else "          --"
                        ext = " EXT" if flags["extended_range"] else ""
                        print(f"{stamp}  {label:>6}  {counts:9d}  {volts:9.6f} V  {par_txt}{ext}")
                        if writer:
                            writer.writerow([stamp, ch, counts, f"{volts:.6f}",
                                             "" if par is None else f"{par:.5f}",
                                             int(flags["extended_range"])])
                    if writer:
                        fh.flush()
                if args.raw:
                    print(f"    raw: {raw!r}")
                n += 1
                if args.count == 0 or n < args.count:
                    time.sleep(max(0.0, args.interval - (time.monotonic() - t0)))
        except KeyboardInterrupt:
            print("\nstopped")
        finally:
            if fh:
                fh.close()
            ser.write(b"\x18")  # Ctrl-X, in case it was left in free run


if __name__ == "__main__":
    main()
