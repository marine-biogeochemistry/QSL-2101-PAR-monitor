# QSL-2101 PAR monitor

Python driver and PySide6 desktop application for the **Biospherical Instruments
QSL-2101** scalar PAR (photosynthetically active radiation) sensor, reading over
a serial port.

The QSL-2101 is a 2100-series "BIC" instrument with *binary* digital output. It
is not the clear-text ASCII protocol used by the 2150 series, and the vendor
software (LOGGER-2100 / uLogger) is the only other client for it, so the
protocol notes below may be useful to anyone with one of these sensors.

## Contents

| File | Purpose |
|------|---------|
| `qsl2101.py` | Driver and command-line tool: serial protocol, frame decoding, calibration handling |
| `PAR_monitor_gui.py` | PySide6 application: live readout, averaging, chart, calibration, CSV logging |
| `PAR_monitor_help.md` | In-app help, shown by the Help menu |
| `qsl2101_cal.json` | Calibration coefficients, loaded at start-up |
| `PAR_monitor.spec` | PyInstaller spec for the standalone executable |
| `build_exe.bat` | Windows build script |

## Install

```
pip install -r requirements.txt
```

## Use

Command line:

```
python qsl2101.py --port COM26 --probe                     # identify the sensor
python qsl2101.py --port COM26 --cal --save-cal qsl2101_cal.json
python qsl2101.py --port COM26 --cal-file qsl2101_cal.json --csv par_log.csv
```

Application:

```
python PAR_monitor_gui.py
python PAR_monitor_gui.py --port COM26
```

`qsl2101_cal.json` is picked up automatically from the working directory, then
from the program directory. Without it, readings are displayed in volts.

## Protocol notes

Serial settings are 9600-8-N-1, no flow control. The sensor is powered from the
serial port itself, so the handshake lines must be asserted and a boosted
USB-to-serial adapter is normally required (about 7.75 V on DB9 pin 4).

Units with model numbers 210x/211x answer on tag `2`:

| Command | Function |
|---------|----------|
| `*2P!` | Identify |
| `*Q0!` | Start conversion (all units) |
| `*2D!` | Return the reading |
| `*2R!` | Read the stored calibration |
| `0x18` | Ctrl-X, stop free-run output |

A polled read is `*Q0!`, a pause of about 200 ms, then `*2D!`. The reply is:

```
'#' + tag + header byte + 4 bytes per high-resolution channel + CR LF
```

Each 4-byte group is a 24-bit ADC value, most significant byte first, with flag
bits in the top byte. Note the uneven packing: bytes 1 and 4 contribute only a
nibble each.

```python
counts = b4 + b3 * 16 + b2 * 4096 + (b1 & 0x0F) * 1048576
volts  = counts / 3355443            # 2**24 / 5 V
if (b1 & 0x20) == 0:                 # bit 5 is the sign bit
    volts = 5 - volts
# b1 & 0x10 flags the extended ADC range
```

**The payload is binary, so a data byte may itself be 0x0D or 0x0A.** Stripping
a trailing CR/LF to find the terminator will silently truncate roughly one frame
in sixteen. Take the frame's last two bytes as the terminator and require the
remaining payload to be a whole number of 4-byte groups.

The sensor does not apply its own calibration; the host must:

```
E = (volts - offset) / (scale * immersion)
```

where `offset` is the dark reading, `scale` is volts per engineering unit, and
`immersion` is the wet coefficient for use underwater.

## Calibration

The coefficients in `qsl2101_cal.json` are a **provisional two-point field
calibration**, not the traceable factory values: 0.19 V dark and 2.0 V at about
1800 umol photons m-2 s-1, giving 1.0056 mV per umol m-2 s-1. That puts full
scale near 4800 umol m-2 s-1, consistent with a linear response. Replace it with
the instrument's own `*2R!` dump (Calibration tab, "Read from sensor") when
traceable values are needed.

The **Auto-zero** button averages n dark readings into the offset, which
adjusts the zero without touching the slope.

## Building a standalone executable

From a prompt with the Python environment active:

```
build_exe.bat              # single-file PAR_monitor.exe in dist\
build_exe.bat dir          # folder build, starts faster
build_exe.bat console      # keep a console window for tracebacks
```

`dist/` and `build/` are deliberately excluded from version control. Attach the
built executable to a GitHub Release rather than committing it.
