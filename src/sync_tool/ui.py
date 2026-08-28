"""同步工具主窗口(主从布局):左列表 + 右详情。

mobase 相关的一切经 controller/gateway;本类只负责窗口、布局与交互。
"""

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .controller import SyncController
from .data import ModSyncInfo2, PostLoadAction, SyncStatus
from .detail import DetailPanel
from .dialogs import SyncProgressDialog
from .models import SyncListModel, SyncListProxyModel
from .views import ModListView
from .widgets import StatusFilterBar, Toast


class SyncUI(QWidget):
    def __init__(self, controller: SyncController, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.model: SyncListModel | None = None
        self.proxy_model: SyncListProxyModel | None = None
        self._pending_action = PostLoadAction.NONE
        self._loading_dots = 0

        self.setWindowTitle("DD Mod Sync Tool")
        self.resize(1080, 680)
        self.setMinimumSize(880, 480)  # 布局下限,防止内容把窗口顶大
        self._build_ui()
        self.setStyleSheet(theme.current().qss())

        controller.scan_ready.connect(self.on_data_loaded)
        controller.scan_failed.connect(self.on_scan_failed)
        controller.task_updated.connect(self._on_task_updated)

        self.refresh_data()

    # ------------------------------------------------------------------
    # 布局
    # ------------------------------------------------------------------

    def _build_ui(self):
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 14, 20, 14)
        layout.setSpacing(12)

        layout.addLayout(self._build_header())
        layout.addLayout(self._build_toolbar())

        # 内容区:扫描中 / 主从布局
        self.container_stack = QStackedWidget()
        self.container_stack.addWidget(self._build_loading_page())
        self.container_stack.addWidget(self._build_master_detail())
        layout.addWidget(self.container_stack, 1)

        layout.addLayout(self._build_footer())
        self.setLayout(layout)

        self.toast = Toast(self)

    def _build_header(self) -> QHBoxLayout:
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        subtitle = QLabel("D A R K E S T  D U N G E O N")
        subtitle.setObjectName("subtitle")
        title = QLabel("模组同步工具")
        title.setObjectName("title")
        title_box.addWidget(subtitle)
        title_box.addWidget(title)

        header = QHBoxLayout()
        header.addLayout(title_box)
        header.addStretch()

        self.btn_theme = QPushButton("☀ 浅色")
        self.btn_theme.setFixedWidth(88)
        self.btn_theme.setToolTip("切换 明/暗 主题")
        self.btn_theme.clicked.connect(self._toggle_theme)
        header.addWidget(self.btn_theme)
        return header

    def _build_toolbar(self) -> QHBoxLayout:
        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        self.filter_bar = StatusFilterBar()
        self.filter_bar.filter_changed.connect(self._on_status_filter_changed)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索 ID / 状态 / 名称 / 路径")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumWidth(220)
        self.search_input.setFixedWidth(260)
        self.search_input.textChanged.connect(self._on_filter_text_changed)

        self.btn_sync_all = self._build_toolbar_button(
            "全部同步", "primary", self.run_all_sync
        )
        self.btn_update_all = self._build_toolbar_button(
            "全部更新", "", self.run_all_update
        )
        self.btn_upgrade_all = self._build_toolbar_button(
            "全部升级", "", self.run_all_upgrade
        )
        self.btn_refresh = self._build_toolbar_button("刷新数据", "", self.refresh_data)

        toolbar.addWidget(self.filter_bar, 1)
        toolbar.addWidget(self.search_input)
        toolbar.addWidget(self.btn_sync_all)
        toolbar.addWidget(self.btn_update_all)
        toolbar.addWidget(self.btn_upgrade_all)
        toolbar.addWidget(self.btn_refresh)
        return toolbar

    def _build_toolbar_button(self, text: str, role: str, slot) -> QPushButton:
        button = QPushButton(text)
        if role:
            button.setObjectName(role)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    def _build_loading_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.addStretch()
        self.loading_label = QLabel("正在扫描 Mod 数据")
        self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading_label.setStyleSheet("font-size: 16px;")
        self.loading_label.setObjectName("secondary")
        v.addWidget(self.loading_label)
        v.addStretch()

        self._loading_timer = QTimer(self)
        self._loading_timer.setInterval(400)
        self._loading_timer.timeout.connect(self._animate_loading_dots)
        return page

    def _build_master_detail(self) -> QWidget:
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        self.list_view = ModListView(self)
        self.list_view.setMinimumWidth(300)
        self.detail_panel = DetailPanel()
        self.detail_panel.sync_clicked.connect(self._on_detail_action)
        splitter.addWidget(self.list_view)
        splitter.addWidget(self.detail_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([560, 440])
        return splitter

    def _build_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.addStretch()
        btn_close = QPushButton("关闭窗口")
        btn_close.setFixedSize(100, 32)
        btn_close.clicked.connect(self.close)
        footer.addWidget(btn_close)
        return footer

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
        """设置待执行动作并触发扫描(pending 必须在扫描期间存活)。"""
        self._pending_action = action
        self.refresh_data(clear_pending=False)

    def refresh_data(self, clear_pending: bool = True):
        """重新扫描数据并刷新 UI。

        手动入口(刷新按钮/开窗)清空待执行动作,防止旧动作在
        下次加载时被意外执行(旧版"取消全部同步后关窗重开又自动开始");
        批量按钮经 _run_with_action 传入 clear_pending=False 保留动作。
        """
        if clear_pending:
            self._pending_action = PostLoadAction.NONE
        self._set_loading_state(True)
        self.controller.rescan()

    def on_data_loaded(self, data: list[ModSyncInfo2]):
        self.model = SyncListModel(data)
        self.proxy_model = SyncListProxyModel(self)
        self.proxy_model.setSourceModel(self.model)
        self.proxy_model.set_filter_text(self.search_input.text())
        self.proxy_model.set_status_filter(self.filter_bar.active_filter())
        self.proxy_model.sort(0, Qt.SortOrder.AscendingOrder)

        self.list_view.setModel(self.proxy_model)
        selection_model = self.list_view.selectionModel()
        if selection_model is not None:
            selection_model.currentRowChanged.connect(self._on_current_changed)

        self._update_filter_bar_counts()
        self._set_loading_state(False)

        # 默认选中第一行,详情面板立即有内容
        if self.proxy_model.rowCount() > 0:
            self.list_view.setCurrentIndex(self.proxy_model.index(0, 0))
        else:
            self.detail_panel.show_item(None)

        # 一次性消费待执行动作
        action = self._pending_action
        self._pending_action = PostLoadAction.NONE
        if action == PostLoadAction.SYNC_ALL:
            self._process_pending(data, SyncStatus.SYNCABLE, "同步")
        elif action == PostLoadAction.UPDATE_ALL:
            self._process_pending(data, SyncStatus.UPDATEABLE, "更新")
        elif action == PostLoadAction.UPGRADE_ALL:
            self._process_pending(data, SyncStatus.OUTDATED, "升级")

    def on_scan_failed(self, message: str):
        self._set_loading_state(False)
        from PyQt6.QtWidgets import QMessageBox

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("扫描失败")
        box.setText(f"扫描 Mod 数据时出错:\n{message}")
        box.setStyleSheet(theme.current().qss())
        box.exec()

    def _process_pending(self, data: list[ModSyncInfo2], status: SyncStatus, verb: str):
        tasks = [item for item in data if item.mo_info.sync_status == status]
        if tasks:
            self._execute_batch_tasks(tasks)
        else:
            self.toast.show_message(f"没有发现需要{verb}的 Mod")

    # ------------------------------------------------------------------
    # 过滤与选中联动
    # ------------------------------------------------------------------

    def _on_filter_text_changed(self, text: str):
        if self.proxy_model:
            self.proxy_model.set_filter_text(text)

    def _on_status_filter_changed(self, status):
        if self.proxy_model:
            self.proxy_model.set_status_filter(status)
            if self.proxy_model.rowCount() > 0:
                self.list_view.setCurrentIndex(self.proxy_model.index(0, 0))
            else:
                self.detail_panel.show_item(None)

    def _on_current_changed(self, current, _previous):
        if not self.proxy_model or not current.isValid():
            return
        source_index = self.proxy_model.mapToSource(current)
        if not source_index.isValid() or self.model is None:
            return
        item = self.model.item_at(source_index.row())
        self.detail_panel.show_item(item)

    def _on_task_updated(self, task: ModSyncInfo2):
        """controller 在主线程落账后的回调:刷新对应行与详情。"""
        if not self.model or not self.proxy_model:
            return
        row = self.model.row_of(task)
        if row is None:
            return
        self.model.refresh_row(row)  # dynamicSortFilter 自动重排
        self._update_filter_bar_counts()

        # 若正选中该任务,同步刷新详情
        current = self.list_view.currentIndex()
        if current.isValid():
            source_index = self.proxy_model.mapToSource(current)
            if source_index.isValid():
                item = self.model.item_at(source_index.row())
                if item is task:
                    self.detail_panel.show_item(task)

    def _update_filter_bar_counts(self):
        if self.model is None:
            return
        counts: dict[SyncStatus, int] = {}
        for i in range(self.model.rowCount()):
            item = self.model.item_at(i)
            if item is not None:
                status = item.mo_info.sync_status
                counts[status] = counts.get(status, 0) + 1
        self.filter_bar.update_counts(counts)

    def _animate_loading_dots(self):
        self._loading_dots = (self._loading_dots + 1) % 4
        self.loading_label.setText("正在扫描 Mod 数据" + "." * self._loading_dots)

    def _set_loading_state(self, loading: bool):
        self.container_stack.setCurrentIndex(0 if loading else 1)
        for btn in (
            self.btn_refresh,
            self.btn_sync_all,
            self.btn_update_all,
            self.btn_upgrade_all,
            self.btn_theme,
        ):
            btn.setEnabled(not loading)
        self.search_input.setEnabled(not loading)
        if loading:
            self._loading_timer.start()
        else:
            self._loading_timer.stop()

    # ------------------------------------------------------------------
    # 批量任务
    # ------------------------------------------------------------------

    def _on_detail_action(self, task: ModSyncInfo2):
        self._execute_batch_tasks([task])

    def _execute_batch_tasks(self, tasks: list[ModSyncInfo2]):
        """内部通用方法：启动进度弹窗执行批量任务"""
        if not tasks:
            return

        worker = self.controller.start_batch(tasks)
        dlg = SyncProgressDialog(worker, self)
        dlg.exec()

        if dlg.retry and dlg.failed_tasks:
            self._execute_batch_tasks(dlg.failed_tasks)

    # ------------------------------------------------------------------
    # 主题
    # ------------------------------------------------------------------

    def _toggle_theme(self):
        new_name = "light" if theme.current().is_dark else "dark"
        theme.set_theme(new_name)
        self.controller.save_setting("theme", new_name)
        self._apply_current_theme()

    def _apply_current_theme(self):
        t = theme.current()
        self.setStyleSheet(t.qss())
        self.btn_theme.setText("☀ 浅色" if t.is_dark else "☾ 暗色")
        self.filter_bar.refresh_theme()
        self.detail_panel.refresh_theme()
        viewport = self.list_view.viewport()
        if viewport is not None:
            viewport.update()
        theme.apply_dark_title_bar(self)

    def showEvent(self, a0):
        super().showEvent(a0)
        # winId 就绪后设置 DWM 暗色标题栏(仅首次需要)
        if not getattr(self, "_titlebar_done", False):
            self._titlebar_done = True
            theme.apply_dark_title_bar(self)

    def closeEvent(self, a0):
        """关窗兜底:仍有批次在跑时先询问,避免 worker 脱离视线后台狂奔。"""
        if self.controller.is_batch_running():
            from PyQt6.QtWidgets import QMessageBox

            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("同步仍在进行")
            box.setText("同步仍在后台进行,关闭窗口将中止剩余任务。\n是否中止并关闭?")
            box.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            box.setDefaultButton(QMessageBox.StandardButton.No)
            box.setStyleSheet(theme.current().qss())
            if box.exec() != QMessageBox.StandardButton.Yes:
                if a0 is not None:
                    a0.ignore()
                return
            self.controller.cancel_active_batch()
        super().closeEvent(a0)
