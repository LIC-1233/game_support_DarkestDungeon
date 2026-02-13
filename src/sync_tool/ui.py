import mobase
from PyQt6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    Qt,
    QThreadPool,
)
from PyQt6.QtGui import QColor, QImage, QPixmap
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

from ..config import (
    SYNC_TOOL_CHECKBOX_STYLE,
    SYNC_TOOL_CLOSE_BUTTON_STYLE,
    SYNC_TOOL_SYNC_BUTTON_STYLE,
    SYNC_TOOL_TABLE_STYLE,
    SYNC_TOOL_WINDOW_TITLE_STYLE,
)
from ..utils.image_utils import make_pixmap_grayscale
from ..utils.logger import logger
from .data_types import ModSyncInfo2, PostLoadAction, SyncStatus
from .ui_config import COLUMNS, ColumnType, WidthType
from .workers import (
    DataLoader,
    IconLoaderRunnable,
    IconLoaderSignals,
    ModCreationContext,
    SyncManager,
    SyncWorker,
)


class SyncProgressDialog(QDialog):
    def __init__(
        self,
        manager: SyncManager,
        organizer: mobase.IOrganizer,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._manager = manager
        self._organizer: mobase.IOrganizer = organizer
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

    def start_sync(
        self, tasks: list[ModSyncInfo2], organizer: mobase.IOrganizer, plugin_name: str
    ):
        self.worker = SyncWorker(tasks, organizer, plugin_name, self._manager)
        self.worker.request_create_mod.connect(
            self.on_request_create_mod,
            type=Qt.ConnectionType.BlockingQueuedConnection,  # type: ignore
        )
        self._organizer = organizer  # 保存引用
        # 连接信号
        self.worker.progress_total.connect(self.update_total)
        self.worker.progress_current.connect(self.update_current)
        self.worker.status_msg.connect(self.lbl_status.setText)
        self.worker.finished_all.connect(self.accept)  # 完成后关闭窗口
        self.worker.error_occurred.connect(self.on_error)

        self.worker.start()

    def on_request_create_mod(self, ctx: ModCreationContext):
        """在主线程中安全执行"""
        try:
            self.lbl_status.setText(f"正在创建 Mod: {ctx.name}...")
            mod_interface: mobase.IModInterface = self._organizer.createMod(
                mobase.GuessedString(ctx.name)
            )
            if mod_interface:
                ctx.mod_interface = mod_interface
                ctx.success = True
            else:
                ctx.success = False
                ctx.error_msg = "Organizer 返回了空的 Mod 接口"
        except Exception as e:
            self.on_error(str(e))

    def update_total(self, current, total):
        self.bar_total.setMaximum(total)
        self.bar_total.setValue(current)
        self.lbl_total.setText(f"总进度 ({current}/{total}):")

    def update_current(self, current, total):
        self.bar_current.setMaximum(total)
        self.bar_current.setValue(current)

    def on_cancel(self):
        """
        [安全取消]
        注意：当使用 BlockingQueuedConnection 时，千万不要在这里调用 self.worker.wait()！
        """
        if self.worker and self.worker.isRunning():
            self.lbl_status.setText("正在停止任务...")
            self.btn_cancel.setEnabled(False)  # 禁用按钮防止重复点击

            # 1. 发送中断请求
            self.worker.cancel()

            # 2. 我们不在这里 wait()，而是让 worker 在下一次循环检查时自行退出
            # 退出后会触发 finished_all -> self.accept() 关闭窗口
            # 或者是 finished 信号（QThread 自带）

            # 如果想更稳妥，可以手动连接 worker 的 finished 信号来关闭
            # (但在 start_sync 中我们已经连接了 finished_all -> accept)
        else:
            self.reject()

    def on_error(self, msg):
        QMessageBox.critical(self, "错误", msg)
        self.reject()


class SyncTableModel(QAbstractTableModel):
    # 定义字段映射和表头标签，包括宽度设置
    _ID_TO_CONFIG = {c.field: c for c in COLUMNS}
    _INDEX_TO_ID = {i: c.field for i, c in enumerate(COLUMNS)}
    _ID_TO_INDEX = {c.field: i for i, c in enumerate(COLUMNS)}

    def __init__(self, data: list[ModSyncInfo2], parent=None):
        super().__init__(parent)
        self._data = data
        self._headers = [col.header for col in COLUMNS]

        # 图标异步加载相关
        self._thread_pool: QThreadPool = QThreadPool.globalInstance()  # type: ignore[assignment]
        self._icon_signals = IconLoaderSignals()
        self._icon_signals.finished.connect(self._on_icon_loaded)
        self._loading_icons: set[tuple[int, bool]] = set()  # 跟踪正在加载的图标

    def rowCount(self, parent=QModelIndex()):
        return len(self._data)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None

        row, col = index.row(), index.column()
        item = self._data[row]
        column = COLUMNS[col]
        is_target_side = "2" in column.field  # 判断是否属于目标列 (MO2 侧)

        if role == Qt.ItemDataRole.UserRole:
            return item

        # 特殊处理 Action 列
        if column.col_type == ColumnType.ACTION:
            return None  # 按钮通过 setIndexWidget 添加，此处不需要返回数据

        if column.field == "status" and role == Qt.ItemDataRole.DisplayRole:
            return None

        # --- 1. 处理字体颜色 (ForegroundRole) ---
        if role == Qt.ItemDataRole.ForegroundRole and is_target_side:
            if item.mo_info.sync_status == SyncStatus.SYNCABLE:
                return QColor(128, 128, 128)  # 灰色
            elif item.mo_info.sync_status == SyncStatus.UPDATEABLE:
                return QColor(46, 204, 113)  # 绿色 (Modern Emerald)
            elif item.mo_info.sync_status == SyncStatus.OUTDATED:
                return QColor(243, 156, 18)  # 橙色
            return None

        # --- 2. 处理文字/显示内容 ---
        if role == Qt.ItemDataRole.DisplayRole:
            if column.col_type == ColumnType.ICON:
                return ""
            value = column.value_getter(item)
            if value is None:
                # 如果是同步状态，目标侧显示占位符
                if is_target_side and item.mo_info.sync_status == SyncStatus.SYNCABLE:
                    return "(等待同步...)"
                return ""
            return str(value)

        # --- 3. 处理图标 (异步加载) ---
        elif (
            role == Qt.ItemDataRole.DecorationRole
            and column.col_type == ColumnType.ICON
        ):
            # 目标列 (右侧)
            if is_target_side:
                if item.cached_pixmap2:
                    return item.cached_pixmap2

                # 缓存未命中，提交异步加载任务
                icon_val = column.value_getter(item)
                icon_path = icon_val if not isinstance(icon_val, SyncStatus) else None
                self._submit_icon_load(row, icon_path, is_target_side=True)
                return QPixmap()  # 返回空图标作为占位符

            # 源列 (左侧)
            else:
                if item.cached_pixmap1:
                    return item.cached_pixmap1

                if not item.source_info:
                    return QPixmap()
                self._submit_icon_load(row, item.source_info.icon, is_target_side=False)
                return QPixmap()  # 返回空图标作为占位符

        return None

    def _submit_icon_load(self, row: int, icon_path, is_target_side: bool):
        """提交异步图标加载任务"""
        key = (row, is_target_side)
        if key in self._loading_icons:
            return  # 已在加载中，不重复提交

        self._loading_icons.add(key)
        runnable = IconLoaderRunnable(
            row=row,
            icon_path=icon_path,
            is_target_side=is_target_side,
            signals=self._icon_signals,
        )
        self._thread_pool.start(runnable)

    def _on_icon_loaded(self, row: int, is_target_side: bool, image: QImage):
        """图标加载完成回调 (在UI线程中执行)"""
        key = (row, is_target_side)
        self._loading_icons.discard(key)

        if row >= len(self._data):
            return  # 行已不存在

        item = self._data[row]
        pixmap = QPixmap.fromImage(image) if not image.isNull() else QPixmap()

        if is_target_side:
            # 如果需要置灰
            if item.mo_info.sync_status == SyncStatus.SYNCABLE:
                pixmap = make_pixmap_grayscale(pixmap)
            item.cached_pixmap2 = pixmap
        else:
            item.cached_pixmap1 = pixmap

        # 通知视图更新该单元格
        # 找到图标列的索引
        icon_col = None
        for i, col in enumerate(COLUMNS):
            if col.col_type == ColumnType.ICON:
                if is_target_side and "2" in col.field:
                    icon_col = i
                    break
                elif not is_target_side and "2" not in col.field:
                    icon_col = i
                    break

        if icon_col is not None:
            idx = self.index(row, icon_col)
            self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])

    def refresh_row(self, row: int):
        """清除缓存并通知视图更新"""
        item = self._data[row]
        item.cached_pixmap1 = None
        item.cached_pixmap2 = None

        # 发送 dataChanged 信号，通知 View 重新请求该行数据
        top_left = self.index(row, 0)
        bottom_right = self.index(row, self.columnCount() - 1)
        self.dataChanged.emit(
            top_left,
            bottom_right,
            [Qt.ItemDataRole.DecorationRole, Qt.ItemDataRole.DisplayRole],
        )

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


# TODO: 这个类目前有点大，后续可以拆分成多个组件，比如 SyncSettingsWidget, SyncTableWidget, SyncActionButtonsWidget 等等，来降低单个类的复杂度。
# TODO: 目前 SyncUI 直接持有 SyncManager 和 DataLoader 的引用，后续可以考虑引入一个更清晰的 Controller 层来管理它们之间的交互，进一步解耦 UI 和业务逻辑。
# TODO: 后续可以添加更多用户交互功能，比如右键菜单、批量操作、过滤搜索、Tooltips等等，目前先把核心功能做稳。
class SyncUI(QWidget):
    def __init__(
        self, organizer: mobase.IOrganizer, plugin_name: str, manager, parent=None
    ):
        super().__init__(parent=parent)
        self._organizer = organizer
        self.plugin_name = plugin_name
        self._manager = manager
        self.setWindowTitle("DD Mod Sync Tool")  # 标题简洁一点
        self.resize(1200, 700)  # 稍微大一点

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
        # TODO: 这个功能目前还没有实现，后续添加启动MO2后自动同步相关逻辑
        self.chk_auto_sync = QCheckBox("开启Mod自动同步 (Auto Sync)")
        self.chk_auto_update = QCheckBox("开启Mod自动更新 (Auto Update)")

        # 2. 勾选框样式
        self.chk_auto_sync.setStyleSheet(SYNC_TOOL_CHECKBOX_STYLE)
        self.chk_auto_update.setStyleSheet(SYNC_TOOL_CHECKBOX_STYLE)
        self.chk_auto_sync.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_auto_update.setCursor(Qt.CursorShape.PointingHandCursor)

        # 3. 读取 MO2 当前设置并初始化状态
        init_sync = self._organizer.pluginSetting(self.plugin_name, "auto_sync_enabled")
        init_update = self._organizer.pluginSetting(
            self.plugin_name, "auto_update_enabled"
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

        self.btn_sync_all = QPushButton(" 全部同步")
        self.btn_sync_all.setFixedWidth(100)
        self.btn_sync_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync_all.setStyleSheet("""
            QPushButton {
                background-color: #1976d2;
                color: white;
                border-radius: 4px;
                font-weight: bold;
                padding: 5px;
            }
            QPushButton:hover { background-color: #2196f3; }
        """)
        self.btn_sync_all.clicked.connect(self.run_all_sync)
        settings_layout.addSpacing(10)
        settings_layout.addWidget(self.btn_sync_all)

        # --- 新增：全部更新按钮 ---
        self.btn_update_all = QPushButton(" 全部更新")
        self.btn_update_all.setFixedWidth(100)
        self.btn_update_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update_all.setStyleSheet("""
            QPushButton {
                background-color: #2e7d32;
                color: white;
                border-radius: 4px;
                font-weight: bold;
                padding: 5px;
            }
            QPushButton:hover { background-color: #4caf50; }
        """)
        self.btn_update_all.clicked.connect(self.run_all_update)
        settings_layout.addSpacing(10)
        settings_layout.addWidget(self.btn_update_all)

        self.btn_upgrade_all = QPushButton(" 全部升级")
        self.btn_upgrade_all.setFixedWidth(100)
        self.btn_upgrade_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_upgrade_all.setStyleSheet("""
            QPushButton {
                background-color: #f57c00;
                color: white;
                border-radius: 4px;
                font-weight: bold;
                padding: 5px;
            }
            QPushButton:hover { background-color: #ff9800; }
        """)
        self.btn_upgrade_all.clicked.connect(self.run_all_upgrade)
        settings_layout.addSpacing(10)
        settings_layout.addWidget(self.btn_upgrade_all)

        # --- 添加刷新按钮 ---
        self.btn_refresh = QPushButton(" 刷新数据")
        self.btn_refresh.setFixedWidth(100)
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        # 借用 SyncButton 的样式或自定义
        self.btn_refresh.setStyleSheet("""
            QPushButton {
                background-color: #3498db;
                color: white;
                border-radius: 4px;
                font-weight: bold;
                padding: 5px;
            }
            QPushButton:hover { background-color: #2980b9; }
        """)
        self.btn_refresh.clicked.connect(self.refresh_data)

        settings_layout.addSpacing(10)
        settings_layout.addWidget(self.btn_refresh)
        # ===============================================

        # --- 核心变化区域 ---

        # A. 创建一个 Loading 标签 (默认显示)
        self.container_stack = QStackedWidget()
        self.loading_label = QLabel("正在扫描 Mod 数据，请稍候...", self)
        self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading_label.setStyleSheet("font-size: 16px; color: #666;")

        # 创建自定义表格视图和模型
        self.table = CustomTableView()
        # 暂时不设置 Model，因为数据还没来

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
        btn_close.clicked.connect(self.close)
        btn_layout.addWidget(btn_close)

        self.container_stack.addWidget(self.loading_label)  # 索引 0
        self.container_stack.addWidget(self.table)  # 索引 1
        layout.addWidget(title_label)
        layout.addLayout(settings_layout)
        layout.addWidget(self.container_stack)
        layout.addLayout(btn_layout)

        self.setLayout(layout)

        self._pending_action = PostLoadAction.NONE
        # --- 启动后台线程 ---
        # 必须保存为 self 属性，否则局部变量会被垃圾回收导致线程中断
        self.loader = DataLoader(self._manager)
        self.loader.data_loaded.connect(self.on_data_loaded)
        self.loader.start()

    def run_all_sync(self):
        """外部调用接口：执行自动同步"""
        self._pending_action = PostLoadAction.SYNC_ALL
        self.refresh_data()

    def run_all_update(self):
        """外部调用接口：执行自动更新"""
        self._pending_action = PostLoadAction.UPDATE_ALL
        self.refresh_data()

    def run_all_upgrade(self):
        """外部调用接口：执行自动升级"""
        self._pending_action = PostLoadAction.UPGRADE_ALL
        self.refresh_data()

    def refresh_data(self):
        """重新扫描数据并刷新 UI"""
        if self.sender() == self.btn_refresh:
            self._pending_action = PostLoadAction.NONE

        # 1. UI 切回 Loading 状态
        self.container_stack.setCurrentIndex(0)
        # 禁用按钮防止连点
        self.btn_refresh.setEnabled(False)
        self.btn_sync_all.setEnabled(False)
        self.btn_update_all.setEnabled(False)

        # 2. 如果当前有正在运行的 loader，确保它不会干扰新任务
        if hasattr(self, "loader") and self.loader.isRunning():
            # 不使用 terminate，而是忽略旧线程的结果 (通过 disconnect)
            try:
                self.loader.data_loaded.disconnect(self.on_data_loaded)
            except TypeError:
                pass  # 如果没连接过，忽略错误
            # 注意：这里我们让旧线程在后台自生自灭（因为它只读不写），
            # 或者在 DataLoader 里实现 requestInterruption() 逻辑。
            # 简单的做法是直接丢弃它的引用，创建一个新的。

        # 3. 重新启动 Loader
        self.loader = DataLoader(self._manager)
        self.loader.data_loaded.connect(self.on_data_loaded)
        self.loader.start()

    def on_data_loaded(self, data: list[ModSyncInfo2]):
        self.btn_refresh.setEnabled(True)
        self.btn_sync_all.setEnabled(True)
        self.btn_update_all.setEnabled(True)
        self.container_stack.setCurrentIndex(1)

        self.model = SyncTableModel(data)
        self.table.setModel(self.model)

        # 遍历所有行，调用抽离的方法生成按钮
        for row in range(self.model.rowCount()):
            self._update_action_button(row)
            self._update_status_card(row)

        self.table.apply_stretch_layout()

        # 根据状态执行后续操作
        if self._pending_action == PostLoadAction.SYNC_ALL:
            self._process_pending_sync(data)
            self._organizer.refresh()
        elif self._pending_action == PostLoadAction.UPDATE_ALL:
            self._process_pending_update(data)
            self._organizer.refresh()
        elif self._pending_action == PostLoadAction.UPGRADE_ALL:
            self._process_pending_upgrade(data)
            self._organizer.refresh()

    def _process_pending_sync(self, data: list[ModSyncInfo2]):
        syncable_tasks = [
            item for item in data if item.mo_info.sync_status == SyncStatus.SYNCABLE
        ]
        logger.debug(f"Found {len(syncable_tasks)} syncable tasks")
        if syncable_tasks:
            self._execute_batch_tasks(syncable_tasks)
        else:
            QMessageBox.information(self, "提示", "没有发现需要同步的 Mod。")

    def _process_pending_update(self, data: list[ModSyncInfo2]):
        updateable_tasks = [
            item for item in data if item.mo_info.sync_status == SyncStatus.UPDATEABLE
        ]
        logger.debug(f"Found {len(updateable_tasks)} updateable tasks")
        if updateable_tasks:
            self._execute_batch_tasks(updateable_tasks)
        else:
            QMessageBox.information(self, "提示", "没有发现需要更新的 Mod。")

    def _process_pending_upgrade(self, data: list[ModSyncInfo2]):
        outdated_tasks = [
            item for item in data if item.mo_info.sync_status == SyncStatus.OUTDATED
        ]
        logger.debug(f"Found {len(outdated_tasks)} outdated tasks")
        if outdated_tasks:
            self._execute_batch_tasks(outdated_tasks)
        else:
            QMessageBox.information(self, "提示", "没有发现需要升级的 Mod。")

    def _execute_batch_tasks(self, tasks: list[ModSyncInfo2]):
        """内部通用方法：调用进度弹窗执行批量任务"""
        if not tasks:
            return

        dlg = SyncProgressDialog(self._manager, self._organizer, self)
        dlg.start_sync(tasks, self._organizer, self.plugin_name)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            # 批量完成后全表刷新 UI
            if hasattr(self, "model"):
                # 注意：SyncWorker 会直接修改任务对象的 status，
                # 所以我们只需要通知 Model 数据已变
                self.model.layoutChanged.emit()
                # 重新注入所有行的 Action 按钮
                for row in range(self.model.rowCount()):
                    self._update_action_button(row)
                    self._update_status_card(row)

    def _on_auto_sync_toggled(self, checked: bool):
        """当自动同步勾选框状态改变时触发"""
        self._organizer.setPluginSetting(self.plugin_name, "auto_sync_enabled", checked)

    def _on_auto_update_toggled(self, checked: bool):
        """当自动更新勾选框状态改变时触发"""
        self._organizer.setPluginSetting(
            self.plugin_name, "auto_update_enabled", checked
        )

    def on_sync_clicked(self, row_index: int):
        """处理同步按钮点击事件"""
        # 从模型获取数据对象
        item = self.model._data[row_index]

        # 构造任务列表 [ModSyncInfo2]
        # 虽然这里只点了一个按钮，但为了兼容未来可能的多选批量同步，
        # 我们按照列表格式传递给弹窗
        tasks = [item]

        # 创建并显示进度弹窗
        dlg = SyncProgressDialog(self._manager, self._organizer, self)
        dlg.start_sync(tasks, self._organizer, self.plugin_name)
        # dlg.exec() 会阻塞直到窗口关闭
        if dlg.exec() == QDialog.DialogCode.Accepted:
            # 同步成功后，刷新该行模型
            self.model.refresh_row(row_index)

            # 同时更新该行的按钮状态（重新设置 IndexWidget）
            self._update_action_button(row_index)
            self._update_status_card(row_index)

            # 刷新 Mod 管理器视图
            self._organizer.refresh()

    def _update_status_card(self, row: int):
        """为指定行创建并注入状态卡片"""
        status_col_idx = SyncTableModel._ID_TO_INDEX["status"]
        item = self.model._data[row]
        status = item.mo_info.sync_status

        # 1. 映射配置：(文字, 背景色)
        status_map = {
            SyncStatus.SYNCABLE: ("待同步", "#1976d2", "#e3f2fd"),
            SyncStatus.UPDATEABLE: ("有更新", "#2e7d32", "#e8f5e9"),
            SyncStatus.OUTDATED: ("旧版本", "#f57c00", "#fff3e0"),
            SyncStatus.SYNCED: ("已就绪", "#757575", "#f5f5f5"),
            SyncStatus.SYNCFAILED: ("失败", "#d32f2f", "#ffebee"),
        }
        text, color, bg_color = status_map.get(
            status, (str(status.name), "#7f8c8d", "#ffffff")
        )

        # 2. 创建容器和标签
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        label = QLabel(text)
        label.setFixedSize(65, 22)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # 使用 Border 和浅色背景，文字加粗，使其看起来像一个 Badge
        label.setStyleSheet(f"""
            QLabel {{
                color: {color};
                background-color: {bg_color};
                border: 1px solid {color};
                border-radius: 11px; /* 胶囊形状 */
                font-size: 11px;
                font-weight: bold;
            }}
        """)

        layout.addWidget(label)
        index = self.model.index(row, status_col_idx)
        self.table.setIndexWidget(index, container)

    def _update_action_button(self, row: int):
        """为指定行创建并注入操作按钮"""
        action_col_idx = SyncTableModel._ID_TO_INDEX["action"]
        item = self.model._data[row]

        # 1. 创建容器控件
        container_widget = QWidget()
        container_layout = QHBoxLayout(container_widget)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # 2. 根据状态确定文案和样式
        btn_text = "同步"
        btn_style = SYNC_TOOL_SYNC_BUTTON_STYLE

        if item.mo_info.sync_status == SyncStatus.SYNCABLE:
            btn_text = "同步"
        elif item.mo_info.sync_status == SyncStatus.UPDATEABLE:
            btn_text = "更新"
            # 在原有样式基础上叠加绿色背景
            btn_style += "QPushButton { background-color: #27ae60; }"
        elif item.mo_info.sync_status == SyncStatus.OUTDATED:
            btn_text = "升级"
            # 橙色背景 (Warning/Upgrade)
            btn_style += "QPushButton { background-color: #f39c12; }"
        elif item.mo_info.sync_status == SyncStatus.SYNCED:
            btn_text = "重新同步"
            btn_style += "QPushButton { background-color: #95a5a6; }"

        # 3. 实例化按钮
        btn = QPushButton(btn_text)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFixedSize(75, 28)
        btn.setStyleSheet(btn_style)

        # 使用默认参数绑定 row，避免 lambda 闭包陷阱
        btn.clicked.connect(lambda checked, r=row: self.on_sync_clicked(r))

        # 4. 注入到表格中
        container_layout.addWidget(btn)
        index = self.model.index(row, action_col_idx)
        self.table.setIndexWidget(index, container_widget)
