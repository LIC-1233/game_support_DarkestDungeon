"""同步工具视图组件(左侧列表 + 右侧详情)。"""

from typing import TYPE_CHECKING

from PyQt6.QtCore import QModelIndex, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QListView, QMenu, QMessageBox, QStyledItemDelegate, QStyle

from . import theme
from .data import ModSyncInfo2, SyncStatus
from .models import STATUS_LABELS

if TYPE_CHECKING:
    from .ui import SyncUI

STATUS_DOT = {
    SyncStatus.SYNCABLE: "●",
    SyncStatus.UPDATEABLE: "●",
    SyncStatus.OUTDATED: "●",
    SyncStatus.SYNCED: "○",
    SyncStatus.SYNCFAILED: "✕",
}


class ModListDelegate(QStyledItemDelegate):
    """自绘行:左状态色条 + 状态圆点 + 名称/状态两行。

    相比 setIndexWidget,delegate 无滚动重建开销,行高也更紧凑。
    """

    DOT_SIZE = 10
    BAR_WIDTH = 3
    H_PAD = 10

    def __init__(self, parent=None):
        super().__init__(parent)
        self._row_height = 56

    def paint(self, painter: QPainter | None, option, index):
        item: ModSyncInfo2 | None = index.data(Qt.ItemDataRole.UserRole)
        if item is None or painter is None:
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect
        t = theme.current()
        status = item.mo_info.sync_status
        color = t.status.get(status, theme.StatusColor(t.text_secondary, t.panel_bg))

        # 背景:普通/hover/选中
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected:
            painter.fillRect(rect, QColor(t.panel_selected))
        elif hovered:
            painter.fillRect(rect, QColor(t.panel_hover))
        else:
            painter.fillRect(rect, QColor(t.panel_bg))

        # 左侧状态色条(色弱可辨的行级线索)
        painter.fillRect(
            rect.left(), rect.top(), self.BAR_WIDTH, rect.height(), QColor(color.fg)
        )

        # 状态圆点
        dot_y = rect.top() + 17
        painter.setPen(QPen(QColor(color.fg)))
        font = QFont(option.font)
        font.setPixelSize(self.DOT_SIZE + 4)
        painter.setFont(font)
        painter.drawText(
            rect.left() + self.H_PAD,
            dot_y - self.DOT_SIZE,
            self.DOT_SIZE * 2,
            self.DOT_SIZE * 2,
            Qt.AlignmentFlag.AlignCenter,
            STATUS_DOT.get(status, "●"),
        )

        # 名称(主行)
        text_left = rect.left() + self.H_PAD + self.DOT_SIZE + 10
        name_font = QFont(option.font)
        name_font.setBold(True)
        painter.setFont(name_font)
        painter.setPen(QPen(QColor(t.text_primary)))
        painter.drawText(
            text_left,
            rect.top() + 4,
            rect.width() - text_left - self.H_PAD,
            22,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            item.mo_info.name,
        )

        # 状态 + 源名称(副行)
        sub_font = QFont(option.font)
        sub_font.setPixelSize(sub_font.pixelSize() if sub_font.pixelSize() > 0 else 16)
        painter.setFont(sub_font)
        source_name = item.source_info.name if item.source_info else "无源"
        sub_text = f"{STATUS_LABELS.get(status, status.name)} · {source_name}"
        sub_color = t.text_secondary if status == SyncStatus.SYNCED else color.fg
        painter.setPen(QPen(QColor(sub_color)))
        painter.drawText(
            text_left,
            rect.top() + 28,
            rect.width() - text_left - self.H_PAD,
            20,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            sub_text,
        )
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, self._row_height)


class ModListView(QListView):
    """左侧 mod 列表。"""

    def __init__(self, parent: "SyncUI"):
        super().__init__(parent)
        self.parent_ui = parent
        self.setItemDelegate(ModListDelegate(self))
        self.setMouseTracking(True)  # hover 高亮
        self.setSelectionMode(QListView.SelectionMode.SingleSelection)
        self.setUniformItemSizes(True)

    def contextMenuEvent(self, a0):
        if not self.model() or not a0:
            return
        index = self.indexAt(a0.pos())
        if not index.isValid():
            return

        menu = QMenu(self)
        action = menu.addAction("设为[已就绪]")
        if action:
            action.triggered.connect(lambda: self.on_set_status(index))
        menu.exec(a0.globalPos())

    def on_set_status(self, index: QModelIndex):
        data = index.data(Qt.ItemDataRole.UserRole)
        if data is None:
            return
        # 状态迁移与持久化全部走 controller;失败面向用户提示
        error = self.parent_ui.controller.mark_synced(data)
        if error:
            QMessageBox.warning(self, "操作失败", error)
