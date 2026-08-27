"""同步进度对话框:纯展示组件。

worker 的 request_*(RPC)信号由 controller 转接 gateway,本对话框只连接
进度类信号;display 期间模态 exec() 保证主线程事件循环存活,
这是 BlockingQueuedConnection 成立的前提(手册 §4 模式 B)。

同步失败不再弹模态消息框阻塞 worker,而是追加到对话框内日志区。
"""

from PyQt6.QtWidgets import (
    QDialog,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .data import TaskResult
from .workers import SyncWorker


class SyncProgressDialog(QDialog):
    def __init__(self, worker: SyncWorker, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("同步进度")
        self.resize(560, 420)
        self.setModal(True)  # 模态窗口,阻塞父窗口交互

        self._worker = worker
        self._ok_count = 0
        self._fail_count = 0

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

        # 失败日志(替代逐个确认的模态弹窗,worker 不再被阻塞)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("同步过程中出现的问题会显示在这里")
        layout.addWidget(self.log, 1)

        # 取消按钮
        self.btn_cancel = QPushButton("取消")
        layout.addWidget(self.btn_cancel)

        self.setLayout(layout)

        # 连接信号:只连进度/状态/结果,不连 request_* RPC 信号
        self._worker.progress_total.connect(self.update_total)
        self._worker.progress_current.connect(self.update_current)
        self._worker.status_msg.connect(self.lbl_status.setText)
        self._worker.task_finished.connect(self.on_task_finished)
        self._worker.finished_all.connect(self.accept)  # 完成后关闭窗口
        self.btn_cancel.clicked.connect(self.on_cancel)

    def update_total(self, current, total):
        self.bar_total.setMaximum(total)
        self.bar_total.setValue(current)
        self.lbl_total.setText(f"总进度 ({current}/{total}):")

    def update_current(self, current, total):
        self.bar_current.setMaximum(total)
        self.bar_current.setValue(current)

    def on_task_finished(self, result: TaskResult):
        name = result.mo_info.name if result.mo_info else result.key
        if result.ok:
            self._ok_count += 1
        else:
            self._fail_count += 1
            self.log.appendPlainText(f"❌ [{name}] {result.error or '未知错误'}")

    def on_cancel(self):
        """
        [安全取消]
        千万不要在这里调用 self.worker.wait():主线程若不处理事件,
        阻塞在 BlockingQueuedConnection 上的 worker 会与主线程互等死锁
        (手册 §4 模式 B 前提 1)。让 worker 在下一次循环检查时自行退出,
        退出后触发 finished_all -> self.accept() 关闭窗口。
        """
        if self._worker and self._worker.isRunning():
            self.lbl_status.setText("正在停止任务...")
            self.btn_cancel.setEnabled(False)  # 禁用按钮防止重复点击
            self._worker.cancel()
        else:
            self.reject()

    def accept(self) -> None:
        if self._fail_count:
            self.log.appendPlainText(
                f"—— 完成 {self._ok_count},失败 {self._fail_count} ——"
            )
        super().accept()
