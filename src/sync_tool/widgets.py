"""小组件:Toast 提示、状态过滤条。"""

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from . import theme
from .data import SyncStatus
from .models import STATUS_LABELS

STATUS_ORDER = [
    SyncStatus.SYNCABLE,
    SyncStatus.UPDATEABLE,
    SyncStatus.OUTDATED,
    SyncStatus.SYNCFAILED,
    SyncStatus.SYNCED,
]


class Toast(QLabel):
    """顶部滑入、自动淡出的非阻塞提示(替代信息类 QMessageBox)。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)
        self._anim: QPropertyAnimation | None = None

    def show_message(self, text: str, msec: int = 2400):
        self._anim = None  # 取消上一次未完成的淡出
        self.setText(text)
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None:
            x = (parent.width() - self.width()) // 2
            self.move(max(10, x), 12)
        self._effect.setOpacity(1.0)
        self.show()
        self.raise_()
        QTimer.singleShot(msec, self._fade_out)

    def _fade_out(self):
        if not self.isVisible():
            return
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(350)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutQuad)
        self._anim.finished.connect(self.hide)
        self._anim.start()


class StatusFilterBar(QWidget):
    """状态过滤条:每个状态一个可点击 chip(单选、可取消)。"""

    filter_changed = pyqtSignal(object)  # SyncStatus | None

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._buttons: dict[SyncStatus, QPushButton] = {}
        for status in STATUS_ORDER:
            btn = QPushButton(self)
            btn.setObjectName("chip")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda checked, s=status: self._on_chip(s))
            self._buttons[status] = btn
            layout.addWidget(btn)
        layout.addStretch()

        # chip 状态色:文字与选中描边跟状态色走
        t = theme.current()
        for status, btn in self._buttons.items():
            color = t.status.get(status)
            if color:
                btn.setStyleSheet(
                    f"QPushButton#chip {{ color: {color.fg}; }}"
                    f"QPushButton#chip:checked {{ border-color: {color.fg}; }}"
                )

    def _on_chip(self, status: SyncStatus):
        if self._buttons[status].isChecked():  # 刚激活 → 单选切换
            for s, btn in self._buttons.items():
                btn.setChecked(s == status)
            self.filter_changed.emit(status)
        else:  # 再点一次取消
            self.filter_changed.emit(None)

    def active_filter(self) -> SyncStatus | None:
        for s, btn in self._buttons.items():
            if btn.isChecked():
                return s
        return None

    def update_counts(self, counts: dict[SyncStatus, int]):
        for status, btn in self._buttons.items():
            n = counts.get(status, 0)
            btn.setText(f"{STATUS_LABELS[status]} {n}")
            # 数量为 0 的状态隐藏(激活中的除外),减少噪音
            btn.setVisible(n > 0 or btn.isChecked())

    def refresh_theme(self):
        t = theme.current()
        for status, btn in self._buttons.items():
            color = t.status.get(status)
            if color:
                btn.setStyleSheet(
                    f"QPushButton#chip {{ color: {color.fg}; }}"
                    f"QPushButton#chip:checked {{ border-color: {color.fg}; }}"
                )
