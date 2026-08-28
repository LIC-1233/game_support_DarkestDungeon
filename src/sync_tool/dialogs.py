"""同步进度对话框:任务清单式进度(逐个点亮)+ 失败重试。

worker 的 request_*(RPC)信号由 controller 转接 gateway,本对话框只连接
进度类信号;display 期间模态 exec() 保证主线程事件循环存活,
这是 BlockingQueuedConnection 成立的前提(见 mobase 线程手册 §4 模式 B)。

失败项:行内 ✕ 标红,tooltip 显示错误全文;结束后出现 [重试失败的]。
"""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .data import SyncStatus, TaskResult
from .workers import SyncWorker

_PENDING = "○"
_RUNNING = "●"
_DONE = "✓"
_FAILED = "✕"
_CANCELLED = "⊘"


class SyncProgressDialog(QDialog):
    def __init__(self, worker: SyncWorker, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("同步进度")
        self.resize(520, 460)
        self.setModal(True)

        self._worker = worker
        self._ok_count = 0
        self._fail_count = 0
        self._cancelled_count = 0
        self._cancelled = False
        # 对外属性:结束后由 ui 读取
        self.retry = False
        self.failed_tasks = []

        self._row_by_key: dict[str, int] = {}
        self._failed_keys: set[str] = set()

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # 总进度
        self.lbl_total = QLabel("总进度:")
        self.bar_total = QProgressBar()
        layout.addWidget(self.lbl_total)
        layout.addWidget(self.bar_total)

        # 当前文件进度
        self.lbl_current = QLabel("当前任务:")
        self.bar_current = QProgressBar()
        layout.addWidget(self.lbl_current)
        layout.addWidget(self.bar_current)

        # 状态信息
        self.lbl_status = QLabel("准备就绪...")
        self.lbl_status.setObjectName("muted")
        layout.addWidget(self.lbl_status)

        # 任务清单:每个 mod 一行,逐个点亮
        self.task_list = QListWidget()
        layout.addWidget(self.task_list, 1)
        for i, task in enumerate(worker.tasks):
            name = task.mo_info.name
            item = QListWidgetItem(f" {_PENDING}  {name}")
            self.task_list.addItem(item)
            self._row_by_key[task.mo_info.name] = i

        # 结束汇总 + 重试
        self.lbl_summary = QLabel("")
        self.lbl_summary.hide()
        layout.addWidget(self.lbl_summary)
        self.btn_retry = QPushButton("重试失败的")
        self.btn_retry.setObjectName("primary")
        self.btn_retry.hide()
        self.btn_retry.clicked.connect(self._on_retry)
        layout.addWidget(self.btn_retry, 0, Qt.AlignmentFlag.AlignCenter)

        # 取消按钮
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.on_cancel)

        self.setStyleSheet(theme.current().qss())
        self._style_row_states()

        # 连接信号:只连进度/状态/结果,不连 request_* RPC 信号
        self._worker.progress_total.connect(self.on_progress_total)
        self._worker.progress_current.connect(self.on_progress_current)
        self._worker.status_msg.connect(self.lbl_status.setText)
        self._worker.task_finished.connect(self.on_task_finished)
        self._worker.finished_all.connect(self.on_finished_all)

    # ------------------------------------------------------------------
    def on_progress_total(self, current: int, total: int):
        self.bar_total.setMaximum(total)
        self.bar_total.setValue(current)
        self.lbl_total.setText(f"总进度 ({current}/{total}):")
        # 当前行标记为进行中
        if 0 <= current < total:
            item = self.task_list.item(current)
            if item is not None:
                item.setText(item.text().replace(_PENDING, _RUNNING, 1))
                self._color_item(current, theme.current().gold)

    def on_progress_current(self, current: int, total: int):
        self.bar_current.setMaximum(total)
        self.bar_current.setValue(current)

    def on_task_finished(self, result: TaskResult):
        row = self._row_by_key.get(result.key)
        if row is None:
            return
        item = self.task_list.item(row)
        if item is None:
            return

        # 替换行首状态符(○/● → ✓/✕/⊘)
        mark = _DONE if result.ok else (_CANCELLED if result.cancelled else _FAILED)
        text = item.text()
        for prefix in (_PENDING, _RUNNING):
            if prefix in text:
                item.setText(text.replace(prefix, mark, 1))
                break

        if result.ok:
            self._ok_count += 1
            self._color_item(row, theme.current().gold)
        elif result.cancelled:
            # 取消 ≠ 失败:不计失败、不进重试列表
            self._cancelled_count += 1
            self._color_item(row, theme.current().text_muted)
        else:
            self._fail_count += 1
            self._failed_keys.add(result.key)
            item.setToolTip(result.error or "未知错误")
            failed_color = theme.current().status.get(SyncStatus.SYNCFAILED)
            self._color_item(row, failed_color.fg if failed_color else "#C43E3E")

    def _color_item(self, row: int, color: str):
        item = self.task_list.item(row)
        if item is not None:
            item.setForeground(QColor(color))

    def _style_row_states(self):
        t = theme.current()
        # 待办行用次要色,状态色在完成时逐行设置
        for i in range(self.task_list.count()):
            item = self.task_list.item(i)
            if item is not None:
                item.setForeground(QColor(t.text_secondary))

    # ------------------------------------------------------------------
    def on_finished_all(self):
        self._cancelled = self._worker._is_cancelled

        if self._fail_count == 0 and not self._cancelled:
            self.accept()  # 全部成功,直接关
            return

        # 有失败或被取消:停住让用户看清,再决定重试或关闭
        parts = [f"完成 {self._ok_count}"]
        if self._cancelled_count:
            parts.append(f"取消 {self._cancelled_count}")
        if self._fail_count:
            parts.append(f"失败 {self._fail_count}")
        self.lbl_summary.setText("—— " + " · ".join(parts) + " ——")
        self.lbl_summary.setObjectName("secondary")
        self.lbl_summary.show()
        if self._fail_count:
            # 收集失败任务对象供重试(取消的不算)
            self.failed_tasks = [
                t for t in self._worker.tasks if t.mo_info.name in self._failed_keys
            ]
            self.btn_retry.show()
        self.btn_cancel.setText("关闭")
        self.btn_cancel.setEnabled(True)

    def _on_retry(self):
        self.retry = True
        self.accept()

    def reject(self):
        """X 按钮 / Esc 也走安全取消:绝不允许 worker 脱离视线在后台狂奔。"""
        if self._worker and self._worker.isRunning():
            self.on_cancel()
        else:
            super().reject()

    def on_cancel(self):
        """
        [安全取消]
        千万不要在这里调用 self.worker.wait():主线程若不处理事件,
        阻塞在 BlockingQueuedConnection 上的 worker 会与主线程互等死锁
        (手册 §4 模式 B 前提 1)。让 worker 在下一次循环检查时自行退出,
        退出后触发 finished_all -> 收尾/关闭。
        """
        if self._worker and self._worker.isRunning():
            self.lbl_status.setText("正在停止任务...")
            self.btn_cancel.setEnabled(False)  # 防止重复点击
            self._worker.cancel()
        else:
            super().reject()
