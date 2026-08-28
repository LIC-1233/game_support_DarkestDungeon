"""SyncController:扫描/批量任务的编排层(主线程 QObject)。

职责:
- 持有 gateway(唯一 mobase 出口),UI 与 worker 都不直接碰 mobase;
- 管理后台线程生命周期:旧 DataLoader 退役(留引用直到 finished,防 GC 崩溃),
  SyncWorker 的 request_* 信号统一转接 gateway;
- 在主线程"落账" worker 的 TaskResult(唯一允许修改任务对象的地方);
- refresh 节流:批量结束只调一次 organizer.refresh()。
"""

from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, Qt, pyqtSignal

from ..utils.logger import logger
from .data import (
    ModSyncInfo2,
    SyncEvent,
    SyncStatus,
    TaskResult,
    TransitionError,
    apply_event,
)
from .gateway import GatewayError, MobaseGateway
from .workers import DataLoader, ModCreationContext, SyncWorker

if TYPE_CHECKING:
    from .data import ModXmlData, MoModInfo


class SyncController(QObject):
    # 扫描完成:list[ModSyncInfo2](generation 已校验,直接可用)
    scan_ready = pyqtSignal(list)
    # 扫描失败:错误信息
    scan_failed = pyqtSignal(str)
    # 某个任务的状态在主线程落账完毕(参数是该任务对象,UI 据此刷行)
    task_updated = pyqtSignal(object)
    # 一批任务全部结束(controller 已触发 MO2 refresh)
    batch_finished = pyqtSignal()

    def __init__(self, gateway: MobaseGateway, parent=None):
        super().__init__(parent)
        self._gateway = gateway
        self._generation = 0
        self._loader: DataLoader | None = None
        self._retired_loaders: list[DataLoader] = []
        self._worker: SyncWorker | None = None
        self._workers: set[SyncWorker] = set()  # 存活 worker,防 GC(见 start_batch)
        self._batch_tasks: list[ModSyncInfo2] = []

    # ------------------------------------------------------------------
    # 扫描
    # ------------------------------------------------------------------

    def rescan(self) -> None:
        """触发一次重新扫描(主线程快照 + 后台纯扫描)。"""
        self._generation += 1
        generation = self._generation
        context = self._gateway.snapshot()

        # 旧 loader 退役:断开信号、请求中断、保留引用直到线程结束
        if self._loader is not None and self._loader.isRunning():
            old = self._loader
            try:
                old.data_loaded.disconnect()
                old.data_failed.disconnect()
            except TypeError:
                pass
            old.requestInterruption()
            self._retired_loaders.append(old)
            old.finished.connect(
                lambda loader=old: self._retired_loaders.remove(loader)
            )

        loader = DataLoader(generation, context)
        loader.data_loaded.connect(self._on_loaded)
        loader.data_failed.connect(self._on_scan_failed)
        self._loader = loader
        loader.start()

    def _on_loaded(self, generation: int, data: list) -> None:
        if generation != self._generation:
            return  # 过期的扫描结果,丢弃
        self.scan_ready.emit(data)

    def _on_scan_failed(self, generation: int, message: str) -> None:
        if generation != self._generation:
            return
        self.scan_failed.emit(message)

    # ------------------------------------------------------------------
    # 批量同步
    # ------------------------------------------------------------------

    def start_batch(self, tasks: list[ModSyncInfo2]) -> SyncWorker:
        """启动一批同步任务,返回 worker 供进度框连接显示信号。

        request_* 信号(BlockingQueuedConnection)由这里统一转接 gateway;
        UI 只连接进度类信号。
        """
        worker = SyncWorker(tasks)
        worker.request_create_mod.connect(
            self._on_request_create_mod,
            type=Qt.ConnectionType.BlockingQueuedConnection,  # type: ignore
        )
        worker.request_save_settings.connect(
            self._on_request_save_settings,
            type=Qt.ConnectionType.BlockingQueuedConnection,  # type: ignore
        )
        worker.request_update_metadata.connect(
            self._on_request_update_metadata,
            type=Qt.ConnectionType.BlockingQueuedConnection,  # type: ignore
        )
        worker.task_finished.connect(self._on_task_result)
        worker.finished_all.connect(self._on_batch_done)
        # 持有引用直到线程真正结束(finished 之后才丢弃):
        # 防止所有 Python 引用提前被 GC 导致 QThread
        # "Destroyed while thread is still running" 崩溃
        self._workers.add(worker)
        worker.finished.connect(lambda w=worker: self._workers.discard(w))
        self._worker = worker
        self._batch_tasks = tasks
        worker.start()
        return worker

    def is_batch_running(self) -> bool:
        """是否有同步批次正在执行。"""
        return self._worker is not None and self._worker.isRunning()

    def cancel_active_batch(self) -> None:
        """请求中止正在执行的批次(协作式,worker 在下个检查点退出)。"""
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.cancel()

    # ---- worker → 主线程 RPC 的 gateway 转接 ----

    def _on_request_create_mod(self, ctx: ModCreationContext) -> None:
        try:
            ref = self._gateway.create_mod(ctx.name)
        except GatewayError as e:
            ctx.success = False
            ctx.error_msg = str(e)
            return
        ctx.success = True
        ctx.created_path = ref.path
        ctx.created_name = ref.name

    def _on_request_save_settings(self, mod_name: str, mo_info: "MoModInfo") -> None:
        try:
            self._gateway.write_state(mod_name, mo_info)
        except GatewayError as e:
            # 单次保存失败不中断任务(与旧行为一致),日志留痕
            logger.warning(f"保存插件设置失败: {e}")

    def _on_request_update_metadata(
        self, mod_name: str, xml_data: "ModXmlData"
    ) -> None:
        try:
            self._gateway.apply_metadata(mod_name, xml_data)
        except GatewayError as e:
            logger.warning(f"更新元数据失败: {e}")

    # ---- 结果落账(主线程,唯一修改任务对象的地方) ----

    def _on_task_result(self, result: TaskResult) -> None:
        task = self._task_by_key(result.key)
        if task is None:
            logger.warning(f"收到未知任务的同步结果: {result.key}")
            return

        if result.ok and result.mo_info is not None:
            task.mo_info = result.mo_info
        else:
            # 失败:保持原 mo_info,仅降级状态
            task.mo_info.sync_status = SyncStatus.SYNCFAILED

        self.task_updated.emit(task)

    def _task_by_key(self, key: str) -> ModSyncInfo2 | None:
        for task in self._batch_tasks:
            if task.mo_info.name == key:
                return task
        return None

    def _on_batch_done(self) -> None:
        # 批量结束统一刷新一次 MO2(全盘重扫,昂贵;不能每个 mod 刷一次)
        self._gateway.request_refresh()
        self._worker = None
        self._batch_tasks = []
        self.batch_finished.emit()

    # ------------------------------------------------------------------
    # 手动操作
    # ------------------------------------------------------------------

    def save_setting(self, key: str, value) -> None:
        """持久化插件全局设置(主题等)。失败静默——仅影响偏好。"""
        try:
            self._gateway.save_setting(key, value)
        except GatewayError:
            logger.warning(f"保存插件设置失败: {key}={value}")

    def mark_synced(self, task: ModSyncInfo2) -> str | None:
        """右键"设为已就绪"。成功返回 None,失败返回面向用户的错误信息。"""
        try:
            apply_event(task, SyncEvent.MARK_SYNCED)
        except TransitionError as e:
            return str(e)
        try:
            self._gateway.write_state(task.mo_info.name, task.mo_info)
        except GatewayError as e:
            return str(e)
        self.task_updated.emit(task)
        return None
