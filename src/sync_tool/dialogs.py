"""同步工具对话框组件"""

from pathlib import Path

import mobase
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..utils.logger import logger
from .data_types import ModSyncInfo2, ModXmlData, MoModInfo
from .workers import ModCreationContext, SyncManager, SyncWorker


# TODO: 手动取消一次全部同步后关闭插件窗口再打开，会再弹出来全部同步自动开始，需要修复这个问题（可能是 SyncManager 没有正确重置导致的）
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
        self.worker: SyncWorker | None = None
        self.btn_cancel.clicked.connect(self.on_cancel)

    def start_sync(self, tasks: list[ModSyncInfo2], organizer: mobase.IOrganizer):
        self.worker = SyncWorker(tasks)
        self.worker.request_create_mod.connect(
            self.on_request_create_mod,
            type=Qt.ConnectionType.BlockingQueuedConnection,  # type: ignore
        )
        self.worker.request_save_settings.connect(
            self.on_request_save_settings,
            type=Qt.ConnectionType.BlockingQueuedConnection,  # type: ignore
        )
        self.worker.request_update_metadata.connect(
            self.on_request_update_metadata,
            type=Qt.ConnectionType.BlockingQueuedConnection,  # type: ignore
        )
        self.worker.request_info_msg.connect(
            self.on_info,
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
            mod_interface = self._organizer.createMod(mobase.GuessedString(ctx.name))

            if mod_interface:
                ctx.success = True

                # 在主线程提取属性，存入 Context
                # 这样 Worker 就不需要调用 mod_interface 的方法了
                ctx.created_path = Path(mod_interface.absolutePath())
                ctx.created_name = mod_interface.name()
            else:
                ctx.success = False
                ctx.error_msg = "Organizer 返回了空的 Mod 接口"
            self._organizer.refresh()  # 刷新以确保 Mod 列表更新
        except Exception as e:
            ctx.success = False
            ctx.error_msg = str(e)  # 捕获错误传回

    # TODO: 线程安全，但是无法获取最新的 mod_interface 实例，可能导致设置保存失败，如果直接传 mod_interface 会有线程安全问题
    def on_request_update_metadata(self, mod_name: str, xml_data: ModXmlData):
        """[新增] 在主线程安全更新 Mod 元数据"""
        mod = self._organizer.modList().getMod(mod_name)
        if not mod:
            logger.warning(f"无法找到 Mod 来更新元数据: {mod_name}")
            return

        try:
            # 这里的操作是安全的，因为我们在主线程
            if xml_data.versions:
                mod.setVersion(mobase.VersionInfo(*xml_data.versions))

            current_categories = mod.categories()
            for tag in xml_data.tags:
                if tag not in current_categories:
                    mod.addCategory(str(tag))

            if not mod.url() and xml_data.published_file_id:
                mod.setUrl(
                    f"https://steamcommunity.com/sharedfiles/filedetails/?id={xml_data.published_file_id}"
                )
        except Exception as e:
            logger.error(f"Error updating metadata for {mod_name}: {e}")

    def on_request_save_settings(self, mod_name: str, mo_info: MoModInfo):
        """在主线程中安全地保存插件设置"""
        try:
            # 获取最新的 mod_interface 实例
            mod_interface = self._organizer.modList().getMod(mod_name)
            if mod_interface:
                # 调用 MoModInfo 自己的方法，因为现在我们在主线程，这是安全的
                mo_info.save_to_plugin_settings(
                    mod_interface,
                    self._manager.workshop_path or Path(),
                    self._manager.local_mods_path,
                )
                logger.info(f"设置已保存到 Mod: {mod_interface.name()}")
            else:
                # 这种情况可能发生，如果 mod 刚刚被删除了
                logger.warning(f"无法找到 Mod 来保存设置: {mod_name}")
                pass
        except Exception as e:
            # 记录日志，不要弹窗打断流程
            logger.error(f"Error saving settings for {mod_name}: {e}")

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

    def on_info(self, msg):
        QMessageBox.information(self, "信息", msg)

    def on_error(self, msg):
        QMessageBox.critical(self, "错误", msg)
        self.on_cancel()
