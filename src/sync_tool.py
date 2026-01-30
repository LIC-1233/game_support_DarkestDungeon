import os
import re
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

import mobase
from PyQt6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    Qt,
    QThread,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QIcon, QImage, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .config import (
    ASSETS_PATH,
    SYNC_TOOL_CHECKBOX_STYLE,
    SYNC_TOOL_CLOSE_BUTTON_STYLE,
    SYNC_TOOL_SYNC_BUTTON_STYLE,
    SYNC_TOOL_TABLE_STYLE,
    SYNC_TOOL_WINDOW_TITLE_STYLE,
)
from .game import DarkestDungeonGame
from .game_basic import DarkestDungeonGameBasic
from .utils.instance_manager import Registry, managed
from .utils.logger import logger
from .utils.steam_utils import find_workshop_data, find_workshop_path


# ==========================================
# 后台同步工作线程
# ==========================================
class SyncWorker(QThread):
    # 信号定义
    progress_total = pyqtSignal(int, int)  # (当前处理的文件夹序号, 文件夹总数)
    progress_current = pyqtSignal(int, int)  # (当前文件序号, 当前文件夹文件总数)
    status_msg = pyqtSignal(str)  # 状态栏文字
    finished_all = pyqtSignal()  # 全部完成
    error_occurred = pyqtSignal(str)  # 错误信息

    def __init__(self, tasks: list[tuple[Path, Path]]):
        """
        tasks: list of tuple (source_path: Path, dest_path: Path)
        """
        super().__init__()
        self.tasks = tasks
        self._is_cancelled = False

    def run(self):
        total_folders = len(self.tasks)

        for i, (src, dst) in enumerate(self.tasks):
            if self._is_cancelled:
                break

            self.progress_total.emit(i, total_folders)

            # 1. 检查源路径
            if not src.exists():
                self.error_occurred.emit(f"源路径不存在: {src}")
                continue

            try:
                # 2. 统计文件总数（用于下方进度条）
                self.status_msg.emit(f"正在分析: {src.name} ...")
                all_files = [f for f in src.rglob("*") if f.is_file()]
                total_files = len(all_files)
                self.progress_current.emit(0, total_files)

                # 3. 创建目标根目录
                if not dst.exists():
                    dst.mkdir(parents=True, exist_ok=True)

                # 4. 开始复制
                for file_idx, file_path in enumerate(all_files):
                    if self._is_cancelled:
                        break

                    # 计算相对路径，以便在目标处保持结构
                    rel_path = file_path.relative_to(src)
                    if (
                        rel_path == Path("modfiles.txt")
                        or rel_path == Path("preview_icon.png")
                        or rel_path == Path("project.xml")
                    ):
                        target_file = dst / f"{rel_path.name}.mohidden"
                    else:
                        target_file = dst / rel_path

                    self.status_msg.emit(f"正在复制: {rel_path.name}")

                    # 确保目标子文件夹存在
                    if not target_file.parent.exists():
                        target_file.parent.mkdir(parents=True, exist_ok=True)

                    # 复制文件 (copy2 保留元数据)
                    shutil.copy2(file_path, target_file)

                    # 更新文件进度条
                    self.progress_current.emit(file_idx + 1, total_files)

                    # 稍微sleep一下让UI刷新更丝滑（可选，文件极小时防止太快看不到）
                    # time.sleep(0.001)

            except Exception as e:
                self.error_occurred.emit(f"复制出错: {str(e)}")
                return

        self.progress_total.emit(total_folders, total_folders)
        self.status_msg.emit("同步完成")
        self.finished_all.emit()

    def cancel(self):
        self._is_cancelled = True


# ==========================================
# 同步进度窗口
# ==========================================
class SyncProgressDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("同步进度")
        self.resize(500, 200)
        self.setModal(True)  # 模态窗口，阻塞父窗口交互

        layout = QVBoxLayout()

        # 总进度（队列进度）
        self.lbl_total = QLabel("总进度 (文件夹队列):")
        self.bar_total = QProgressBar()
        layout.addWidget(self.lbl_total)
        layout.addWidget(self.bar_total)

        # 当前进度（文件进度）
        self.lbl_current = QLabel("当前任务:")
        self.bar_current = QProgressBar()
        layout.addWidget(self.lbl_current)
        layout.addWidget(self.bar_current)

        # 状态信息
        self.lbl_status = QLabel("准备就绪...")
        self.lbl_status.setStyleSheet("color: #666;")
        layout.addWidget(self.lbl_status)

        # 取消按钮
        self.btn_cancel = QPushButton("取消")
        layout.addWidget(self.btn_cancel)

        self.setLayout(layout)

        # 连接取消信号
        self.worker = None
        self.btn_cancel.clicked.connect(self.on_cancel)

    def start_sync(self, tasks):
        self.worker = SyncWorker(tasks)

        # 连接信号
        self.worker.progress_total.connect(self.update_total)
        self.worker.progress_current.connect(self.update_current)
        self.worker.status_msg.connect(self.lbl_status.setText)
        self.worker.finished_all.connect(self.accept)  # 完成后关闭窗口
        self.worker.error_occurred.connect(self.on_error)

        self.worker.start()

    def update_total(self, current, total):
        self.bar_total.setMaximum(total)
        self.bar_total.setValue(current)
        self.lbl_total.setText(f"总进度 ({current}/{total}):")

    def update_current(self, current, total):
        self.bar_current.setMaximum(total)
        self.bar_current.setValue(current)

    def on_cancel(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.lbl_status.setText("正在取消...")
            self.worker.wait()
        self.reject()

    def on_error(self, msg):
        QMessageBox.critical(self, "错误", msg)
        self.reject()


class SyncStatus(Enum):
    SYNCABLE = auto()  # 没有对应mod，需要同步
    UPDATEABLE = auto()  # 有对应mod，需要更新
    SYNCED = auto()  # 有对应mod，已同步，无更新
    SYNCFAILED = auto()  # 同步失败


@dataclass
class ModSyncInfo:
    id: str
    icon1: Path | None = None
    name1: str | None = ""
    describe1: str | None = ""
    path1: Path | None = None
    timeupdated1: int | None = None
    icon2: Path | None = None
    name2: str | None = ""
    describe2: str | None = ""
    path2: Path | None = None
    timeupdated2: int | None = None
    isworkshop: bool = False
    status: SyncStatus = SyncStatus.SYNCED
    _cached_pixmap1: QPixmap | None = None  # 缓存源图标
    _cached_pixmap2: QPixmap | None = None  # 缓存目标图标
    _cached_pixmap2_gray: QPixmap | None = None  # 缓存目标图标（置灰状态）

    def update(self, **kwargs):
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
                # 如果路径改变了，清空缓存以便重新加载
                if key in ["icon1", "icon2", "status"]:
                    if key == "icon1":
                        self._cached_pixmap1 = None
                    if key == "icon2":
                        self._cached_pixmap2 = None
                    if key == "status":
                        self._cached_pixmap2_gray = None
            else:
                raise AttributeError(f"ModSyncInfo 没有属性: {key}")


class ColumnType(Enum):
    TEXT = auto()  # 普通文本/ID
    PATH = auto()  # 路径对象
    ICON = auto()  # 图标显示
    ACTION = auto()  # 操作按钮（数据层返回空）


class WidthType(Enum):
    FIXED = auto()  # 固定宽度
    STRETCH = auto()  # 拉伸宽度


@dataclass
class ColumnDefinition:
    field: str
    header: str
    col_type: ColumnType
    width_type: WidthType = WidthType.STRETCH  # "fixed" or "stretch"
    default_width: int = 100
    min_width: int = 60
    weight: float = 1.0


class SyncTableModel(QAbstractTableModel):
    # 定义字段映射和表头标签，包括宽度设置
    COLUMNS = [
        ColumnDefinition("id", "ID", ColumnType.TEXT, WidthType.FIXED, 90),
        ColumnDefinition("icon1", "源图标", ColumnType.ICON, WidthType.FIXED, 140),
        ColumnDefinition("name1", "源名称", ColumnType.TEXT, WidthType.STRETCH),
        ColumnDefinition(
            "describe1", "源描述", ColumnType.TEXT, WidthType.STRETCH, weight=1.25
        ),
        ColumnDefinition(
            "path1", "源路径", ColumnType.PATH, WidthType.STRETCH, weight=1.67
        ),
        ColumnDefinition("action", "操作", ColumnType.ACTION, WidthType.FIXED, 95),
        ColumnDefinition("icon2", "目标图标", ColumnType.ICON, WidthType.FIXED, 140),
        ColumnDefinition("name2", "目标名称", ColumnType.TEXT, WidthType.STRETCH),
        ColumnDefinition(
            "describe2", "目标描述", ColumnType.TEXT, WidthType.STRETCH, weight=1.25
        ),
        ColumnDefinition(
            "path2", "目标路径", ColumnType.PATH, WidthType.STRETCH, weight=1.67
        ),
    ]
    _ID_TO_CONFIG = {c.field: c for c in COLUMNS}
    _INDEX_TO_ID = {i: c.field for i, c in enumerate(COLUMNS)}
    _ID_TO_INDEX = {c.field: i for i, c in enumerate(COLUMNS)}

    def __init__(self, data: list[ModSyncInfo], parent=None):
        super().__init__(parent)
        self._data = data
        self._headers = [col.header for col in self.COLUMNS]

    def rowCount(self, parent=QModelIndex()):
        return len(self._data)

    def columnCount(self, parent=QModelIndex()):
        return len(self.COLUMNS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None

        row, col = index.row(), index.column()
        item = self._data[row]
        column = self.COLUMNS[col]
        is_target_side = "2" in column.field  # 判断是否属于目标列 (MO2 侧)

        if role == Qt.ItemDataRole.UserRole:
            return item

        # 特殊处理 Action 列
        if column.col_type == ColumnType.ACTION:
            return None  # 按钮通过 setIndexWidget 添加，此处不需要返回数据

        # --- 1. 处理字体颜色 (ForegroundRole) ---
        if role == Qt.ItemDataRole.ForegroundRole and is_target_side:
            if item.status == SyncStatus.SYNCABLE:
                return QColor(128, 128, 128)  # 灰色
            elif item.status == SyncStatus.UPDATEABLE:
                return QColor(46, 204, 113)  # 绿色 (Modern Emerald)
            return None

        # --- 2. 处理文字/显示内容 ---
        if role == Qt.ItemDataRole.DisplayRole:
            if column.col_type == ColumnType.ICON:
                return ""
            value = getattr(item, column.field)
            if value is None:
                # 如果是同步状态，目标侧显示占位符
                if is_target_side and item.status == SyncStatus.SYNCABLE:
                    return "(等待同步...)"
                return ""
            return str(value)

        # --- 3. 处理图标 (优化核心) ---
        elif (
            role == Qt.ItemDataRole.DecorationRole
            and column.col_type == ColumnType.ICON
        ):
            # 目标列 (右侧)
            if is_target_side:
                if item._cached_pixmap2:
                    return item._cached_pixmap2

                # 缓存未命中，开始加载
                icon_path = item.icon2
                # 如果是 Syncable 状态且没有 icon2 (通常也没有)，使用 icon1 作为灰度基底
                if item.status == SyncStatus.SYNCABLE and not icon_path:
                    icon_path = item.icon1

                pixmap = self._load_and_scale_icon(icon_path)

                # 如果需要置灰
                if item.status == SyncStatus.SYNCABLE:
                    pixmap = self._make_pixmap_grayscale(pixmap)

                item._cached_pixmap2 = pixmap
                return pixmap

            # 源列 (左侧)
            else:
                if item._cached_pixmap1:
                    return item._cached_pixmap1

                pixmap = self._load_and_scale_icon(item.icon1)
                item._cached_pixmap1 = pixmap
                return pixmap

        return None

    def _load_and_scale_icon(self, path: Path | str | None) -> QPixmap:
        """从磁盘加载并缩放，如果失败返回空 Pixmap"""
        if not path:
            return QPixmap()

        path_obj = Path(path)
        if not path_obj.exists():
            return QPixmap()

        pixmap = QPixmap(str(path_obj))
        if pixmap.isNull():
            return QPixmap()

        # 统一缩放到 128x128
        return pixmap.scaled(
            128,
            128,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    def _make_pixmap_grayscale(self, pixmap: QPixmap) -> QPixmap:
        """
        使用 Qt 原生方法进行灰度转换 (比 Python 循环快 100 倍以上)
        """
        if pixmap.isNull():
            return pixmap

        image = pixmap.toImage()
        # 使用 Qt 内置的灰度转换格式
        grayscale_image = image.convertToFormat(QImage.Format.Format_Grayscale8)
        return QPixmap.fromImage(grayscale_image)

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
        for column in SyncTableModel.COLUMNS:
            if column.width_type == WidthType.STRETCH:
                total_w += column.weight

        for i, column in enumerate(SyncTableModel.COLUMNS):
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

        column = SyncTableModel.COLUMNS[index]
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
            if SyncTableModel.COLUMNS[i].width_type == WidthType.STRETCH:
                target_idx = i
                break

        if target_idx != -1:
            self._lock_resize = True
            target_new_w = self.columnWidth(target_idx) - delta
            min_w = SyncTableModel.COLUMNS[target_idx].min_width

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
            for i in range(len(SyncTableModel.COLUMNS))
            if SyncTableModel.COLUMNS[i].width_type == WidthType.STRETCH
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
        for i, info in enumerate(SyncTableModel.COLUMNS):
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
                min_w = SyncTableModel.COLUMNS[i].min_width
                final_w = max(w, min_w)
                self.setColumnWidth(i, final_w)
                used_w += final_w

            # 最后一列填满余缺，防止精度丢失出现缝隙
            if stretch_indices:
                last_idx = stretch_indices[-1]
                self.setColumnWidth(last_idx, max(0, available_w - used_w))

        self._lock_resize = False


class DataLoader(QThread):
    # 定义信号：任务完成时发送数据列表
    data_loaded = pyqtSignal(list)

    def __init__(self, tool_instance: "DarkestDungeonModSyncTool"):
        super().__init__()
        self.tool = tool_instance

    def run(self):
        # 在后台线程中调用“纯逻辑”的数据获取方法
        # 注意：这里千万不要操作任何 UI 控件（如 QLabel, QTable 等），否则会崩
        try:
            # 调用 tool 实例的方法获取数据
            data = self.tool.load_data_logic()
            self.data_loaded.emit(data)
        except Exception as e:
            logger.error(f"数据加载出错: {e}")
            self.data_loaded.emit([])  # 出错发个空列表防止死等


@managed
class DarkestDungeonModSyncTool(mobase.IPluginTool):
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
        # 简单防御，防止icon文件不存在导致崩溃
        icon_p = ASSETS_PATH / "sync_tool_icon.png"
        if icon_p.exists():
            return QIcon(str(icon_p.absolute()))
        return QIcon()

    def version(self):
        return mobase.VersionInfo(1, 0, 0, 0)

    def isActive(self):
        return True

    def settings(self):
        return [
            mobase.PluginSetting(
                "auto_sync_enabled", "Enable mod auto synchronization feature", False
            ),
            mobase.PluginSetting(
                "auto_update_enabled", "Enable mod auto update feature", False
            ),
        ]

    def displayName(self):
        return "DD Mod Sync Tool"

    def tooltip(self):
        return "Darkest Dungeon Mod Sync Tool"

    def display(self):
        if self._widget is None:
            self._widget = QWidget()
            self._widget.setWindowTitle("DD Mod Sync Tool")  # 标题简洁一点
            self._widget.resize(1200, 700)  # 稍微大一点

            # --- 布局初始化 ---
            layout = QVBoxLayout()
            # 设置整体边距，不要紧贴窗口边缘
            layout.setContentsMargins(20, 20, 20, 20)
            layout.setSpacing(15)

            # 标题 (保持不变)
            title_label = QLabel("Darkest Dungeon Mod Sync")
            title_label.setStyleSheet(SYNC_TOOL_WINDOW_TITLE_STYLE)

            # ===============================================
            # 设置区域 (Auto Sync & Auto Update)
            # ===============================================
            settings_layout = QHBoxLayout()
            settings_layout.setSpacing(20)  # 两个勾选框之间的间距

            # 1. 创建勾选框
            self.chk_auto_sync = QCheckBox("开启Mod自动同步 (Auto Sync)")
            self.chk_auto_update = QCheckBox("开启Mod自动更新 (Auto Update)")

            # 2. 勾选框样式
            self.chk_auto_sync.setStyleSheet(SYNC_TOOL_CHECKBOX_STYLE)
            self.chk_auto_update.setStyleSheet(SYNC_TOOL_CHECKBOX_STYLE)
            self.chk_auto_sync.setCursor(Qt.CursorShape.PointingHandCursor)
            self.chk_auto_update.setCursor(Qt.CursorShape.PointingHandCursor)

            # 3. 读取 MO2 当前设置并初始化状态
            init_sync = self._organizer.pluginSetting(self.name(), "auto_sync_enabled")
            init_update = self._organizer.pluginSetting(
                self.name(), "auto_update_enabled"
            )

            self.chk_auto_sync.setChecked(bool(init_sync))
            self.chk_auto_update.setChecked(bool(init_update))

            # 4. 绑定信号 (状态改变 -> 写回设置)
            self.chk_auto_sync.toggled.connect(self._on_auto_sync_toggled)
            self.chk_auto_update.toggled.connect(self._on_auto_update_toggled)

            # 5. 添加到布局
            settings_layout.addWidget(self.chk_auto_sync)
            settings_layout.addWidget(self.chk_auto_update)
            settings_layout.addStretch()  # 将勾选框推到左边
            # ===============================================

            # --- 核心变化区域 ---

            # A. 创建一个 Loading 标签 (默认显示)
            self.container_stack = QStackedWidget()
            self.loading_label = QLabel("正在扫描 Mod 数据，请稍候...", self._widget)
            self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.loading_label.setStyleSheet("font-size: 16px; color: #666;")

            # 创建自定义表格视图和模型
            self.table = CustomTableView()
            # 暂时不设置 Model，因为数据还没来
            self.table.setVisible(False)

            # --- 样式美化核心区域 ---

            # 1. 表格与表头样式 (Modern Flat Style)
            self.table.setShowGrid(False)  # 去除默认网格
            self.table.setAlternatingRowColors(True)
            self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
            self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)

            # 定义现代风格的 QSS

            self.table.setStyleSheet(SYNC_TOOL_TABLE_STYLE)

            # 设置表头行为
            header = self.table.horizontalHeader()
            assert header is not None
            header.setSectionsMovable(True)
            header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            header.setDefaultAlignment(
                Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
            )  # 表头左对齐
            header.setFixedHeight(40)  # 表头高度

            # 设置垂直表头（行号）不可见，更简洁
            vertical_header = self.table.verticalHeader()
            assert vertical_header is not None
            vertical_header.setVisible(False)
            # 增加行高，给内容呼吸空间
            vertical_header.setDefaultSectionSize(128)

            # 底部按钮 (保持不变)
            btn_layout = QHBoxLayout()
            btn_layout.addStretch()
            btn_close = QPushButton("关闭窗口")
            btn_close.setFixedSize(100, 36)
            btn_close.setStyleSheet(SYNC_TOOL_CLOSE_BUTTON_STYLE)
            btn_close.clicked.connect(self._widget.close)
            btn_layout.addWidget(btn_close)

            self.container_stack.addWidget(self.loading_label)  # 索引 0
            self.container_stack.addWidget(self.table)  # 索引 1
            layout.addWidget(title_label)
            layout.addLayout(settings_layout)
            layout.addWidget(self.container_stack)
            layout.addLayout(btn_layout)

            self._widget.setLayout(layout)

            # --- 启动后台线程 ---
            # 必须保存为 self 属性，否则局部变量会被垃圾回收导致线程中断
            self.loader = DataLoader(self)
            self.loader.data_loaded.connect(self.on_data_loaded)
            self.loader.start()

        self._widget.show()
        self._widget.raise_()
        self._widget.activateWindow()

    def on_data_loaded(self, data: list[ModSyncInfo]):
        # A. 隐藏 Loading，显示表格
        self.container_stack.setCurrentIndex(1)
        self.table.setVisible(True)

        # B. 初始化 Model
        self.model = SyncTableModel(data)
        self.table.setModel(self.model)

        # C. 重新绑定 Action 列的按钮 (逻辑从原来 display 搬过来)
        action_col_idx = SyncTableModel._ID_TO_INDEX["action"]
        for row in range(self.model.rowCount()):
            item = self.model._data[row]
            container_widget = QWidget()
            container_layout = QHBoxLayout(container_widget)
            container_layout.setContentsMargins(0, 0, 0, 0)
            container_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

            btn_text = "同步"
            btn_style = SYNC_TOOL_SYNC_BUTTON_STYLE
            if item.status == SyncStatus.SYNCABLE:
                btn_text = "同步"
            elif item.status == SyncStatus.UPDATEABLE:
                btn_text = "更新"
                btn_style += "QPushButton { background-color: #27ae60; }"
            elif item.status == SyncStatus.SYNCED:
                btn_text = "重新同步"
                btn_style += "QPushButton { background-color: #95a5a6; }"

            btn = QPushButton(btn_text)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedSize(75, 28)
            btn.setStyleSheet(btn_style)
            btn.clicked.connect(lambda checked, r=row: self.on_sync_clicked(r))

            container_layout.addWidget(btn)
            index = self.model.index(row, action_col_idx)
            self.table.setIndexWidget(index, container_widget)

        # D. 触发布局刷新 (确保列宽正确)
        # CustomTableView 在 setModel 时已经初始化了权重，
        # 但这里可能需要手动触发一次 resize 确保填满
        self.table.apply_stretch_layout()

    def _on_auto_sync_toggled(self, checked: bool):
        """当自动同步勾选框状态改变时触发"""
        self._organizer.setPluginSetting(self.name(), "auto_sync_enabled", checked)

    def _on_auto_update_toggled(self, checked: bool):
        """当自动更新勾选框状态改变时触发"""
        self._organizer.setPluginSetting(self.name(), "auto_update_enabled", checked)

    def on_sync_clicked(self, row_index: int):
        """处理同步按钮点击事件"""
        # 从模型获取数据对象
        item = self.model._data[row_index]
        source_path = item.path1
        target_path = item.path2

        # 构造任务列表 [(src, dst)]
        # 虽然这里只点了一个按钮，但为了兼容未来可能的多选批量同步，
        # 我们按照列表格式传递给弹窗
        tasks = [(source_path, target_path)]

        # 创建并显示进度弹窗
        dlg = SyncProgressDialog(self._widget)
        dlg.start_sync(tasks)
        dlg.exec()

    def get_game_path(self) -> Path:
        game = Registry.get(DarkestDungeonGame)
        return Path(game.gameDirectory().absolutePath())

    def load_data_logic(self) -> list[ModSyncInfo]:
        mod_status_map: dict[str, ModSyncInfo] = {}
        mod_status_map = self.get_mo_mods(mod_status_map)
        mod_status_map = self.get_workshop_mods(mod_status_map)
        mod_status_map = self.get_local_mods(mod_status_map)
        mod_status_map = self.refine_status(mod_status_map)
        return [i for i in mod_status_map.values()]

    def get_mo_mods(
        self, mod_status_map: dict[str, ModSyncInfo]
    ) -> dict[str, ModSyncInfo]:
        mod_list = self._organizer.modList()
        for mod_name in mod_list.allMods():
            if mod_name == "Overwrite":
                continue
            mod = mod_list.getMod(mod_name)
            mod_path = Path(mod.absolutePath())
            mod_icon_path = mod_path / "preview_icon.png.mohidden"
            mod_xml_path = mod_path / "project.xml.mohidden"

            mod_id = str(mod.pluginSetting(self.name(), "id"))
            mod_timeupdated = str(mod.pluginSetting(self.name(), "timeupdated"))
            mod_describe = self.get_mod_description(mod_xml_path)
            mod_isworkshop = bool(mod.pluginSetting(self.name(), "isworkshop"))
            mod_icon = None
            if mod_icon_path.exists():
                mod_icon = mod_icon_path

            if mod_id in mod_status_map:
                status = mod_status_map[mod_id]
            else:
                status = ModSyncInfo(id=mod_id)
                mod_status_map[mod_id] = status

            status.update(
                icon2=mod_icon,
                name2=mod_name,
                describe2=mod_describe,
                path2=mod_path,
                timeupdated2=mod_timeupdated,
                isworkshop=mod_isworkshop,
            )
            if not mod_isworkshop:
                source_path = mod.pluginSetting(self.name(), "source_path")
                if source_path:
                    assert type(source_path) is str
                    status.path1 = self.get_game_path() / "mods" / source_path
        logger.debug(f"get {len(mod_status_map)} mo managed mods")
        return mod_status_map

    def get_local_mods(
        self, mod_status_map: dict[str, ModSyncInfo]
    ) -> dict[str, ModSyncInfo]:
        mods_path = self.get_game_path() / "mods"
        if not mods_path.exists():
            return mod_status_map

        # 预先计算已占用的 ID 集合 ---
        existing_ids = set()
        for m in mod_status_map.values():
            if m.id and m.id.isdigit():
                existing_ids.add(int(m.id))

        next_id = 0  # 游标

        path_status = {mod.path1: mod for mod in mod_status_map.values() if mod.path1}
        # 使用 scandir 迭代器
        with os.scandir(mods_path) as it:
            for entry in it:
                if not entry.is_dir() or entry.name == "!!MOD":
                    continue

                # 转换为 Path 对象前先判断关键文件是否存在（减少对象创建开销）
                xml_path = Path(entry.path) / "project.xml"
                if not xml_path.exists():
                    continue

                mod_dir = Path(entry.path).resolve()

                if mod_dir in path_status:
                    status = path_status[mod_dir]
                else:
                    # --- 优化点：快速查找下一个可用 ID ---
                    while next_id in existing_ids:
                        next_id += 1

                    new_id_str = str(next_id)
                    existing_ids.add(next_id)  # 标记为已用

                    status = ModSyncInfo(id=new_id_str, path1=mod_dir)
                    mod_status_map[new_id_str] = status

                status.path1 = mod_dir
                status.timeupdated1 = self.get_last_mtime(mod_dir)
                status.name1, status.describe1 = self._get_xml_data(xml_path)
                mod_icon_path = mod_dir / "preview_icon.png"
                if mod_icon_path.exists():
                    status.icon1 = mod_icon_path
        logger.debug(f"get {len(mod_status_map)} local mods")
        return mod_status_map

    def get_workshop_mods(
        self, mod_status_map: dict[str, ModSyncInfo]
    ) -> dict[str, ModSyncInfo]:
        workshop_rawdata = find_workshop_data(DarkestDungeonGameBasic.GameSteamId)
        workshop_path = find_workshop_path().get(DarkestDungeonGameBasic.GameSteamId)
        if not workshop_rawdata or not workshop_path:
            return mod_status_map
        workshop_path = workshop_path.resolve()
        workshop_data: dict[str, dict[str, str]] = workshop_rawdata["AppWorkshop"][
            "WorkshopItemsInstalled"
        ]
        for workshop_id, workshop_item in workshop_data.items():
            if workshop_id in mod_status_map:
                status = mod_status_map[workshop_id]
            else:
                status = ModSyncInfo(workshop_id)
                mod_status_map[workshop_id] = status
                status.isworkshop = True
            workshop_mod_path = workshop_path / workshop_id
            workshop_mod_path_icon = workshop_mod_path / "preview_icon.png"
            workshop_mod_path_xml = workshop_mod_path / "project.xml"
            status.timeupdated1 = int(workshop_item["timeupdated"])
            status.path1 = workshop_mod_path
            if workshop_mod_path_icon.exists():
                status.icon1 = workshop_mod_path_icon
            if workshop_mod_path_xml.exists():
                status.describe1 = self.get_mod_description(workshop_mod_path_xml)
                status.name1 = self.get_mod_name(workshop_mod_path_xml)
        logger.debug(f"get {len(mod_status_map)} workshop mods")
        return mod_status_map

    def refine_status(
        self, mod_status_map: dict[str, ModSyncInfo]
    ) -> dict[str, ModSyncInfo]:
        """精炼同步状态并预设目标路径"""
        mods_root = Path(self._organizer.modsPath())

        for status in mod_status_map.values():
            # 情况 A: 只有源，没有 MO2 里的对应 Mod -> 需要同步
            if status.path2 is None and status.path1 is not None:
                status.status = SyncStatus.SYNCABLE
                # 过滤非法字符
                safe_name = re.sub(
                    r'[\\\/:*?"<>|]', "_", status.name1 or "Unnamed_Mod"
                ).strip()
                status.name2 = safe_name
                status.path2 = mods_root / safe_name
                status.describe2 = status.describe1
                status.icon2 = status.icon1

            # 情况 B: 只有 MO2 有，源头找不到了 (可能是手动移动过)
            elif status.path2 is not None and status.path1 is None:
                status.status = SyncStatus.SYNCED

            # 情况 C: 两边都有 -> 检查更新
            elif status.path2 is not None and status.path1 is not None:
                try:
                    t1 = int(status.timeupdated1 or 0)
                    t2 = int(status.timeupdated2 or 0)
                    if t1 > t2:
                        status.status = SyncStatus.UPDATEABLE
                    else:
                        status.status = SyncStatus.SYNCED
                except (ValueError, TypeError):
                    status.status = SyncStatus.SYNCED

        return mod_status_map

    def get_last_mtime(self, path: Path) -> int:
        """高效获取文件夹内最后修改时间 (Unix时间戳)"""
        max_mtime = 0
        try:
            for entry in os.scandir(path):
                if entry.is_file():
                    # 仅对比秒级即可，ns 可能会因文件系统差异导致误判更新
                    max_mtime = max(max_mtime, int(entry.stat().st_mtime))
                elif entry.is_dir():
                    max_mtime = max(max_mtime, self.get_last_mtime(Path(entry.path)))
        except PermissionError:
            logger.warning(f"无权访问路径: {path}")
        return max_mtime

    def find_missing_number(self, nums_str: list[str]) -> int:
        """查找最小可用 ID (用于非工坊 mod)"""
        if not nums_str:
            return 0
        # 过滤非数字字符串，防止 int() 崩溃
        num_set = set()
        for x in nums_str:
            if x and x.isdigit():
                num_set.add(int(x))

        current = 0
        while current in num_set:
            current += 1
        return current

    def _get_xml_data(self, xml_path: Path) -> tuple[str, str]:
        if not xml_path.exists():
            return "无名称", "无描述"
        try:
            # 仅读取我们需要的部分，不需要构建完整的 DOM 树（对于巨大的xml有帮助，但project.xml通常很小，保持现状即可）
            # 主要优化是减少路径对象的反复创建
            tree = ET.parse(xml_path)
            root = tree.getroot()
            # 使用 findtext 简化代码，提供默认值
            name = root.findtext("Title", default="无名称")
            desc = root.findtext("ItemDescription", default="无描述")
            return name, desc
        except (ET.ParseError, OSError):
            return "无名称", "无描述"

    def get_mod_name(self, xml_path: Path | str):
        return self._get_xml_data(Path(xml_path))[0]

    def get_mod_description(self, xml_path: Path | str):
        return self._get_xml_data(Path(xml_path))[1]
