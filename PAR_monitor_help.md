# QSL-2101 PAR monitor - quick help

This program reads, calibrates, averages and logs data from the
**Biospherical QSL-2101 light meter** (PAR sensor) over a serial (COM) port.

## Getting started

1. Plug in the sensor and click **Refresh** next to *Port*. Pick the COM port.
2. Set the **Interval** (seconds between readings, 0.3 - 60 s).
3. Click **Connect**. Readings start appearing straight away.
4. Click **Disconnect** (the same button) when finished.

On start-up the program automatically loads `qsl2101_cal.json`. It looks in the
current folder first, then in the folder containing the program. If the file is
not found, readings are shown in **volts** until you load a calibration.

## Monitor tab

| Item | What it does |
|------|--------------|
| **Reading** | Latest value. Calibrated units if a scale is set, otherwise volts. |
| counts / volts | Raw sensor output for the latest reading. |
| *extended range* | Shown when the sensor reports it is in its extended range. |
| **Average** | Mean +/- standard deviation of the last *n* readings. `(6/10)` means 6 of 10 samples collected so far. |
| **Clear** | Empties the averaging buffer and chart. |
| Chart | Recent readings (about the last 900 points). |
| **Log to CSV** | Choose a file, then **Start logging**. Readings are appended, one row per reading. Click **Stop logging** to close the file. |

CSV columns: `utc_iso, counts, volts, value, units, avg_n, avg_value, avg_sd, ext_range`.
`value` and `units` are blank when no calibration scale is set.

## Calibration tab

The calibrated value is

    E = (V - offset) / (scale x immersion)

| Field | Meaning |
|-------|---------|
| Channel label | Name of the channel (e.g. `Par`). |
| Dark offset | Voltage with the collector covered (V). |
| Scale (V per unit) | Volts per engineering unit. **0 means no calibration** (volts are shown). |
| Immersion coefficient | Correction for use in water. |
| Units | Text shown after the value. |
| *apply immersion coefficient* | Tick when the sensor is under water; untick in air. |

Buttons:

- **Read from sensor (\*2R!)** - reads the calibration stored in the sensor.
- **Load JSON...** - loads a calibration file.
- **Save JSON...** - saves the current fields to a file. Save a copy as
  `qsl2101_cal.json` next to the program to have it load automatically.
- **Auto-zero** - cover the collector completely, click Auto-zero, and the
  program averages *n* readings (the *Samples* setting on the Monitor tab) into
  the **Dark offset**. A larger *n* gives a better offset. Remember to **Save
  JSON...** afterwards to keep the new offset.

## Command line

    PAR_monitor.exe --port COM26 --cal-file my_cal.json

- `--port` preselects a serial port.
- `--cal-file` loads a different calibration file at start-up.
- `--divisor` overrides the counts-to-volts divisor (rarely needed).

## Troubleshooting

- **No ports listed** - check the cable/driver, then click **Refresh**.
- **Connection fails** - make sure no other program (terminal, logger) has the port open.
- **Readings in volts** - no calibration is loaded or the scale is 0; use **Load JSON...**.
- **Window closes at start-up** - rebuild with `build_exe.bat console` to see the error.

## About

**QSL-2101 PAR monitor**

A desktop monitor for the Biospherical QSL-2101 light meter: live readings,
averaging, calibration (including auto-zero) and CSV logging.

The code was written by Claude under the direction of Michael Ellwood.
