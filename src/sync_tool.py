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
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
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

    def update(self, **kwargs):
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
            else:
                # 可选：如果传入了不存在的属性，可以抛出异常或忽略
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
        ColumnDefinition("action", "操作", ColumnType.ACTION, WidthType.FIXED, 80),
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

        # 获取对应列的字段名
        column = self.COLUMNS[col]

        if role == Qt.ItemDataRole.UserRole:
            return item

        # 特殊处理 Action 列
        if column.col_type == ColumnType.ACTION:
            return None  # 按钮通过 setIndexWidget 添加，此处不需要返回数据

        if role == Qt.ItemDataRole.DisplayRole:
            # 对于文本显示，返回对应的字段值
            value = getattr(item, column.field)
            # 如果是路径对象，转换为字符串
            if column.col_type == ColumnType.ICON:
                return ""
            elif value is None:
                return ""
            else:
                return str(value)
        elif (
            role == Qt.ItemDataRole.DecorationRole
            and column.col_type == ColumnType.ICON
        ):
            # 对于图标列，返回图标
            icon_path = getattr(item, column.field)
            if icon_path and Path(icon_path).exists():
                return QPixmap(str(icon_path)).scaled(
                    128,
                    128,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            else:
                return None  # 防止路径无效报错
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

            data = self.init_data()

            layout = QVBoxLayout()
            # 设置整体边距，不要紧贴窗口边缘
            layout.setContentsMargins(20, 20, 20, 20)
            layout.setSpacing(15)

            # ===============================================
            # [新增] 设置区域 (Auto Sync & Auto Update)
            # ===============================================
            settings_layout = QHBoxLayout()
            settings_layout.setSpacing(20)  # 两个勾选框之间的间距

            # 1. 创建勾选框
            self.chk_auto_sync = QCheckBox("开启Mod自动同步 (Auto Sync)")
            self.chk_auto_update = QCheckBox("开启Mod自动更新 (Auto Update)")

            # 2. 设置样式 (匹配你的 Modern Flat Style)
            self.chk_auto_sync.setStyleSheet(SYNC_TOOL_CHECKBOX_STYLE)
            self.chk_auto_update.setStyleSheet(SYNC_TOOL_CHECKBOX_STYLE)
            self.chk_auto_sync.setCursor(Qt.CursorShape.PointingHandCursor)
            self.chk_auto_update.setCursor(Qt.CursorShape.PointingHandCursor)

            # 3. 读取 MO2 当前设置并初始化状态
            # 注意：pluginSetting 返回值可能需要转 bool，视 MO2 版本而定，这里加个 bool() 更安全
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

            # 创建自定义表格视图和模型
            self.table = CustomTableView()
            self.model = SyncTableModel(data)
            logger.debug(data)
            self.table.setModel(self.model)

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

            # ===============================================
            # 关键修改：按钮容器化
            # ===============================================
            action_col_idx = SyncTableModel._ID_TO_INDEX["action"]

            for row in range(self.model.rowCount()):
                # 1. 创建一个容器 Widget
                container_widget = QWidget()
                container_layout = QHBoxLayout(container_widget)
                container_layout.setContentsMargins(0, 0, 0, 0)
                container_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)  # 居中对齐

                # 2. 创建按钮
                btn = QPushButton("➡️同步➡️")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)  # 鼠标悬停变手型
                btn.setFixedSize(60, 28)  # 固定按钮大小，精致一点

                # 3. 按钮样式 (Flat Design)
                btn.setStyleSheet(SYNC_TOOL_SYNC_BUTTON_STYLE)

                # 4. 绑定事件
                btn.clicked.connect(lambda checked, r=row: self.on_sync_clicked(r))

                # 5. 将按钮放入容器，再放入表格
                container_layout.addWidget(btn)
                index = self.model.index(row, action_col_idx)
                self.table.setIndexWidget(index, container_widget)
            # ===============================================

            # 顶部标题栏美化
            title_label = QLabel("Darkest Dungeon Mod Sync")
            title_label.setStyleSheet(SYNC_TOOL_WINDOW_TITLE_STYLE)

            # 底部按钮区域
            btn_layout = QHBoxLayout()
            btn_layout.addStretch()  # 弹簧，把关闭按钮顶到右边

            btn_close = QPushButton("关闭窗口")
            btn_close.setFixedSize(100, 36)
            btn_close.setStyleSheet(SYNC_TOOL_CLOSE_BUTTON_STYLE)
            btn_close.clicked.connect(self._widget.close)
            btn_layout.addWidget(btn_close)

            layout.addWidget(title_label)
            layout.addLayout(settings_layout)
            layout.addWidget(self.table)
            layout.addLayout(btn_layout)  # 底部按钮单独放一个layout

            self._widget.setLayout(layout)

        self._widget.show()
        self._widget.raise_()
        self._widget.activateWindow()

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

    def init_data(self) -> list[ModSyncInfo]:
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

        path_status = {mod.path1: mod for mod in mod_status_map.values() if mod.path1}
        for mod_dir in mods_path.iterdir():
            if not mod_dir.is_dir() or mod_dir.name == "!!MOD":
                continue
            mod_xml_path = mod_dir / "project.xml"
            if not mod_xml_path.exists():
                continue
            if mod_dir in path_status:
                status = path_status[mod_dir]
            else:
                id = str(
                    self.find_missing_number([
                        m.id for m in mod_status_map.values() if m.id
                    ])
                )
                status = ModSyncInfo(id=id, path1=mod_dir)
                mod_status_map[id] = status
            mod_dir = mod_dir.resolve()
            mod_last_mtime = self.get_last_mtime(mod_dir)
            mod_name = self.get_mod_name(mod_xml_path)
            mod_describe = self.get_mod_description(mod_xml_path)
            mod_icon_path = mod_dir / "preview_icon.png"
            if mod_icon_path.exists():
                status.icon1 = mod_icon_path
            status.update(
                name1=mod_name,
                describe1=mod_describe,
                path1=mod_dir,
                timeupdated1=str(mod_last_mtime),
            )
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
        for status in mod_status_map.values():
            if status.path2 is None and status.path1 is not None:
                status.status = SyncStatus.SYNCABLE
                mod_name = re.sub(
                    r'[\\\/:*?"<>|]', "_", status.name1 or "空mod名"
                ).strip()
                status.name2 = mod_name
                status.path2 = Path(self._organizer.modsPath()) / mod_name
                status.describe2 = status.describe1
                status.icon2 = status.icon1
            elif status.path2 is not None and status.path1 is None:
                status.status = SyncStatus.SYNCED
            elif status.path2 is not None and status.path1 is not None:
                if (
                    status.timeupdated1
                    and status.timeupdated2
                    and status.timeupdated1 > status.timeupdated2
                ):
                    status.status = SyncStatus.UPDATEABLE
                else:
                    status.status = SyncStatus.SYNCED
        return mod_status_map

    def get_last_mtime(self, path: Path) -> int:
        last_mtime: int = 0
        # 使用 scandir 获取 entry，一次性拿到所有元数据
        with os.scandir(path) as it:
            for entry in it:
                if entry.is_file():
                    stat = entry.stat()
                    last_mtime = max(last_mtime, stat.st_mtime_ns)
                elif entry.is_dir():
                    # 递归
                    last_mtime = max(last_mtime, self.get_last_mtime(Path(entry.path)))
        return last_mtime

    def find_missing_number(self, nums_str: list[str]) -> int:
        num_set = {int(x) for x in nums_str}

        current = 0
        while current in num_set:
            current += 1

        return current

    def get_mod_description(self, xml_path: Path | str):
        mod_describe = "无描述"
        xml_path = Path(xml_path)
        if xml_path.exists():
            root = ET.parse(xml_path)
            describe = root.find("ItemDescription")
            if describe is not None:
                mod_describe = describe.text
        return mod_describe

    def get_mod_name(self, xml_path: Path | str):
        mod_name = "无名称"
        xml_path = Path(xml_path)
        if xml_path.exists():
            root = ET.parse(xml_path)
            name = root.find("Title")
            if name is not None:
                mod_name = name.text
        return mod_name
