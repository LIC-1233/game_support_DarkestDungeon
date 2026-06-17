"""同步工具视图组件"""

from typing import TYPE_CHECKING

from PyQt6.QtCore import QModelIndex, Qt
from PyQt6.QtWidgets import (
    QHeaderView,
    QMenu,
    QTableView,
)

from .data_types import SyncStatus
from .ui_config import COLUMNS, WidthType

if TYPE_CHECKING:
    from .ui import SyncUI


class CustomTableView(QTableView):
    def __init__(self, parent: "SyncUI"):
        super().__init__(parent)
        self.parent_ui = parent
        # 记录每列的当前权重（如果是 stretch 类型）
        self.current_weights = {}
        self._lock_resize = False

        # 必须先设置 model 才能初始化，这里逻辑在 setModel 后调用
        header = self.horizontalHeader()
        assert header is not None
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.sectionResized.connect(self.on_section_resized)

    def setModel(self, model):
        super().setModel(model)
        if model:
            self.init_weights()

    def init_weights(self):
        """从模型配置中初始化原始权重"""
        total_w = 0
        for column in COLUMNS:
            if column.width_type == WidthType.STRETCH:
                total_w += column.weight

        for i, column in enumerate(COLUMNS):
            if column.width_type == WidthType.STRETCH:
                if total_w > 0:
                    self.current_weights[i] = column.weight / total_w
                else:
                    self.current_weights[i] = 0

    def on_section_resized(self, index: int, old_size, new_size):
        """核心逻辑：用户拖动时，邻近列补偿，并更新权重"""
        model = self.model()
        if self._lock_resize or not model:
            return

        column = COLUMNS[index]
        if column.width_type == WidthType.FIXED:
            # 如果是固定列，不允许用户改变宽度（强行回弹）
            self._lock_resize = True
            self.setColumnWidth(index, column.default_width)
            self._lock_resize = False
            return

        # 计算宽度增量
        delta = new_size - old_size

        # 寻找右侧第一个 stretch 列进行补偿
        target_idx = -1
        for i in range(index + 1, model.columnCount()):
            if COLUMNS[i].width_type == WidthType.STRETCH:
                target_idx = i
                break

        if target_idx != -1:
            self._lock_resize = True
            target_new_w = self.columnWidth(target_idx) - delta
            min_w = COLUMNS[target_idx].min_width

            if target_new_w > min_w:
                self.setColumnWidth(target_idx, target_new_w)
            else:
                # 右侧列不够扣了，限制当前列的增长
                adjusted_new_w = old_size + (self.columnWidth(target_idx) - min_w)
                self.setColumnWidth(index, adjusted_new_w)
                self.setColumnWidth(target_idx, min_w)
            self._lock_resize = False

        # 拖动完成后，必须根据当前像素宽度更新权重，否则下一次 resizeEvent 会重置比例
        self.update_weights_from_actual_widths()

    def update_weights_from_actual_widths(self):
        """根据当前像素占比，反推权重"""
        stretch_indices = [
            i for i in range(len(COLUMNS)) if COLUMNS[i].width_type == WidthType.STRETCH
        ]
        total_stretch_px = sum(self.columnWidth(i) for i in stretch_indices)

        if total_stretch_px > 0:
            for i in stretch_indices:
                self.current_weights[i] = self.columnWidth(i) / total_stretch_px

    def resizeEvent(self, e):
        """窗口缩放时，应用 current_weights"""
        super().resizeEvent(e)
        self.apply_stretch_layout()

    def apply_stretch_layout(self):
        viewport = self.viewport()
        if not self.model() or not self.current_weights or not viewport:
            return

        self._lock_resize = True
        total_width = viewport.width()

        # 计算固定列占用的空间
        fixed_sum = 0
        stretch_indices: list[int] = []
        for i, info in enumerate(COLUMNS):
            if info.width_type == WidthType.FIXED:
                self.setColumnWidth(i, info.default_width)
                fixed_sum += info.default_width
            else:
                stretch_indices.append(i)

        # 分配剩余空间
        available_w = total_width - fixed_sum
        if available_w > 0:
            used_w = 0
            for i in stretch_indices[:-1]:  # 最后一列前
                w = int(available_w * self.current_weights[i])
                min_w = COLUMNS[i].min_width
                final_w = max(w, min_w)
                self.setColumnWidth(i, final_w)
                used_w += final_w

            # 最后一列填满余缺，防止精度丢失出现缝隙
            if stretch_indices:
                last_idx = stretch_indices[-1]
                self.setColumnWidth(last_idx, max(0, available_w - used_w))

        self._lock_resize = False

    def contextMenuEvent(self, a0):
        if not self.model():
            return
        if not a0:
            return
        index = self.indexAt(a0.pos())
        if not index.isValid():
            return

        menu = QMenu(self)
        set_synced_action = menu.addAction("设为[已就绪]")

        if set_synced_action:
            set_synced_action.triggered.connect(
                lambda: self.on_set_status(index, SyncStatus.SYNCED)
            )
            set_synced_action.setWhatsThis("将此 Mod 标记为已就绪")

        model = self.model()
        if model:
            data = model.data(index, Qt.ItemDataRole.UserRole)
            if (
                data
                and set_synced_action
                and data.mo_info.sync_status
                not in [SyncStatus.UPDATEABLE, SyncStatus.SYNCABLE]
            ):
                set_synced_action.setEnabled(False)
                set_synced_action.setWhatsThis(
                    "只有可同步或可更新的 Mod 才能标记为已就绪"
                )

        menu.exec(a0.globalPos())

    def on_set_status(self, index: QModelIndex, status: SyncStatus):
        model = self.model()
        if not model:
            return
        data = model.data(index, Qt.ItemDataRole.UserRole)  # 获取当前行数据
        self.parent_ui._manager.update_status(data, status)
        self.parent_ui._refresh_source_row(index, status_changed=True)
