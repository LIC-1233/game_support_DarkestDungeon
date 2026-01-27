from dataclasses import dataclass
from pathlib import Path

import mobase
from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QHeaderView,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .config import ASSETS_PATH


@dataclass
class A:
    id: str
    icon1: str | Path
    name1: str
    describe1: str
    path1: Path
    icon2: str | Path
    name2: str
    describe2: str
    path2: Path


class SyncTableModel(QAbstractTableModel):
    # 定义字段映射和表头标签，包括宽度设置
    COLUMN_MAPPING = {
        "id": {
            "field": "id",
            "header": "ID",
            "width_type": "fixed",
            "default_width": 60,
            "min_width": 40,
        },
        "icon1": {
            "field": "icon1",
            "header": "源图标",
            "width_type": "fixed",
            "default_width": 80,
            "min_width": 60,
        },
        "name1": {
            "field": "name1",
            "header": "源名称",
            "width_type": "stretch",
            "default_width": 120,
            "min_width": 80,
            "weight": 1.0,
        },
        "describe1": {
            "field": "describe1",
            "header": "源描述",
            "width_type": "stretch",
            "default_width": 150,
            "min_width": 100,
            "weight": 1.25,
        },
        "path1": {
            "field": "path1",
            "header": "源路径",
            "width_type": "stretch",
            "default_width": 200,
            "min_width": 120,
            "weight": 1.67,
        },
        "icon2": {
            "field": "icon2",
            "header": "目标图标",
            "width_type": "fixed",
            "default_width": 80,
            "min_width": 60,
        },
        "name2": {
            "field": "name2",
            "header": "目标名称",
            "width_type": "stretch",
            "default_width": 120,
            "min_width": 80,
            "weight": 1.0,
        },
        "describe2": {
            "field": "describe2",
            "header": "目标描述",
            "width_type": "stretch",
            "default_width": 150,
            "min_width": 100,
            "weight": 1.25,
        },
        "path2": {
            "field": "path2",
            "header": "目标路径",
            "width_type": "stretch",
            "default_width": 200,
            "min_width": 120,
            "weight": 1.67,
        },
    }

    # 定义显示的列顺序
    DISPLAY_COLUMNS = [
        "id",
        "icon1",
        "name1",
        "describe1",
        "path1",
        "icon2",
        "name2",
        "describe2",
        "path2",
    ]

    def __init__(self, data, parent=None):
        super().__init__(parent)
        self._data = data
        self._headers = [
            self.COLUMN_MAPPING[col]["header"] for col in self.DISPLAY_COLUMNS
        ]

    def rowCount(self, parent=QModelIndex()):
        return len(self._data)

    def columnCount(self, parent=QModelIndex()):
        return len(self.DISPLAY_COLUMNS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None

        row, col = index.row(), index.column()
        item = self._data[row]

        # 获取对应列的字段名
        field_key = self.DISPLAY_COLUMNS[col]
        field_name = self.COLUMN_MAPPING[field_key]["field"]

        if role == Qt.ItemDataRole.UserRole:
            # 返回整个数据项用于外部使用
            return item
        elif role == Qt.ItemDataRole.DisplayRole:
            # 对于文本显示，返回对应的字段值
            value = getattr(item, field_name)
            # 如果是路径对象，转换为字符串
            if isinstance(value, Path):
                return str(value)
            # 如果是路径字符串，也可以截取文件名
            elif field_name.endswith("1") or field_name.endswith("2"):
                if isinstance(value, str) and field_name.startswith("icon"):
                    return ""  # 图标列不需要文字显示，因为会显示图标
                elif isinstance(value, str):
                    return value
            return str(value)
        elif role == Qt.ItemDataRole.DecorationRole and "icon" in field_name:
            # 对于图标列，返回图标
            icon_path = getattr(item, field_name)
            if isinstance(icon_path, str):
                pixmap = QPixmap(icon_path).scaled(
                    32,
                    32,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            else:
                pixmap = icon_path.scaled(
                    32,
                    32,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            return pixmap

        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
        ):
            return self._headers[section]
        return None

    def flags(self, index):
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable


class CustomTableView(QTableView):
    def __init__(self, parent=None):
        super().__init__(parent)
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
        for col_key in SyncTableModel.DISPLAY_COLUMNS:
            info = SyncTableModel.COLUMN_MAPPING[col_key]
            if info["width_type"] == "stretch":
                total_w += info.get("weight", 1.0)

        for i, col_key in enumerate(SyncTableModel.DISPLAY_COLUMNS):
            info = SyncTableModel.COLUMN_MAPPING[col_key]
            if info["width_type"] == "stretch":
                self.current_weights[i] = info.get("weight", 1.0) / total_w

    def on_section_resized(self, index, old_size, new_size):
        """核心逻辑：用户拖动时，邻近列补偿，并更新权重"""
        if self._lock_resize or not self.model():
            return

        col_key = SyncTableModel.DISPLAY_COLUMNS[index]
        if SyncTableModel.COLUMN_MAPPING[col_key]["width_type"] == "fixed":
            # 如果是固定列，不允许用户改变宽度（强行回弹）
            self._lock_resize = True
            self.setColumnWidth(
                index, SyncTableModel.COLUMN_MAPPING[col_key]["default_width"]
            )
            self._lock_resize = False
            return

        # 计算宽度增量
        delta = new_size - old_size

        # 寻找右侧第一个 stretch 列进行补偿
        target_idx = -1
        for i in range(index + 1, self.model().columnCount()):
            if (
                SyncTableModel.COLUMN_MAPPING[SyncTableModel.DISPLAY_COLUMNS[i]][
                    "width_type"
                ]
                == "stretch"
            ):
                target_idx = i
                break

        if target_idx != -1:
            self._lock_resize = True
            target_new_w = self.columnWidth(target_idx) - delta
            min_w = SyncTableModel.COLUMN_MAPPING[
                SyncTableModel.DISPLAY_COLUMNS[target_idx]
            ]["min_width"]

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
            i
            for i, k in enumerate(SyncTableModel.DISPLAY_COLUMNS)
            if SyncTableModel.COLUMN_MAPPING[k]["width_type"] == "stretch"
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
        if not self.model() or not self.current_weights:
            return

        self._lock_resize = True
        total_width = self.viewport().width()

        # 计算固定列占用的空间
        fixed_sum = 0
        stretch_indices = []
        for i, col_key in enumerate(SyncTableModel.DISPLAY_COLUMNS):
            info = SyncTableModel.COLUMN_MAPPING[col_key]
            if info["width_type"] == "fixed":
                self.setColumnWidth(i, info["default_width"])
                fixed_sum += info["default_width"]
            else:
                stretch_indices.append(i)

        # 分配剩余空间
        available_w = total_width - fixed_sum
        if available_w > 0:
            used_w = 0
            for i in stretch_indices[:-1]:  # 最后一列前
                w = int(available_w * self.current_weights[i])
                min_w = SyncTableModel.COLUMN_MAPPING[
                    SyncTableModel.DISPLAY_COLUMNS[i]
                ]["min_width"]
                final_w = max(w, min_w)
                self.setColumnWidth(i, final_w)
                used_w += final_w

            # 最后一列填满余缺，防止精度丢失出现缝隙
            if stretch_indices:
                last_idx = stretch_indices[-1]
                self.setColumnWidth(last_idx, max(0, available_w - used_w))

        self._lock_resize = False


class DarkestDungeonTool(mobase.IPluginTool):
    def __init__(self):
        super().__init__()
        self._widget = None

    def init(self, organizer):
        self._organizer = organizer
        return True

    def name(self):
        return "Darkest Dungeon Mod Sync Tool"

    def author(self):
        return "LIC"

    def description(self):
        return "A Mod Sync tool for Darkest Dungeon"

    def icon(self):
        return QIcon(str((ASSETS_PATH / "sync_tool_icon.png").absolute()))

    def version(self):
        return mobase.VersionInfo(1, 0, 0, 0)

    def isActive(self):
        return True

    def settings(self):
        return []

    def displayName(self):
        return "DD Mod Sync Tool"

    def tooltip(self):
        return "Darkest Dungeon Mod Sync Tool"

    def display(self):
        if self._widget is None:
            self._widget = QWidget()
            self._widget.setWindowTitle("DD Tool Window")
            self._widget.resize(1200, 600)  # 设置窗口大小

            sample_data = [
                A(
                    "1",
                    "E:/Games/MO2_2.5.3b_地牢_新/plugins/game_support_DarkestDungeon/assets/currency.blueprint.icon.png",
                    "名称1-A",
                    "描述1-A",
                    Path(
                        "E:/Games/MO2_2.5.3b_地牢_新/plugins/game_support_DarkestDungeon/assets/currency.blueprint.icon.png"
                    ),
                    "E:/Games/MO2_2.5.3b_地牢_新/plugins/game_support_DarkestDungeon/assets/currency.bust.icon.png",
                    "名称2-A",
                    "描述2-A",
                    Path(
                        "E:/Games/MO2_2.5.3b_地牢_新/plugins/game_support_DarkestDungeon/assets/currency.bust.icon.png"
                    ),
                ),
                A(
                    "12973569",
                    "E:/Games/MO2_2.5.3b_地牢_新/plugins/game_support_DarkestDungeon/assets/currency.crest.icon.png",
                    "名称1-B",
                    "描述1-B很长很长可能需要换行",
                    Path(
                        "E:/Games/MO2_2.5.3b_地牢_新/plugins/game_support_DarkestDungeon/assets/currency.crest.icon.png"
                    ),
                    "E:/Games/MO2_2.5.3b_地牢_新/plugins/game_support_DarkestDungeon/assets/currency.deed.icon.png",
                    "名称2-B",
                    "描述2-B",
                    Path(
                        "E:/Games/MO2_2.5.3b_地牢_新/plugins/game_support_DarkestDungeon/assets/currency.deed.icon.png"
                    ),
                ),
            ]

            layout = QVBoxLayout()

            # 创建自定义表格视图和模型
            self.table = CustomTableView()
            self.model = SyncTableModel(sample_data)
            self.table.setModel(self.model)

            # 设置表头和其他属性
            header = self.table.horizontalHeader()
            assert header is not None
            header.setSectionsMovable(True)  # 允许拖动列标题来移动列
            header.setSectionResizeMode(
                QHeaderView.ResizeMode.Interactive
            )  # 交互式调整列宽
            self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
            self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
            self.table.setAlternatingRowColors(True)
            self.table.setStyleSheet("""
                QTableView {
                    gridline-color: #e0e0e0;
                    font-family: Microsoft YaHei, sans-serif;
                    font-size: 12px;
                    alternate-background-color: #f0f0f0;
                }
                QTableView::item {
                    padding: 10px;
                    margin: 2px;
                }
            """)
            # 设置行高以适应内容
            self.table.verticalHeader().setDefaultSectionSize(60)

            label = QLabel("Darkest Dungeon MOD同步工具窗口")
            btn_close = QPushButton("关闭")
            btn_close.clicked.connect(self._widget.close)

            layout.addWidget(label)
            layout.addWidget(self.table)
            layout.addWidget(btn_close)
            self._widget.setLayout(layout)

        self._widget.show()
        self._widget.raise_()
        self._widget.activateWindow()
