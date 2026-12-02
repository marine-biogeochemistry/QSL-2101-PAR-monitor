#!/usr/bin/env python3
"""
PAR_monitor_gui.py - PySide6 front end for the Biospherical QSL-2101 PAR sensor.

Protocol lives in qsl2101.py (same folder); this is display, averaging,
calibration and logging only.

    python PAR_monitor_gui.py
    python PAR_monitor_gui.py --port COM26 --cal-file qsl2101_cal.json

Requires: pip install pyserial PySide6 matplotlib
"""

import argparse
import csv
import datetime as dt
import os
import statistics
import sys
from collections import deque

import serial
from serial.tools import list_ports

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot, Qt
from PySide6.QtGui import QAction, QFont, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QSpinBox, QTabWidget, QTextBrowser, QVBoxLayout,
    QWidget,
)

import qsl2101 as drv

try:
    import matplotlib
    matplotlib.use("QtAgg")
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
    from matplotlib.figure import Figure
    HAVE_MPL = True
except Exception:                                    # chart is optional
    HAVE_MPL = False

HELP_FILE = "PAR_monitor_help.md"
CHART_POINTS = 900
AVERAGE_CHOICES = [1, 3, 6, 10, 20, 30, 60, 120]


# ---------------------------------------------------------------------------
# Serial worker - lives in its own QThread so the UI never blocks on the port
# ---------------------------------------------------------------------------
class SerialWorker(QObject):
    reading = Signal(object)        # dict: counts, volts, ext_range
    opened = Signal(str, str)       # ident, tag
    failed = Signal(str)
    calDump = Signal(str)
    closed = Signal()

    def __init__(self, port, interval_s, divisor):
        super().__init__()
        self.port, self.interval_s, self.divisor = port, interval_s, divisor
        self.ser = self.tag = self.timer = None
        self._misses = 0

    @Slot()
    def open(self):
        try:
            self.ser = drv.open_port(self.port)
        except (serial.SerialException, OSError) as e:
            self.failed.emit(f"could not open {self.port}: {e}")
            return
        tag, ident = drv.probe(self.ser)
        if tag is None:
            self.ser.close()
            self.ser = None
            self.failed.emit(f"no reply from a sensor on {self.port}")
            return
        self.tag = tag
        self.opened.emit(ident, tag)
        self.timer = QTimer(self)                     # belongs to this thread
        self.timer.timeout.connect(self.poll)
        self.timer.start(int(self.interval_s * 1000))

    @Slot(float)
    def set_interval(self, seconds):
        self.interval_s = seconds
        if self.timer:
            self.timer.start(int(seconds * 1000))

    @Slot()
    def poll(self):
        if not self.ser:
            return
        try:
            chans, raw = drv.read_sample(self.ser, self.tag, self.divisor)
        except (serial.SerialException, OSError) as e:
            self.failed.emit(f"serial error: {e}")
            self.close()
            return
        if not chans:
            self._misses += 1
            if self._misses % 5 == 0:
                self.failed.emit(f"{self._misses} unparsed frames, last: {raw!r}")
            return
        counts, volts, flags = chans[0]
        self.reading.emit({"utc": dt.datetime.now(dt.timezone.utc), "counts": counts,
                           "volts": volts, "ext_range": flags["extended_range"]})

    @Slot()
    def read_cal(self):
        if not self.ser:
            return
        was = self.timer.isActive() if self.timer else False
        if was:
            self.timer.stop()
        try:
            reply = drv.cmd(self.ser, f"*{self.tag}R!", wait=1.5, nbytes=8192)
            self.calDump.emit(reply.decode("ascii", "replace").strip())
        except (serial.SerialException, OSError) as e:
            self.failed.emit(f"calibration read failed: {e}")
        finally:
            if was:
                self.timer.start(int(self.interval_s * 1000))

    @Slot()
    def close(self):
        if self.timer:
            self.timer.stop()
        if self.ser:
            try:
                self.ser.write(b"\x18")               # Ctrl-X, leave free run
                self.ser.close()
            except Exception:
                pass
            self.ser = None
        self.closed.emit()


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------
DEFAULT_CAL_FILE = "qsl2101_cal.json"


class ParWindow(QMainWindow):
    requestOpen = Signal()
    requestClose = Signal()
    requestCal = Signal()
    requestInterval = Signal(float)

    def __init__(self, port=None, cal_file=DEFAULT_CAL_FILE,
                 divisor=drv.COUNT_DIVISOR):
        super().__init__()
        self.setWindowTitle("QSL-2101 PAR monitor")
        self.resize(900, 680)

        self.divisor = divisor
        self.thread = self.worker = None
        self.buf = deque(maxlen=max(AVERAGE_CHOICES))
        self.chart_t, self.chart_y = deque(maxlen=CHART_POINTS), deque(maxlen=CHART_POINTS)
        self.csv_fh = self.csv_writer = None
        self.rows = 0
        self.az_target = 0
        self.az_buf = []
        self.cal = {"label": "Par", "offset": 0.0, "scale": 0.0,
                    "immersion": 1.0, "units": ""}
        self.cal_meta = {}
        self.cal_path = cal_file

        tabs = QTabWidget()
        tabs.addTab(self._monitor_tab(), "Monitor")
        tabs.addTab(self._calibration_tab(), "Calibration")
        self.setCentralWidget(tabs)
        self.statusBar().showMessage("not connected")

        help_action = QAction("&User guide", self)
        help_action.setShortcut(QKeySequence.HelpContents)
        help_action.triggered.connect(self._show_help)
        self.menuBar().addMenu("&Help").addAction(help_action)

        self._refresh_ports(preselect=port)
        if cal_file:
            app_dir = os.path.dirname(os.path.abspath(
                sys.executable if getattr(sys, "frozen", False) else __file__))
            for candidate in (cal_file, os.path.join(app_dir, cal_file)):
                if os.path.exists(candidate):
                    self._load_cal(candidate)
                    break
            else:
                self.statusBar().showMessage(
                    f"calibration file not found: {cal_file} - readings are in volts")

    # -- help ---------------------------------------------------------------
    def _show_help(self):
        # PyInstaller unpacks bundled data under sys._MEIPASS
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        try:
            with open(os.path.join(base, HELP_FILE), encoding="utf-8") as fh:
                text = fh.read()
        except OSError as e:
            QMessageBox.warning(self, "Help", f"could not read {HELP_FILE}:\n{e}")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("PAR monitor help")
        dlg.resize(700, 600)
        view = QTextBrowser()
        view.setOpenExternalLinks(True)
        view.setMarkdown(text)
        lay = QVBoxLayout(dlg)
        lay.addWidget(view)
        dlg.exec()

    # -- layout -------------------------------------------------------------
    def _monitor_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)

        conn = QGroupBox("Connection")
        g = QHBoxLayout(conn)
        self.port_combo = QComboBox()
        self.port_combo.setEditable(True)
        self.port_combo.setMinimumWidth(220)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.clicked.connect(lambda: self._refresh_ports())
        self.interval_spin = QDoubleSpinBox()
        self.interval_spin.setRange(0.3, 60.0)
        self.interval_spin.setSingleStep(0.5)
        self.interval_spin.setValue(1.0)
        self.interval_spin.setSuffix(" s")
        self.interval_spin.valueChanged.connect(
            lambda s: self.requestInterval.emit(float(s)))
        self.btn_connect = QPushButton("Connect")
        self.btn_connect.clicked.connect(self._toggle_connection)
        for widget in (QLabel("Port"), self.port_combo, self.btn_refresh,
                       QLabel("Interval"), self.interval_spin):
            g.addWidget(widget)
        g.addStretch(1)
        g.addWidget(self.btn_connect)
        self.btn_exit = QPushButton("Exit")
        self.btn_exit.clicked.connect(self.close)
        g.addWidget(self.btn_exit)
        v.addWidget(conn)

        live = QGroupBox("Reading")
        lg = QGridLayout(live)
        self.lbl_main = QLabel("--")
        f = QFont()
        f.setPointSize(34)
        f.setBold(True)
        self.lbl_main.setFont(f)
        self.lbl_main.setAlignment(Qt.AlignCenter)
        self.lbl_units = QLabel("volts (no calibration loaded)")
        self.lbl_units.setAlignment(Qt.AlignCenter)
        lg.addWidget(self.lbl_main, 0, 0, 1, 4)
        lg.addWidget(self.lbl_units, 1, 0, 1, 4)
        self.lbl_counts = QLabel("counts --")
        self.lbl_volts = QLabel("volts --")
        self.lbl_flags = QLabel("")
        lg.addWidget(self.lbl_counts, 2, 0)
        lg.addWidget(self.lbl_volts, 2, 1)
        lg.addWidget(self.lbl_flags, 2, 2)
        v.addWidget(live)

        avg = QGroupBox("Average")
        ag = QHBoxLayout(avg)
        self.n_combo = QComboBox()
        for n in AVERAGE_CHOICES:
            self.n_combo.addItem(f"n = {n}", n)
        self.n_combo.setCurrentIndex(AVERAGE_CHOICES.index(10))
        self.n_combo.currentIndexChanged.connect(self._n_changed)
        self.lbl_avg = QLabel("--")
        fa = QFont()
        fa.setPointSize(15)
        self.lbl_avg.setFont(fa)
        self.btn_clear = QPushButton("Clear")
        self.btn_clear.clicked.connect(self._clear_buffers)
        ag.addWidget(QLabel("Samples"))
        ag.addWidget(self.n_combo)
        ag.addWidget(self.lbl_avg, 1)
        ag.addWidget(self.btn_clear)
        v.addWidget(avg)

        if HAVE_MPL:
            self.fig = Figure(figsize=(7, 2.6), tight_layout=True)
            self.ax = self.fig.add_subplot(111)
            self.line, = self.ax.plot([], [], lw=1.2)
            self.ax.grid(alpha=0.3)
            self.canvas = FigureCanvas(self.fig)
            v.addWidget(self.canvas, 1)

        log = QGroupBox("Log to CSV")
        lgl = QHBoxLayout(log)
        self.csv_edit = QLineEdit()
        self.csv_edit.setPlaceholderText("choose a file to append readings to")
        self.btn_browse = QPushButton("Browse...")
        self.btn_browse.clicked.connect(self._browse_csv)
        self.btn_log = QPushButton("Start logging")
        self.btn_log.setCheckable(True)
        self.btn_log.clicked.connect(self._toggle_log)
        self.lbl_rows = QLabel("0 rows")
        for widget in (self.csv_edit, self.btn_browse, self.btn_log, self.lbl_rows):
            lgl.addWidget(widget)
        v.addWidget(log)
        return w

    def _calibration_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)

        box = QGroupBox("Coefficients  -  E = (V - offset) / (scale x immersion)")
        g = QGridLayout(box)
        self.ed_label = QLineEdit("Par")
        self.ed_offset = QDoubleSpinBox()
        self.ed_offset.setDecimals(6)
        self.ed_offset.setRange(-10.0, 10.0)
        self.ed_offset.setSingleStep(0.001)
        self.ed_offset.setSuffix(" V")
        self.ed_scale = QLineEdit("0.0")
        self.ed_scale.setToolTip("volts per engineering unit; 0 means no calibration")
        self.ed_immersion = QDoubleSpinBox()
        self.ed_immersion.setDecimals(4)
        self.ed_immersion.setRange(0.0001, 10.0)
        self.ed_immersion.setValue(1.0)
        self.ed_units = QLineEdit("")
        self.chk_immersion = QCheckBox("apply immersion coefficient (sensor in water)")
        self.chk_immersion.setChecked(True)
        rows = [("Channel label", self.ed_label), ("Dark offset", self.ed_offset),
                ("Scale (V per unit)", self.ed_scale),
                ("Immersion coefficient", self.ed_immersion), ("Units", self.ed_units)]
        for i, (text, widget) in enumerate(rows):
            g.addWidget(QLabel(text), i, 0)
            g.addWidget(widget, i, 1)
        g.addWidget(self.chk_immersion, len(rows), 0, 1, 2)
        for widget in (self.ed_label, self.ed_scale, self.ed_units):
            widget.editingFinished.connect(self._cal_from_fields)
        for widget in (self.ed_offset, self.ed_immersion):
            widget.valueChanged.connect(self._cal_from_fields)
        self.chk_immersion.toggled.connect(self._cal_from_fields)
        v.addWidget(box)

        btns = QGroupBox("Calibration file and auto-zero")
        bg = QGridLayout(btns)
        self.btn_read_cal = QPushButton("Read from sensor (*2R!)")
        self.btn_read_cal.clicked.connect(lambda: self.requestCal.emit())
        self.btn_load_cal = QPushButton("Load JSON...")
        self.btn_load_cal.clicked.connect(self._browse_load_cal)
        self.btn_save_cal = QPushButton("Save JSON...")
        self.btn_save_cal.clicked.connect(self._browse_save_cal)
        self.btn_autozero = QPushButton("Auto-zero")
        self.btn_autozero.setToolTip("cover the collector, then average n readings "
                                     "into the dark offset")
        self.btn_autozero.clicked.connect(self._start_auto_zero)
        bg.addWidget(self.btn_read_cal, 0, 0)
        bg.addWidget(self.btn_load_cal, 0, 1)
        bg.addWidget(self.btn_save_cal, 0, 2)
        bg.addWidget(self.btn_autozero, 1, 0)
        self.lbl_az = QLabel("auto-zero uses the sample count set on the Monitor tab")
        bg.addWidget(self.lbl_az, 1, 1, 1, 2)
        v.addWidget(btns)

        self.lbl_calmeta = QLabel("no calibration loaded")
        self.lbl_calmeta.setWordWrap(True)
        self.lbl_calmeta.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.lbl_calmeta)
        v.addStretch(1)
        return w

    # -- connection ---------------------------------------------------------
    def _refresh_ports(self, preselect=None):
        current = preselect or self.port_combo.currentText()
        self.port_combo.clear()
        for p in list_ports.comports():
            self.port_combo.addItem(p.device, p.device)
            idx = self.port_combo.count() - 1
            self.port_combo.setItemData(idx, f"{p.device}  {p.description}", Qt.ToolTipRole)
        if current:
            i = self.port_combo.findText(current)
            if i >= 0:
                self.port_combo.setCurrentIndex(i)
            else:
                self.port_combo.setEditText(current)

    def _toggle_connection(self):
        if self.thread:
            self.requestClose.emit()
            return
        port = self.port_combo.currentText().strip()
        if not port:
            QMessageBox.warning(self, "No port", "Choose a serial port first.")
            return
        self.btn_connect.setEnabled(False)
        self.statusBar().showMessage(f"opening {port}...")
        self.thread = QThread(self)
        self.worker = SerialWorker(port, self.interval_spin.value(), self.divisor)
        self.worker.moveToThread(self.thread)
        self.worker.reading.connect(self._on_reading)
        self.worker.opened.connect(self._on_opened)
        self.worker.failed.connect(self._on_failed)
        self.worker.calDump.connect(self._on_cal_dump)
        self.worker.closed.connect(self._on_closed)
        self.requestOpen.connect(self.worker.open)
        self.requestClose.connect(self.worker.close)
        self.requestCal.connect(self.worker.read_cal)
        self.requestInterval.connect(self.worker.set_interval)
        self.thread.start()
        self.requestOpen.emit()

    @Slot(str, str)
    def _on_opened(self, ident, tag):
        self.btn_connect.setEnabled(True)
        self.btn_connect.setText("Disconnect")
        self.statusBar().showMessage(f"{ident}   [tag '{tag}']")

    @Slot(str)
    def _on_failed(self, msg):
        self.btn_connect.setEnabled(True)
        self.statusBar().showMessage(msg)

    @Slot()
    def _on_closed(self):
        if self.thread:
            self.thread.quit()
            self.thread.wait(2000)
        self.thread = self.worker = None
        self.btn_connect.setEnabled(True)
        self.btn_connect.setText("Connect")
        self.statusBar().showMessage("not connected")

    # -- readings -----------------------------------------------------------
    def _value(self, volts):
        """Calibrated value if we have a scale, else volts."""
        scale = self.cal.get("scale") or 0.0
        if not scale:
            return volts, "V", False
        imm = self.cal["immersion"] if self.chk_immersion.isChecked() else 1.0
        return ((volts - self.cal["offset"]) / (scale * imm),
                self.cal.get("units") or "units", True)

    @Slot(object)
    def _on_reading(self, r):
        value, units, calibrated = self._value(r["volts"])
        self.lbl_main.setText(f"{value:,.4f}" if calibrated else f"{value:.6f}")
        self.lbl_units.setText(units if calibrated
                               else "volts (no calibration loaded)")
        self.lbl_counts.setText(f"counts {r['counts']:,}")
        self.lbl_volts.setText(f"volts {r['volts']:.6f}")
        self.lbl_flags.setText("extended range" if r["ext_range"] else "")

        self.buf.append(value)
        n = self.n_combo.currentData()
        window = list(self.buf)[-n:]
        mean = statistics.fmean(window)
        sd = statistics.stdev(window) if len(window) > 1 else 0.0
        self.lbl_avg.setText(f"{mean:,.4f} +/- {sd:,.4f}   ({len(window)}/{n})")

        self.chart_t.append(r["utc"])
        self.chart_y.append(value)
        self._redraw()

        if self.csv_writer:
            self.csv_writer.writerow([
                r["utc"].isoformat(timespec="milliseconds"), r["counts"],
                f"{r['volts']:.6f}", f"{value:.6f}" if calibrated else "",
                units if calibrated else "", n, f"{mean:.6f}", f"{sd:.6f}",
                int(r["ext_range"])])
            self.csv_fh.flush()
            self.rows += 1
            self.lbl_rows.setText(f"{self.rows} rows")

        if self.az_target:
            self.az_buf.append(r["volts"])
            self.lbl_az.setText(f"auto-zero: {len(self.az_buf)}/{self.az_target}")
            if len(self.az_buf) >= self.az_target:
                self._finish_auto_zero()

    def _redraw(self):
        if not HAVE_MPL or not self.chart_y:
            return
        self.line.set_data(list(self.chart_t), list(self.chart_y))
        self.ax.relim()
        self.ax.autoscale_view()
        self.ax.set_ylabel(self.lbl_units.text()[:28])
        self.fig.autofmt_xdate()
        self.canvas.draw_idle()

    def _n_changed(self):
        n = self.n_combo.currentData()
        window = list(self.buf)[-n:]
        if window:
            mean = statistics.fmean(window)
            sd = statistics.stdev(window) if len(window) > 1 else 0.0
            self.lbl_avg.setText(f"{mean:,.4f} +/- {sd:,.4f}   ({len(window)}/{n})")

    def _clear_buffers(self):
        self.buf.clear()
        self.chart_t.clear()
        self.chart_y.clear()
        self.lbl_avg.setText("--")
        self._redraw()

    # -- calibration --------------------------------------------------------
    def _cal_from_fields(self):
        before = (self.cal.get("offset"), self.cal.get("scale"),
                  self.cal.get("immersion"), self.chk_immersion.isChecked())
        self.cal = {"label": self.ed_label.text(), "offset": self.ed_offset.value(),
                    "scale": drv._num(self.ed_scale.text(), 0.0),
                    "immersion": self.ed_immersion.value(),
                    "units": self.ed_units.text()}
        after = (self.cal["offset"], self.cal["scale"],
                 self.cal["immersion"], self.chk_immersion.isChecked())
        if before != after and not self.az_target:
            # the running average and chart hold values in the old units
            self._clear_buffers()

    def _cal_to_fields(self):
        """Populate the widgets from self.cal.

        Signals are blocked while writing: setValue() would otherwise fire
        _cal_from_fields() and write the still-stale widget values back over
        the calibration we are in the middle of loading.
        """
        widgets = (self.ed_label, self.ed_offset, self.ed_scale,
                   self.ed_immersion, self.ed_units)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self.ed_label.setText(str(self.cal.get("label", "Par")))
            self.ed_offset.setValue(drv._num(self.cal.get("offset"), 0.0))
            self.ed_scale.setText(str(self.cal.get("scale", 0.0)))
            self.ed_immersion.setValue(drv._num(self.cal.get("immersion"), 1.0) or 1.0)
            self.ed_units.setText(str(self.cal.get("units", "")))
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        self._cal_from_fields()

    @Slot(str)
    def _on_cal_dump(self, text):
        parsed = drv.parse_cal_dump(text)
        self.cal_meta = parsed.get("meta", {})
        if parsed["channels"]:
            self.cal = parsed["channels"][0]
            self._cal_to_fields()
        self.lbl_calmeta.setText("From sensor:\n" + text)
        self.statusBar().showMessage(
            f"calibration read: {len(parsed['channels'])} channel(s)")

    def _load_cal(self, path):
        try:
            cal = drv.load_cal(path)
        except Exception as e:
            QMessageBox.warning(self, "Calibration", f"could not read {path}:\n{e}")
            return
        if cal.get("channels"):
            self.cal = cal["channels"][0]
            self._cal_to_fields()
        self.cal_meta = cal.get("meta", {})
        self.cal_path = path
        self.lbl_calmeta.setText(f"Loaded {path}\n" + cal.get("raw", ""))
        self.statusBar().showMessage(f"calibration loaded from {path}")

    def _browse_load_cal(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load calibration", "",
                                              "JSON (*.json);;All files (*)")
        if path:
            self._load_cal(path)

    def _browse_save_cal(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save calibration",
                                              self.cal_path or "qsl2101_cal.json",
                                              "JSON (*.json);;All files (*)")
        if not path:
            return
        self._cal_from_fields()
        drv.save_cal({"meta": self.cal_meta, "channels": [self.cal],
                      "saved_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                      "raw": self.lbl_calmeta.text()}, path)
        self.cal_path = path
        self.statusBar().showMessage(f"calibration saved to {path}")

    def _start_auto_zero(self):
        if not self.thread:
            QMessageBox.information(self, "Auto-zero", "Connect to the sensor first.")
            return
        n = self.n_combo.currentData()
        if QMessageBox.question(
                self, "Auto-zero",
                f"Cover the collector, then average {n} readings into the dark "
                "offset?") != QMessageBox.Yes:
            return
        self.az_target, self.az_buf = n, []
        self.btn_autozero.setEnabled(False)

    def _finish_auto_zero(self):
        offset = statistics.fmean(self.az_buf)
        sd = statistics.stdev(self.az_buf) if len(self.az_buf) > 1 else 0.0
        old = self.ed_offset.value()
        self.ed_offset.setValue(round(offset, 6))
        self.lbl_az.setText(f"auto-zero: offset {old:.6f} -> {offset:.6f} V "
                            f"(sd {sd:.6f}, n={len(self.az_buf)})")
        self.az_target, self.az_buf = 0, []
        self.btn_autozero.setEnabled(True)
        self._cal_from_fields()

    # -- logging ------------------------------------------------------------
    def _browse_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Log readings to", "par_log.csv", "CSV (*.csv);;All files (*)")
        if path:
            self.csv_edit.setText(path)

    def _toggle_log(self):
        if self.csv_writer:
            self._stop_log()
            return
        path = self.csv_edit.text().strip()
        if not path:
            self._browse_csv()
            path = self.csv_edit.text().strip()
            if not path:
                self.btn_log.setChecked(False)
                return
        try:
            self.csv_fh = open(path, "a", newline="")
        except OSError as e:
            QMessageBox.warning(self, "Log", f"could not open {path}:\n{e}")
            self.btn_log.setChecked(False)
            return
        self.csv_writer = csv.writer(self.csv_fh)
        if self.csv_fh.tell() == 0:
            self.csv_writer.writerow(["utc_iso", "counts", "volts", "value", "units",
                                      "avg_n", "avg_value", "avg_sd", "ext_range"])
        self.rows = 0
        self.btn_log.setText("Stop logging")

    def _stop_log(self):
        if self.csv_fh:
            self.csv_fh.close()
        self.csv_fh = self.csv_writer = None
        self.btn_log.setChecked(False)
        self.btn_log.setText("Start logging")

    def closeEvent(self, event):
        self._stop_log()
        if self.thread:
            self.requestClose.emit()
            self.thread.quit()
            self.thread.wait(2000)
        event.accept()


def main():
    p = argparse.ArgumentParser(description="PySide6 monitor for the QSL-2101.")
    p.add_argument("--port", help="preselect this serial port, e.g. COM26")
    p.add_argument("--cal-file", default=DEFAULT_CAL_FILE,
                   help="JSON calibration loaded at startup "
                        f"(default: {DEFAULT_CAL_FILE})")
    p.add_argument("--divisor", type=float, default=drv.COUNT_DIVISOR)
    args = p.parse_args()

    app = QApplication(sys.argv)
    win = ParWindow(args.port, args.cal_file, args.divisor)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
