"""同步工具主窗口"""

import mobase
from PyQt6.QtCore import QModelIndex, Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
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
    SYNC_TOOL_CHECKBOX_STYLE,
    SYNC_TOOL_CLOSE_BUTTON_STYLE,
    SYNC_TOOL_SYNC_BUTTON_STYLE,
    SYNC_TOOL_TABLE_STYLE,
    SYNC_TOOL_WINDOW_TITLE_STYLE,
)
from .constants import PLUGIN_NAME
from .data_types import ModSyncInfo2, PostLoadAction, SyncStatus
from .dialogs import SyncProgressDialog
from .logic import SyncManager
from .models import STATUS_LABELS, SyncFilterProxyModel, SyncTableModel
from .views import CustomTableView
from .workers import DataLoader


class SyncUI(QWidget):
    def __init__(self, organizer: mobase.IOrganizer, manager: SyncManager, parent=None):
        super().__init__(parent=parent)
        self._organizer = organizer
        self._manager = manager
        self._pending_action = PostLoadAction.NONE
        self.model: SyncTableModel | None = None
        self.proxy_model: SyncFilterProxyModel | None = None
        self._widget_refresh_pending = False
        self._loader_generation = 0

        self.setWindowTitle("DD Mod Sync Tool")
        self.resize(1200, 700)
        self._build_ui()
        self._start_loader()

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

        self.chk_auto_sync = self._build_setting_checkbox(
            "开启Mod自动同步 (Auto Sync)",
            "auto_sync_enabled",
            self._on_auto_sync_toggled,
        )
        self.chk_auto_update = self._build_setting_checkbox(
            "开启Mod自动更新 (Auto Update)",
            "auto_update_enabled",
            self._on_auto_update_toggled,
        )
        self.chk_auto_sync.setVisible(False)
        self.chk_auto_update.setVisible(False)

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

        toolbar.addWidget(self.chk_auto_sync)
        toolbar.addWidget(self.chk_auto_update)
        toolbar.addWidget(self.search_input)
        toolbar.addWidget(self.btn_clear_filter)
        toolbar.addStretch()
        toolbar.addWidget(self.btn_sync_all)
        toolbar.addWidget(self.btn_update_all)
        toolbar.addWidget(self.btn_upgrade_all)
        toolbar.addWidget(self.btn_refresh)
        return toolbar

    def _build_setting_checkbox(self, text: str, key: str, slot) -> QCheckBox:
        checkbox = QCheckBox(text)
        checkbox.setStyleSheet(SYNC_TOOL_CHECKBOX_STYLE)
        checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
        checkbox.setChecked(bool(self._organizer.pluginSetting(PLUGIN_NAME, key)))
        checkbox.toggled.connect(slot)
        return checkbox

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

    def _start_loader(self):
        self._loader_generation += 1
        scan_context = self._manager.create_scan_context()
        self.loader = DataLoader(self._loader_generation, scan_context)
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

        self._set_loading_state(True)

        if hasattr(self, "loader") and self.loader.isRunning():
            self.loader.requestInterruption()
            try:
                self.loader.data_loaded.disconnect(self.on_data_loaded)
            except TypeError:
                pass

        self._start_loader()

    def on_data_loaded(self, generation: int, data: list[ModSyncInfo2]):
        if generation != self._loader_generation:
            return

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

        if self._pending_action == PostLoadAction.SYNC_ALL:
            self._process_pending_sync(data)
        elif self._pending_action == PostLoadAction.UPDATE_ALL:
            self._process_pending_update(data)
        elif self._pending_action == PostLoadAction.UPGRADE_ALL:
            self._process_pending_upgrade(data)
        self._pending_action = PostLoadAction.NONE
        self._organizer.refresh()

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

    def _execute_batch_tasks(self, tasks: list[ModSyncInfo2]):
        """内部通用方法：调用进度弹窗执行批量任务"""
        if not tasks:
            return

        dlg = SyncProgressDialog(self._manager, self._organizer, self)
        dlg.start_sync(tasks, self._organizer)

        if dlg.exec() == QDialog.DialogCode.Accepted and self.model:
            self.model.invalidate_filter_cache()
            self.model.layoutChanged.emit()
            if self.proxy_model:
                self.proxy_model.invalidate()
            self._schedule_visible_row_widget_rebuild()

    def _on_auto_sync_toggled(self, checked: bool):
        """当自动同步勾选框状态改变时触发"""
        self._organizer.setPluginSetting(PLUGIN_NAME, "auto_sync_enabled", checked)

    def _on_auto_update_toggled(self, checked: bool):
        """当自动更新勾选框状态改变时触发"""
        self._organizer.setPluginSetting(PLUGIN_NAME, "auto_update_enabled", checked)

    def on_sync_clicked(self, source_row: int):
        """处理同步按钮点击事件"""
        if not self.model or source_row < 0 or source_row >= self.model.rowCount():
            return

        item = self.model._data[source_row]
        dlg = SyncProgressDialog(self._manager, self._organizer, self)
        dlg.start_sync([item], self._organizer)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.model.refresh_row(source_row)
            source_index = self.model.index(source_row, 0)
            proxy_index = self._map_from_source(source_index)
            self._refresh_source_row(proxy_index)
            self._organizer.refresh()

    def _refresh_source_row(
        self, proxy_index: QModelIndex, status_changed: bool = False
    ):
        if not self.model or not self.proxy_model or not proxy_index.isValid():
            return

        source_index = self.proxy_model.mapToSource(proxy_index)
        if not source_index.isValid():
            return

        source_row = source_index.row()
        if status_changed:
            self.model.refresh_row(source_row)
            self.proxy_model.invalidate()
            proxy_index = self._map_from_source(self.model.index(source_row, 0))
            if not proxy_index.isValid():
                self._schedule_visible_row_widget_rebuild()
                return

        self._update_action_button(proxy_index.row())
        self._update_status_card(proxy_index.row())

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

        status_col_idx = SyncTableModel._ID_TO_INDEX["status"]
        item = self.model._data[source_row]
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

        action_col_idx = SyncTableModel._ID_TO_INDEX["action"]
        item = self.model._data[source_row]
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
