"""Choose a live LSL source and its physical 10-10 electrode order or open the demo."""

from math import dist

import pylsl
from PySide6.QtCore import QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tools.ten_ten import ALL_NAMES, head_position

EXAMPLE_16 = (
    "Fpz",
    "FC3",
    "FCz",
    "C1",
    "C5",
    "C3",
    "CP3",
    "P3",
    "FC4",
    "Cz",
    "C2",
    "CPz",
    "C6",
    "C4",
    "CP4",
    "P4",
)
NUMBERED = "EEG 1_{n}"
NAMED = "{name}"
SCAN_MS = 1200
HEAD_MARGIN = 1.12  # Head radius 1 plus room for nose and ears.
MAX_RADIUS = 0.078
SELECTED = QColor("#096e73")
OUTLINE = QColor("#92aabd")


def channel_labels(pattern, names):
    """Expand a literal one-based template, or use the physical electrode names."""
    if pattern == NAMED:
        return list(names)
    rest = pattern.replace("{n}", "")
    if pattern.count("{n}") != 1 or "{" in rest or "}" in rest:
        raise ValueError("Use {n} for the input number or {name} for electrode names.")
    return [pattern.replace("{n}", str(i)) for i in range(1, len(names) + 1)]


class HeadView(QWidget):
    """Clickable 10-10 positions, viewed from above with the nose facing up."""

    changed = Signal()

    def __init__(self, chosen):
        super().__init__()
        self._chosen = list(chosen)
        self.setMinimumSize(340, 340)
        self.setCursor(Qt.PointingHandCursor)
        # Projected 10-10 sites near the forehead are closer together than C3 and Cz.
        # Limit the hit area by the nearest site to avoid ambiguous clicks.
        self._sites = {name: head_position(name) for name in ALL_NAMES}
        self._radii = {
            name: min(
                MAX_RADIUS,
                0.46
                * min(
                    dist(point, other)
                    for other in self._sites.values()
                    if point != other
                ),
            )
            for name, point in self._sites.items()
        }

    @property
    def chosen(self):
        """Return the electrodes in amplifier input order."""
        return self._chosen.copy()

    def set_names(self, names):
        """Replace the montage as a unit, invalidating the user's previous check."""
        self._chosen = list(names)
        self.changed.emit()
        self.update()

    def _scale(self):
        return min(self.width(), self.height()) / (2 * HEAD_MARGIN)

    def _point(self, x, y):
        return QPointF(
            self.width() / 2 + x * self._scale(), self.height() / 2 - y * self._scale()
        )

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() != Qt.LeftButton:
            return
        for name, xy in self._sites.items():
            offset = event.position() - self._point(*xy)
            if (
                offset.x() ** 2 + offset.y() ** 2
                <= (self._radii[name] * self._scale()) ** 2
            ):
                if name in self._chosen:
                    self._chosen.remove(name)
                else:
                    self._chosen.append(name)
                self.changed.emit()
                self.update()
                return

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        scale = self._scale()
        painter.setPen(QPen(OUTLINE, 1.5))
        painter.setBrush(Qt.NoBrush)
        nose = QPainterPath(self._point(-0.10, 0.995))
        nose.lineTo(self._point(0, 1.1))
        nose.lineTo(self._point(0.10, 0.995))
        painter.drawPath(nose)
        for side in (-1, 1):
            painter.drawEllipse(self._point(side * 1.04, 0), 0.05 * scale, 0.16 * scale)
        painter.setBrush(Qt.white)
        painter.drawEllipse(self._point(0, 0), scale, scale)

        font = QFont(self.font())
        for name, xy in self._sites.items():
            radius = self._radii[name] * scale
            point = self._point(*xy)
            chosen = name in self._chosen
            two_lines = chosen and radius >= 12
            font.setPixelSize(max(7, int(radius * (0.68 if two_lines else 0.83))))
            painter.setFont(font)
            painter.setPen(QPen(SELECTED if chosen else OUTLINE, 1))
            painter.setBrush(SELECTED if chosen else QColor("#edf3f8"))
            painter.drawEllipse(point, radius, radius)
            painter.setPen(Qt.white if chosen else QColor("#203b50"))
            text = f"{name}\n{self._chosen.index(name) + 1}" if two_lines else name
            box = QRectF(point.x() - radius, point.y() - radius, radius * 2, radius * 2)
            painter.drawText(box, Qt.AlignCenter, text)


def _editable_combo():
    combo = QComboBox()
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.NoInsert)
    combo.setCompleter(None)  # Keep the exact stream name typed by the user.
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    return combo


class MontagePicker(QDialog):
    """Set up the live stream. Demo bypasses the live settings entirely."""

    def __init__(self, stream_name, label_pattern, chosen, language="en"):
        super().__init__()
        self.demo = False
        self._resolver = None
        self._sources = None
        self._scan_error = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._finish_scan)
        self.finished.connect(self._stop_scan)

        self._languages = QComboBox()
        self._languages.addItems(["English", "中文"])
        self._languages.setCurrentIndex(int(language == "zh"))
        self._title = QLabel(objectName="title")
        self._head = HeadView(chosen)
        self._hint = QLabel(objectName="hint")
        self._hint.setWordWrap(True)
        self._example = QPushButton()
        self._clear = QPushButton()

        self._source_label = QLabel(objectName="field")
        self._stream = _editable_combo()
        self._stream.setEditText(stream_name)
        self._scan = QPushButton()
        self._info = QLabel(objectName="hint")
        self._info.setWordWrap(True)
        self._pattern_label = QLabel(objectName="field")
        self._pattern = _editable_combo()
        self._pattern.addItems([NUMBERED, NAMED, "EEG {n}", "{n}"])
        self._pattern.setEditText(label_pattern)
        self._pattern_hint = QLabel(objectName="hint")
        self._list = QListWidget()
        self._list.setAlternatingRowColors(True)
        self._count = QLabel(objectName="field")
        self._confirm = QCheckBox()
        self._demo = QPushButton()
        self._save = QPushButton(objectName="start")
        self._lay_out()
        self._connect_signals()
        self._translate()

    def _lay_out(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(self._title, 1)
        header.addWidget(self._languages)
        outer.addLayout(header)
        body = QHBoxLayout()
        outer.addLayout(body, 1)
        body.setSpacing(20)
        left = QVBoxLayout()
        left.addWidget(self._head, 1)
        left.addWidget(self._hint)
        buttons = QHBoxLayout()
        buttons.addWidget(self._example)
        buttons.addWidget(self._clear)
        buttons.addStretch()
        left.addLayout(buttons)
        body.addLayout(left, 5)
        form = QVBoxLayout()
        body.addLayout(form, 4)
        form.setSpacing(7)
        form.addWidget(self._source_label)
        row = QHBoxLayout()
        row.addWidget(self._stream, 1)
        row.addWidget(self._scan)
        form.addLayout(row)
        for widget in (
            self._info,
            self._pattern_label,
            self._pattern,
            self._pattern_hint,
            self._count,
        ):
            form.addWidget(widget)
        form.addWidget(self._list, 1)
        form.addWidget(self._confirm)
        footer = QHBoxLayout()
        footer.addWidget(self._demo)
        footer.addStretch()
        footer.addWidget(self._save)
        outer.addLayout(footer)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.setStyleSheet(STYLE)
        available = self.screen().availableGeometry()
        self.resize(
            min(1000, available.width() - 40), min(690, available.height() - 70)
        )

    def _connect_signals(self):
        self._languages.currentIndexChanged.connect(self._translate)
        self._scan.clicked.connect(self._start_scan)
        self._stream.currentTextChanged.connect(self._edited)
        self._pattern.currentTextChanged.connect(self._edited)
        self._head.changed.connect(self._edited)
        self._example.clicked.connect(lambda: self._head.set_names(EXAMPLE_16))
        self._clear.clicked.connect(lambda: self._head.set_names(()))
        self._confirm.toggled.connect(self._refresh)
        self._demo.clicked.connect(self._open_demo)
        self._save.clicked.connect(self.accept)

    @property
    def language(self):
        return "zh" if self._languages.currentIndex() == 1 else "en"

    @property
    def label_pattern(self):
        return self._pattern.currentText().strip()

    def cap(self):
        """Return the exact stream name, label-to-electrode map and 10-10 positions."""
        names = self._head.chosen
        labels = channel_labels(self.label_pattern, names)
        return (
            self._stream.currentText().strip(),
            dict(zip(labels, names)),
            {name: list(head_position(name)) for name in names},
        )

    def _t(self, english, chinese):
        return chinese if self.language == "zh" else english

    def _translate(self):
        t = self._t
        self.setWindowTitle(t("LiveAmp Monitor | Setup", "LiveAmp Monitor | 采集设置"))
        self._title.setText(t("LiveAmp Monitor", "LiveAmp 脑电监视器"))
        self._source_label.setText(t("LSL stream name", "LSL 流名称"))
        self._stream.lineEdit().setPlaceholderText(
            t("Select or enter the exact name", "选择或输入完整流名称")
        )
        self._pattern_label.setText(t("Channel labels", "通道标签"))
        self._pattern_hint.setText(
            t(
                "{n} = input number   ·   {name} = electrode name",
                "{n} 表示输入编号，{name} 表示电极名称",
            )
        )
        self._hint.setText(
            t(
                "Click electrodes in amplifier input order. Click again to remove a position and renumber the rest.",
                "按放大器输入顺序点击电极。再次点击可取消，后续编号会随之前移。",
            )
        )
        self._example.setText(t("16-channel example", "16 通道示例"))
        self._clear.setText(t("Clear", "全部清除"))
        self._confirm.setText(
            t(
                "I checked the input order against my cap.",
                "我已按实际接线核对输入顺序。",
            )
        )
        self._demo.setText(t("Open demo", "打开模拟演示"))
        self._demo.setToolTip(
            t("Synthetic EEG, no hardware needed", "使用模拟脑电，无需连接设备")
        )
        self._save.setText(t("Start monitor", "启动监视器"))
        self._refresh()

    def _start_scan(self):
        self._scan_error = False
        try:
            self._resolver = pylsl.ContinuousResolver()
        except (RuntimeError, OSError):
            self._scan_error = True
        else:
            self._timer.start(SCAN_MS)
        self._refresh()

    def _stop_scan(self):
        self._timer.stop()
        self._resolver = None

    def _finish_scan(self):
        """List regular streams only. Never infer electrode positions from a name."""
        try:
            self._sources = sorted(
                (s.name(), s.channel_count(), s.nominal_srate())
                for s in self._resolver.results()
                if s.nominal_srate() > 0
            )
        except (RuntimeError, OSError):
            self._scan_error = True
            self._sources = []
        finally:
            self._stop_scan()
        current = self._stream.currentText()
        names = list(dict.fromkeys(s[0] for s in self._sources))
        self._stream.blockSignals(True)
        self._stream.clear()
        self._stream.addItems(names)
        self._stream.setEditText(current or (names[0] if len(names) == 1 else ""))
        self._stream.blockSignals(False)
        self._edited()
        if (
            len(names) > 1 or names and current and current not in names
        ) and self.isVisible():
            self._stream.showPopup()

    def _edited(self):
        self._confirm.setChecked(False)
        self._refresh()

    def _refresh(self):
        """Preview every assignment before opening a live stream."""
        t = self._t
        busy = self._resolver is not None
        self._scan.setEnabled(not busy)
        self._scan.setText(
            t("Scanning…", "扫描中…") if busy else t("Scan LSL", "扫描 LSL")
        )
        name = self._stream.currentText().strip()
        matches = [s for s in self._sources or () if s[0] == name]
        if busy:
            message = t("Looking for LSL streams…", "正在查找 LSL 数据流…")
        elif self._scan_error:
            message = t(
                "Scan failed. Enter the stream name manually.",
                "扫描失败，请手动输入流名称。",
            )
        elif len(matches) > 1:
            message = t(
                "Duplicate stream names. Stop extras and rescan.",
                "发现同名流，请关闭多余的流后重新扫描。",
            )
        elif matches:
            _, count, hz = matches[0]
            message = t(f"{count} channels at {hz:g} Hz", f"{count} 通道，{hz:g} Hz")
        elif self._sources == []:
            message = t(
                "No streams found. Check the connector and scan again.",
                "未发现数据流，请检查连接器并重新扫描。",
            )
        elif not name:
            message = t(
                "Enter a name or scan for streams.", "请输入流名称或扫描可用流。"
            )
        else:
            message = t(
                "The monitor will wait for this stream.", "监视器会等待此数据流。"
            )
        self._info.setText(message)
        selected = self._head.chosen
        try:
            labels = channel_labels(self.label_pattern, selected)
            if selected:
                n = len(selected)
                heading = t(
                    f"Input order   ·   {n} selected", f"输入顺序　已选 {n} 个电极"
                )
            else:
                heading = t("Select at least one electrode.", "请至少选择一个电极。")
        except ValueError:
            labels = []
            heading = t(
                "Use {n} once or enter {name}.", "请使用一个 {n}，或输入 {name}。"
            )
        rows = [f"{label}  →  {ch}" for label, ch in zip(labels, selected)]
        if rows != [self._list.item(i).text() for i in range(self._list.count())]:
            self._list.clear()
            self._list.addItems(rows)
            if self._head.isVisible():
                self._list.scrollToBottom()
        self._count.setText(heading)
        self._save.setEnabled(
            bool(
                name
                and labels
                and self._confirm.isChecked()
                and len(matches) <= 1
                and not busy
            )
        )

    def _open_demo(self):
        self.demo = True
        self.accept()


STYLE = """
QDialog { background: #f6f9fb; }
QWidget { color: #1b3448; font-size: 14px; }
QLabel#title { font-size: 23px; font-weight: bold; }
QLabel#field { font-weight: bold; }
QLabel#hint { font-size: 13px; color: #425f74; }
QComboBox, QListWidget, QPushButton {
    background: white; border: 1px solid #bbcbd5; border-radius: 5px; padding: 5px 9px;
}
QComboBox QLineEdit, QComboBox QAbstractItemView {
    background: white; color: #1b3448;
    selection-background-color: #096e73; selection-color: white;
}
QListWidget { alternate-background-color: #eef4f7; padding: 2px; }
QListWidget::item { padding: 0 9px; }
QPushButton { padding: 7px 13px; font-weight: bold; }
QPushButton:hover { background: #e1f1f2; }
QPushButton#start { background: #096e73; border-color: #096e73; color: white; padding: 9px 23px; }
QPushButton#start:hover { background: #03565b; }
QPushButton:disabled, QPushButton#start:disabled { color: #516579; background: #dfe7ee; border-color: #dfe7ee; }
QComboBox:focus, QPushButton:focus { border: 1px solid #167c89; }
"""
