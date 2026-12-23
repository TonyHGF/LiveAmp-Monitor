"""Outputs: active issues as chips, then the running log (the same lines as the file)."""

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from online.display.monitor.colors import OK_COLOR, issue_color
from online.display.monitor.texts import text

LOG_VISIBLE_LINES = 6
MAX_CHIPS = 8  # more would widen the window; the rest are counted in "+N"
CHIP_STYLE = "color: white; background: {color}; border-radius: 4px; padding: 1px 6px;"


class OutputsView(QWidget):
    """Shows `session.active_issues()` and appends new `session.log_lines`."""

    def __init__(self, session, lines_kept, language):
        super().__init__()
        self._session = session
        self._language = language
        self._shown_count = 0
        self._shown_issues = None
        self._title = QLabel()
        self._path = QLabel()
        self._chips = QHBoxLayout()
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(lines_kept)
        self._log.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        line_height = self._log.fontMetrics().lineSpacing()
        self._log.setFixedHeight(line_height * LOG_VISIBLE_LINES + 12)
        header = QHBoxLayout()
        header.addWidget(self._title)
        header.addLayout(self._chips)
        header.addStretch(1)
        header.addWidget(self._path)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(header)
        layout.addWidget(self._log)
        self.set_language(language)

    def set_language(self, language):
        """Redraw the fixed texts in `language`. Log lines stay English."""
        self._language = language
        self._title.setText(f"<b>{text(language, 'outputs')}</b>")
        self._path.setText(text(language, "log_file", path=self._session.log_path.name))
        self._path.setToolTip(str(self._session.log_path))
        self._shown_issues = None  # rebuild the "no issues" chip in the new language

    def refresh(self):
        """Append log lines written since the last refresh and update the chips."""
        count = self._session.log_count
        if count != self._shown_count:
            lines = self._session.log_lines
            new = lines[-min(count - self._shown_count, len(lines)) :]
            for line in new:
                self._log.appendPlainText(line)
            self._shown_count = count
        issues = self._session.active_issues()
        if issues != self._shown_issues:
            self._show_chips(issues)
            self._shown_issues = issues

    def _show_chips(self, issues):
        while self._chips.count():
            self._chips.takeAt(0).widget().deleteLater()
        if not issues:
            chip = QLabel(text(self._language, "no_issues"))
            chip.setStyleSheet(f"color: {OK_COLOR};")
            self._chips.addWidget(chip)
            return
        for key, severity, message in issues[:MAX_CHIPS]:
            chip = QLabel(key)
            chip.setToolTip(message)
            chip.setStyleSheet(CHIP_STYLE.format(color=issue_color(severity)))
            self._chips.addWidget(chip)
        if len(issues) > MAX_CHIPS:
            more = QLabel(f"+{len(issues) - MAX_CHIPS}")
            more.setToolTip("\n".join(message for _, _, message in issues[MAX_CHIPS:]))
            self._chips.addWidget(more)
