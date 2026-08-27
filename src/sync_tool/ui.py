"""同步工具主窗口(纯展示 + 编排入口)。

mobase 相关的一切经 controller/gateway;本类只负责窗口、表格与交互。
"""

from PyQt6.QtCore import QModelIndex, Qt, QTimer
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..config import (
    SYNC_TOOL_CLOSE_BUTTON_STYLE,
    SYNC_TOOL_SYNC_BUTTON_STYLE,
    SYNC_TOOL_TABLE_STYLE,
    SYNC_TOOL_WINDOW_TITLE_STYLE,
)
from .controller import SyncController
from .data import ModSyncInfo2, PostLoadAction, SyncStatus
from .dialogs import SyncProgressDialog
from .models import STATUS_LABELS, SyncFilterProxyModel, SyncTableModel
from .views import CustomTableView


class SyncUI(QWidget):
    def __init__(self, controller: SyncController, parent=None):
        super().__init__(parent)
        self.controller = controller
        self._pending_action = PostLoadAction.NONE
        self.model: SyncTableModel | None = None
        self.proxy_model: SyncFilterProxyModel | None = None
        self._widget_refresh_pending = False

        self.setWindowTitle("DD Mod Sync Tool")
        self.resize(1200, 700)
        self._build_ui()

        controller.scan_ready.connect(self.on_data_loaded)
        controller.scan_failed.connect(self.on_scan_failed)
        controller.task_updated.connect(self._on_task_updated)

        self.refresh_data()

    def _build_ui(self):
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)

        self.container_stack = QStackedWidget()
        self.loading_label = QLabel("正在扫描 Mod 数据，请稍候...", self)
        self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading_label.setStyleSheet("font-size: 16px; color: #666;")
        self.table = self._build_table()

        self.container_stack.addWidget(self.loading_label)
        self.container_stack.addWidget(self.table)

        layout.addLayout(self._build_title_bar())
        layout.addLayout(self._build_toolbar())
        layout.addWidget(self.container_stack)
        layout.addLayout(self._build_footer())
        self.setLayout(layout)

    def _build_title_bar(self) -> QHBoxLayout:
        title_label = QLabel("Darkest Dungeon Mod Sync")
        title_label.setStyleSheet(SYNC_TOOL_WINDOW_TITLE_STYLE)

        title_layout = QHBoxLayout()
        title_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_layout.addWidget(title_label)
        return title_layout

    def _build_toolbar(self) -> QHBoxLayout:
        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索 ID / 状态 / 名称 / 路径")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumWidth(260)
        self.search_input.textChanged.connect(self._on_filter_text_changed)

        self.btn_clear_filter = QPushButton("清空")
        self.btn_clear_filter.setFixedWidth(64)
        self.btn_clear_filter.clicked.connect(self.search_input.clear)

        self.btn_sync_all = self._build_toolbar_button(
            " 全部同步", "#1976d2", "#2196f3", self.run_all_sync
        )
        self.btn_update_all = self._build_toolbar_button(
            " 全部更新", "#2e7d32", "#4caf50", self.run_all_update
        )
        self.btn_upgrade_all = self._build_toolbar_button(
            " 全部升级", "#f57c00", "#ff9800", self.run_all_upgrade
        )
        self.btn_refresh = self._build_toolbar_button(
            " 刷新数据", "#3498db", "#2980b9", self.refresh_data
        )

        toolbar.addWidget(self.search_input)
        toolbar.addWidget(self.btn_clear_filter)
        toolbar.addStretch()
        toolbar.addWidget(self.btn_sync_all)
        toolbar.addWidget(self.btn_update_all)
        toolbar.addWidget(self.btn_upgrade_all)
        toolbar.addWidget(self.btn_refresh)
        return toolbar

    def _build_toolbar_button(
        self, text: str, color: str, hover: str, slot
    ) -> QPushButton:
        button = QPushButton(text)
        button.setFixedWidth(100)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(f"""
            QPushButton {{
                background-color: {color};
                color: white;
                border-radius: 4px;
                font-weight: bold;
                padding: 5px;
            }}
            QPushButton:hover {{ background-color: {hover}; }}
        """)
        button.clicked.connect(slot)
        return button

    def _build_table(self) -> CustomTableView:
        table = CustomTableView(self)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        table.setSortingEnabled(True)
        table.setStyleSheet(SYNC_TOOL_TABLE_STYLE)

        header = table.horizontalHeader()
        assert header is not None
        header.setSectionsMovable(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setDefaultAlignment(
            Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
        )
        header.setFixedHeight(40)
        header.sortIndicatorChanged.connect(
            lambda *_: self._schedule_visible_row_widget_rebuild()
        )

        scroll_bar = table.verticalScrollBar()
        assert scroll_bar is not None
        scroll_bar.valueChanged.connect(
            lambda _: self._schedule_visible_row_widget_rebuild()
        )

        vertical_header = table.verticalHeader()
        assert vertical_header is not None
        vertical_header.setVisible(False)
        vertical_header.setDefaultSectionSize(128)
        return table

    def _build_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.addStretch()

        btn_close = QPushButton("关闭窗口")
        btn_close.setFixedSize(100, 36)
        btn_close.setStyleSheet(SYNC_TOOL_CLOSE_BUTTON_STYLE)
        btn_close.clicked.connect(self.close)
        footer.addWidget(btn_close)
        return footer

    def _set_loading_state(self, loading: bool):
        self.container_stack.setCurrentIndex(0 if loading else 1)
        self.btn_refresh.setEnabled(not loading)
        self.btn_sync_all.setEnabled(not loading)
        self.btn_update_all.setEnabled(not loading)
        self.btn_upgrade_all.setEnabled(not loading)
        self.search_input.setEnabled(not loading)
        self.btn_clear_filter.setEnabled(not loading)

    # ------------------------------------------------------------------
    # 扫描与数据加载
    # ------------------------------------------------------------------

    def run_all_sync(self):
        """外部调用接口：执行自动同步"""
        self._run_with_action(PostLoadAction.SYNC_ALL)

    def run_all_update(self):
        """外部调用接口：执行自动更新"""
        self._run_with_action(PostLoadAction.UPDATE_ALL)

    def run_all_upgrade(self):
        """外部调用接口：执行自动升级"""
        self._run_with_action(PostLoadAction.UPGRADE_ALL)

    def _run_with_action(self, action: PostLoadAction):
        self._pending_action = action
        self.refresh_data()

    def refresh_data(self):
        """重新扫描数据并刷新 UI。

        每次进入都清空待执行动作:动作只由 _run_with_action 设置、
        在 on_data_loaded 中一次性消费 —— 修复旧版"取消全部同步后
        关窗重开又自动开始"的问题。
        """
        self._pending_action = PostLoadAction.NONE
        self._set_loading_state(True)
        self.controller.rescan()

    def on_data_loaded(self, data: list[ModSyncInfo2]):
        self.model = SyncTableModel(data)
        self.proxy_model = SyncFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.model)
        self.proxy_model.set_filter_text(self.search_input.text())
        self.proxy_model.layoutChanged.connect(
            self._schedule_visible_row_widget_rebuild
        )
        self.proxy_model.rowsInserted.connect(
            lambda *_: self._schedule_visible_row_widget_rebuild()
        )
        self.proxy_model.rowsRemoved.connect(
            lambda *_: self._schedule_visible_row_widget_rebuild()
        )
        self.proxy_model.modelReset.connect(self._schedule_visible_row_widget_rebuild)

        self.table.setModel(self.proxy_model)
        self.table.apply_stretch_layout()
        self._set_loading_state(False)
        self._schedule_visible_row_widget_rebuild()

        # 一次性消费待执行动作
        action = self._pending_action
        self._pending_action = PostLoadAction.NONE
        if action == PostLoadAction.SYNC_ALL:
            self._process_pending_sync(data)
        elif action == PostLoadAction.UPDATE_ALL:
            self._process_pending_update(data)
        elif action == PostLoadAction.UPGRADE_ALL:
            self._process_pending_upgrade(data)

    def on_scan_failed(self, message: str):
        self._set_loading_state(False)
        QMessageBox.critical(self, "扫描失败", f"扫描 Mod 数据时出错:\n{message}")

    def _on_filter_text_changed(self, text: str):
        if not self.proxy_model:
            return
        self.proxy_model.set_filter_text(text)
        self._schedule_visible_row_widget_rebuild()

    def _process_pending_sync(self, data: list[ModSyncInfo2]):
        syncable_tasks = [
            item for item in data if item.mo_info.sync_status == SyncStatus.SYNCABLE
        ]
        if syncable_tasks:
            self._execute_batch_tasks(syncable_tasks)
        else:
            QMessageBox.information(self, "提示", "没有发现需要同步的 Mod。")

    def _process_pending_update(self, data: list[ModSyncInfo2]):
        updateable_tasks = [
            item for item in data if item.mo_info.sync_status == SyncStatus.UPDATEABLE
        ]
        if updateable_tasks:
            self._execute_batch_tasks(updateable_tasks)
        else:
            QMessageBox.information(self, "提示", "没有发现需要更新的 Mod。")

    def _process_pending_upgrade(self, data: list[ModSyncInfo2]):
        outdated_tasks = [
            item for item in data if item.mo_info.sync_status == SyncStatus.OUTDATED
        ]
        if outdated_tasks:
            self._execute_batch_tasks(outdated_tasks)
        else:
            QMessageBox.information(self, "提示", "没有发现需要升级的 Mod。")

    # ------------------------------------------------------------------
    # 批量任务
    # ------------------------------------------------------------------

    def _execute_batch_tasks(self, tasks: list[ModSyncInfo2]):
        """内部通用方法：启动进度弹窗执行批量任务"""
        if not tasks:
            return

        worker = self.controller.start_batch(tasks)
        dlg = SyncProgressDialog(worker, self)
        dlg.exec()

        # 批次结束:controller 已统一触发 MO2 refresh,这里只刷新本地模型
        if self.model:
            self.model.invalidate_filter_cache()
            self.model.layoutChanged.emit()
            if self.proxy_model:
                self.proxy_model.invalidate()
            self._schedule_visible_row_widget_rebuild()

    def on_sync_clicked(self, source_row: int):
        """处理同步按钮点击事件"""
        if not self.model:
            return
        item = self.model.item_at(source_row)
        if item is None:
            return
        self._execute_batch_tasks([item])

    def _on_task_updated(self, task: ModSyncInfo2):
        """controller 在主线程落账后的回调:刷新对应行。"""
        if not self.model or not self.proxy_model:
            return
        row = self.model.row_of(task)
        if row is None:
            return
        self.model.refresh_row(row)
        self.proxy_model.invalidate()
        self._schedule_visible_row_widget_rebuild()

    # ------------------------------------------------------------------
    # 可见行 widget 重建
    # ------------------------------------------------------------------

    def _schedule_visible_row_widget_rebuild(self):
        if self._widget_refresh_pending:
            return
        self._widget_refresh_pending = True
        QTimer.singleShot(0, self._rebuild_visible_row_widgets)

    def _rebuild_visible_row_widgets(self):
        self._widget_refresh_pending = False
        if not self.model or not self.proxy_model:
            return

        for proxy_row in self._visible_proxy_rows():
            self._update_action_button(proxy_row)
            self._update_status_card(proxy_row)

    def _visible_proxy_rows(self) -> range:
        if not self.proxy_model:
            return range(0)

        row_count = self.proxy_model.rowCount()
        if row_count == 0:
            return range(0)

        viewport = self.table.viewport()
        if viewport is None:
            return range(0, row_count)

        first_row = self.table.rowAt(0)
        if first_row < 0:
            first_row = 0

        last_row = self.table.rowAt(max(0, viewport.height() - 1))
        if last_row < 0:
            default_height = self.table.verticalHeader().defaultSectionSize()  # type: ignore
            visible_rows = max(1, viewport.height() // max(1, default_height) + 1)
            last_row = min(row_count - 1, first_row + visible_rows)

        buffer_rows = 4
        start = max(0, first_row - buffer_rows)
        stop = min(row_count, last_row + buffer_rows + 1)
        return range(start, stop)

    def _map_from_source(self, source_index: QModelIndex) -> QModelIndex:
        if not self.proxy_model or not source_index.isValid():
            return QModelIndex()
        return self.proxy_model.mapFromSource(source_index)

    def _source_row_for_proxy_row(self, proxy_row: int) -> int | None:
        if not self.proxy_model:
            return None
        proxy_index = self.proxy_model.index(proxy_row, 0)
        source_index = self.proxy_model.mapToSource(proxy_index)
        return source_index.row() if source_index.isValid() else None

    def _update_status_card(self, proxy_row: int):
        """为指定可见行创建并注入状态卡片"""
        if not self.model or not self.proxy_model:
            return

        source_row = self._source_row_for_proxy_row(proxy_row)
        if source_row is None:
            return
        item = self.model.item_at(source_row)
        if item is None:
            return

        status_col_idx = SyncTableModel._ID_TO_INDEX["status"]
        status = item.mo_info.sync_status
        status_style = {
            SyncStatus.SYNCABLE: ("#1976d2", "#e3f2fd"),
            SyncStatus.UPDATEABLE: ("#2e7d32", "#e8f5e9"),
            SyncStatus.OUTDATED: ("#f57c00", "#fff3e0"),
            SyncStatus.SYNCED: ("#757575", "#f5f5f5"),
            SyncStatus.SYNCFAILED: ("#d32f2f", "#ffebee"),
        }
        text = STATUS_LABELS.get(status, status.name)
        color, bg_color = status_style.get(status, ("#7f8c8d", "#ffffff"))

        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        label = QLabel(text)
        label.setFixedSize(65, 22)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet(f"""
            QLabel {{
                color: {color};
                background-color: {bg_color};
                border: 1px solid {color};
                border-radius: 11px;
                font-size: 11px;
                font-weight: bold;
            }}
        """)

        layout.addWidget(label)
        index = self.proxy_model.index(proxy_row, status_col_idx)
        self.table.setIndexWidget(index, container)

    def _update_action_button(self, proxy_row: int):
        """为指定可见行创建并注入操作按钮"""
        if not self.model or not self.proxy_model:
            return

        source_row = self._source_row_for_proxy_row(proxy_row)
        if source_row is None:
            return
        item = self.model.item_at(source_row)
        if item is None:
            return

        action_col_idx = SyncTableModel._ID_TO_INDEX["action"]
        btn_text = "同步"
        btn_style = SYNC_TOOL_SYNC_BUTTON_STYLE

        if item.mo_info.sync_status == SyncStatus.UPDATEABLE:
            btn_text = "更新"
            btn_style += "QPushButton { background-color: #27ae60; }"
        elif item.mo_info.sync_status == SyncStatus.OUTDATED:
            btn_text = "升级"
            btn_style += "QPushButton { background-color: #f39c12; }"
        elif item.mo_info.sync_status == SyncStatus.SYNCED:
            btn_text = "重新同步"
            btn_style += "QPushButton { background-color: #95a5a6; }"

        container_widget = QWidget()
        container_layout = QHBoxLayout(container_widget)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        btn = QPushButton(btn_text)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFixedSize(75, 28)
        btn.setStyleSheet(btn_style)
        btn.clicked.connect(lambda checked, r=source_row: self.on_sync_clicked(r))

        container_layout.addWidget(btn)
        index = self.proxy_model.index(proxy_row, action_col_idx)
        self.table.setIndexWidget(index, container_widget)
