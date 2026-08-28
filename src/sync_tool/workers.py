"""后台执行单元:SyncWorker(文件复制)、DataLoader(扫描)、IconLoaderRunnable(图标)。

线程协议(见 docs/mobase_threading_manual.md 模式 A/B):
- worker 绝不修改传入的任务对象 —— 需要回传的变更打包进 TaskResult,
  由 controller 在主线程"落账";
- 需要 MO2 操作时,通过 BlockingQueuedConnection 信号同步 RPC 到主线程
  (模态进度框保证主线程事件循环存活,emit 会释放 GIL);
- 信号载荷只含纯数据(data.py 里的类型),绝不传 mobase 对象。
"""

import shutil
from dataclasses import replace
from pathlib import Path
from time import time

from PyQt6.QtCore import QObject, QRunnable, QThread, pyqtSignal
from PyQt6.QtGui import QImage

from ..utils.dd_xml_parse import parse_project_xml
from ..utils.logger import LogTimer, logger_worker
from .constants import (
    LEGACY_ICON_PATTERN,
    LEGACY_XML_PATTERN,
)
from .data import ModSyncInfo2, MoModInfo, ScanContext, SyncStatus, TaskResult
from .scanner import scan


class ModCreationContext:
    """worker → 主线程的创建 Mod 请求载体。

    Worker 构造并发出,主线程经 gateway 回填结果(纯字符串/路径),Worker 读取。
    """

    def __init__(self, name: str):
        self.name = name
        self.created_path: Path
        self.created_name: str
        self.success = False
        self.error_msg: str | None = None


class SyncWorker(QThread):
    # 进度信号(queued 回主线程,驱动进度框)
    progress_total = pyqtSignal(int, int)  # (当前处理的文件夹序号, 文件夹总数)
    progress_current = pyqtSignal(int, int)  # (当前文件序号, 当前文件夹文件总数)
    status_msg = pyqtSignal(str)  # 状态栏文字
    task_finished = pyqtSignal(object)  # TaskResult:单个任务完成(成功或失败)
    finished_all = pyqtSignal()  # 全部完成(含取消)

    # 同步 RPC 信号(BlockingQueuedConnection,由 controller 连到 gateway)
    request_create_mod = pyqtSignal(object)  # ModCreationContext
    request_save_settings = pyqtSignal(str, object)  # (mod_name, MoModInfo)
    request_update_metadata = pyqtSignal(str, object)  # (mod_name, ModXmlData)

    def __init__(self, tasks: list[ModSyncInfo2]):
        super().__init__()
        self.tasks = tasks
        self._is_cancelled = False

    def run(self):
        total_folders = len(self.tasks)

        with LogTimer("总同步过程", logger_obj=logger_worker):
            for i, task in enumerate(self.tasks):
                if self._check_cancel():
                    break

                self.progress_total.emit(i, total_folders)

                # 使用统一的异常处理包装单个任务
                try:
                    with LogTimer(
                        f"处理同步任务: {task.mo_info.name}", logger_obj=logger_worker
                    ):
                        result = self._process_single_task(task)
                except Exception as e:
                    task_name = task.mo_info.name
                    cancelled = self._check_cancel()
                    if cancelled:
                        logger_worker.info(f"同步任务 {task_name} 已被用户取消")
                        result = TaskResult(key=task_name, ok=False, cancelled=True)
                    else:
                        logger_worker.error(f"处理同步任务 {task_name} 时发生错误: {e}")
                        result = TaskResult(key=task_name, ok=False, error=f"{e}")

                # worker 不修改任务对象,统一交给主线程落账
                self.task_finished.emit(result)

        self.progress_total.emit(total_folders, total_folders)
        self.status_msg.emit("同步已取消" if self._check_cancel() else "同步完成")
        self.finished_all.emit()

    def cancel(self):
        self._is_cancelled = True

    def _check_cancel(self) -> bool:
        """检查是否被取消"""
        return self.isInterruptionRequested() or self._is_cancelled

    # ------------------------------------------------------------------
    # 单任务流程
    # ------------------------------------------------------------------

    def _process_single_task(self, task: ModSyncInfo2) -> TaskResult:
        """处理单个同步任务的核心流程(只读 task,变更打包进 TaskResult)"""
        source_status = task.mo_info.sync_status

        # 1. 处理旧版升级 (OUTDATED)
        if source_status == SyncStatus.OUTDATED:
            with LogTimer(
                f"升级旧版 Mod: {task.mo_info.name}", logger_obj=logger_worker
            ):
                return self._process_outdated_task(task)

        if not task.source_info:
            raise ValueError(f"任务信息不完整 ID: {task.id}")

        # 2. 其他状态 (SYNCABLE/UPDATEABLE/SYNCED/SYNCFAILED) 走全量同步流程
        #   验证路径
        src = task.source_info.path
        if not src or not src.exists():
            raise FileNotFoundError(f"源路径不存在: {src}")

        #   这一步会处理 UPDATEABLE/SYNCED/SYNCFAILED 的清理工作或 SYNCABLE 的创建工作
        with LogTimer(
            f"准备 Mod: {task.mo_info.name} (状态: {source_status.name})",
            logger_obj=logger_worker,
        ):
            mod_name, dst = self._prepare_mod_interface(task)

        #   先持久化标记为同步失败,防止中途崩溃导致状态不一致
        #   (用副本发送,不动共享对象)
        pre_mark = replace(task.mo_info, sync_status=SyncStatus.SYNCFAILED)
        self.request_save_settings.emit(mod_name, pre_mark)

        #   应用元数据 (Project XML)
        #   注意顺序:apply_metadata 里的 setVersion 只标脏,靠随后的
        #   write_state → saveMeta 落盘,顺序不能反(见 gateway 注释)
        with LogTimer(f"应用元数据: {task.mo_info.name}", logger_obj=logger_worker):
            self._apply_xml_metadata(mod_name, src)

        #   执行文件复制
        with LogTimer(f"复制文件: {task.mo_info.name}", logger_obj=logger_worker):
            if not self._perform_file_copy(src, dst):
                # 复制失败或取消
                if self._check_cancel():
                    raise RuntimeError("同步已取消")
                raise RuntimeError("文件复制失败")

        #   更新状态并保存设置(最终落盘)
        final_mo = replace(
            task.mo_info,
            name=mod_name,
            path=dst,
            sync_status=SyncStatus.SYNCED,
            timeupdated=task.source_info.timeupdated or 0,
            local_id=self._local_id_for(task),
        )
        self.status_msg.emit(f"保存设置: {mod_name}")
        self.request_save_settings.emit(mod_name, final_mo)

        return TaskResult(key=task.mo_info.name, ok=True, mo_info=final_mo)

    def _local_id_for(self, task: ModSyncInfo2) -> str | None:
        """本地 mod 的持久化数字 ID:复用已有 local_id,否则用扫描期分配的行 ID"""
        if task.mo_info.id is not None:
            return None  # 工坊 mod 不用 local_id
        return task.mo_info.local_id or task.id

    def _process_outdated_task(self, task: ModSyncInfo2) -> TaskResult:
        """处理 OUTDATED 状态的同步逻辑。

        不进行全量文件同步,只迁移关键元数据文件和配置。
        """
        dst = task.mo_info.path
        mod_name = task.mo_info.name

        self.status_msg.emit(f"正在升级结构: {mod_name}")
        # 1. 获取现有 Mod 接口 (不需要创建新 Mod)
        if not dst.exists():
            raise RuntimeError(f"无法找到 Mod: {mod_name}")

        # 2. 复制关键文件 (xml, icon) 并重命名
        # 只有源文件存在时才复制
        copy_configs = [
            ("project.xml", LEGACY_XML_PATTERN),
            ("preview_icon.png", LEGACY_ICON_PATTERN),
            ("modfiles.txt", "modfiles.txt"),
        ]

        for src_key, pattern in copy_configs:
            target_path = dst / (src_key + ".mohidden")
            source_to_copy = None

            # 查找优先级: 1. 本地旧文件/现有文件 -> 2. 源文件
            if task.source_info and (src_path := task.source_info.path).exists():
                p = src_path / src_key
                if p.exists():
                    source_to_copy = p

            matches = sorted(dst.glob(pattern))
            if matches:
                source_to_copy = matches[0]

            if source_to_copy:
                shutil.copy2(source_to_copy, target_path)

        shutil.rmtree(dst / "project_file", ignore_errors=True)
        shutil.rmtree(dst / "preview_file", ignore_errors=True)

        # 3. 迁移持久化字段(工坊 Legacy 保留工坊 ID;本地 Legacy 走 local_id)
        isworkshop = task.mo_info.legacy_isworkshop
        if isworkshop is None:
            raise ValueError(f"旧版 Mod 缺少 workshop 标记: {mod_name}")
        id_val = task.mo_info.legacy_id if isworkshop else None
        timeupdated = task.mo_info.timeupdated or 0
        source_path = task.source_info.path if task.source_info else None

        # 4. 确定最终状态
        if (
            task.source_info
            and task.source_info.timeupdated
            and task.source_info.timeupdated > timeupdated
        ):
            final_status = SyncStatus.UPDATEABLE
        else:
            final_status = SyncStatus.SYNCED

        new_mo = replace(
            task.mo_info,
            id=id_val,
            local_id=None if isworkshop else (task.mo_info.local_id or task.id),
            isworkshop=isworkshop,
            timeupdated=timeupdated,
            source_path=source_path,
            icon=dst / "preview_icon.png.mohidden",
            sync_status=final_status,
        )

        # [关键] 发送信号给主线程保存,而不是在这里直接调用 mobase
        self.request_save_settings.emit(mod_name, new_mo)

        self.status_msg.emit(f"升级完成: {mod_name}")
        return TaskResult(key=mod_name, ok=True, mo_info=new_mo)

    def _prepare_mod_interface(self, task: ModSyncInfo2) -> tuple[str, Path]:
        """根据状态决定是更新现有 Mod 还是创建新 Mod"""
        status = task.mo_info.sync_status
        mod_name = task.mo_info.name

        if status in [SyncStatus.UPDATEABLE, SyncStatus.SYNCED, SyncStatus.SYNCFAILED]:
            # === 更新模式 ===
            logger_worker.debug(f"准备更新 Mod: {mod_name} (状态: {status.name})")

            mod_path = task.mo_info.path
            if not mod_path or not mod_path.exists():
                raise FileNotFoundError(f"目标 Mod 路径不存在: {mod_path}")

            self.status_msg.emit(f"正在准备更新: {mod_name}")
            return mod_name, mod_path

        else:
            # === 创建模式 (SYNCABLE) ===
            logger_worker.debug(f"准备创建 Mod: {mod_name} (状态: {status.name})")
            # 请求主线程创建 Mod,阻塞等待结果
            self.status_msg.emit(f"请求创建 Mod: {mod_name}")
            ctx = ModCreationContext(mod_name)

            # 阻塞调用主线程创建 Mod(emit 期间 GIL 已释放,主线程可执行)
            logger_worker.debug(f"发送创建Mod请求到主线程: {mod_name}")
            self.request_create_mod.emit(ctx)
            logger_worker.debug(f"主线程创建Mod完成: {mod_name}")

            if ctx.success and ctx.created_name:
                # 预先保存一次设置,防止中间崩溃丢失关联
                logger_worker.debug(
                    f"主线程创建Mod完成: {ctx.created_name}, 开始请求主线程保存Mod设置"
                )
                self._initial_save_new_mod(ctx, task)
                return ctx.created_name, ctx.created_path
            else:
                raise RuntimeError(f"Mod 创建失败: {ctx.error_msg}")

    def _initial_save_new_mod(self, ctx: ModCreationContext, task: ModSyncInfo2):
        """新 Mod 创建后的初始保存"""
        id_val = task.mo_info.id
        isworkshop = id_val is not None
        source_path = task.source_info.path if task.source_info else None

        # 安全:直接使用主线程回填的字符串/路径,不触碰 C++ 对象
        temp_info = MoModInfo(
            path=ctx.created_path,
            sync_status=SyncStatus.SYNCED,
            id=id_val,
            local_id=self._local_id_for(task),
            name=ctx.created_name,
            source_path=source_path,
            timeupdated=0,
            isworkshop=isworkshop,
        )

        self.request_save_settings.emit(ctx.created_name, temp_info)

    def _perform_file_copy(self, src: Path, dst: Path) -> bool:
        """执行从源路径到目标路径的文件复制操作。

        Returns:
            复制成功返回 True,失败或被取消返回 False
        """
        try:
            # 1. 统计文件总数(用于下方进度条)。
            #    大 mod(数万文件)的枚举本身就很耗时,期间也要响应取消,
            #    否则点击取消后会长时间"没反应"。
            self.status_msg.emit(f"正在分析: {src.name} ...")
            all_files: list[Path] = []
            for i, entry in enumerate(src.rglob("*")):
                if i % 1024 == 0 and self._check_cancel():
                    return False
                if entry.is_file():
                    all_files.append(entry)
            total_files = len(all_files)
            self.progress_current.emit(0, total_files)

            # 2. 创建目标根目录和临时目录。先完整复制到临时目录,避免目标目录半同步。
            if not dst.exists():
                dst.mkdir(parents=True, exist_ok=True)
            staging_dir = dst.parent / f".{dst.name}.sync_tmp"
            if staging_dir.exists():
                shutil.rmtree(staging_dir)
            staging_dir.mkdir(parents=True, exist_ok=True)

            # 3. 开始复制
            last_emit_time = 0
            for file_idx, file_path in enumerate(all_files):
                if self._check_cancel():
                    shutil.rmtree(staging_dir, ignore_errors=True)
                    return False

                # 计算相对路径,以便在目标处保持结构
                rel_path = file_path.relative_to(src)
                if (
                    rel_path == Path("modfiles.txt")
                    or rel_path == Path("preview_icon.png")
                    or rel_path == Path("project.xml")
                ):
                    target_file = staging_dir / f"{rel_path.name}.mohidden"
                else:
                    target_file = staging_dir / rel_path

                self.status_msg.emit(f"正在复制: {rel_path.name}")

                # 确保目标子文件夹存在
                if not target_file.parent.exists():
                    target_file.parent.mkdir(parents=True, exist_ok=True)

                # 复制文件 (copy2 保留元数据)
                shutil.copy2(file_path, target_file)

                # 更新文件进度条
                current_time = time()
                if current_time - last_emit_time > 0.1:  # Limit to 10fps updates
                    self.progress_current.emit(file_idx + 1, total_files)
                    last_emit_time = current_time

            logger_worker.debug(f"文件复制完成: {src.name} -> {dst.name}")
            self.status_msg.emit(f"正在替换目标文件: {dst.name}")
            self._replace_destination_contents(dst, staging_dir)
            return True

        except Exception as e:
            raise RuntimeError(f"复制文件时出错: {e}")

    def _replace_destination_contents(self, dst: Path, staging_dir: Path) -> None:
        """用已经复制完成的临时目录替换目标内容,保留 meta.ini 并尽量失败回滚。"""
        backup_dir = dst.parent / f".{dst.name}.sync_backup"
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)

        moved_to_backup: list[Path] = []
        try:
            for item in list(dst.iterdir()):
                if item.name.lower() == "meta.ini":
                    continue
                target = backup_dir / item.name
                shutil.move(str(item), str(target))
                moved_to_backup.append(target)

            for item in list(staging_dir.iterdir()):
                shutil.move(str(item), str(dst / item.name))

        except Exception:
            for item in list(dst.iterdir()):
                if item.name.lower() == "meta.ini":
                    continue
                try:
                    if item.is_dir():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
                except OSError as cleanup_error:
                    logger_worker.warning(f"回滚前清理失败 {item}: {cleanup_error}")

            for item in moved_to_backup:
                if item.exists():
                    shutil.move(str(item), str(dst / item.name))
            raise
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
            shutil.rmtree(backup_dir, ignore_errors=True)

    def _apply_xml_metadata(self, mod_name: str, src_path: Path):
        """解析 XML 并请求主线程应用"""
        project_xml = src_path / "project.xml"
        if not project_xml.exists():
            return

        try:
            # 1. 在 Worker 线程做繁重的 IO/解析工作 (这是安全的)
            mod_xml_data = parse_project_xml(project_xml)

            # 2. 将解析好的数据发送给主线程去应用
            # 绝对不要在这里调用 mod_interface.setVersion()
            self.request_update_metadata.emit(mod_name, mod_xml_data)

        except Exception as e:
            logger_worker.warning(f"元数据解析失败: {e}")


class DataLoader(QThread):
    """后台扫描线程:消费 ScanContext(纯数据),产出扫描结果。"""

    # 定义信号:任务完成时发送数据列表
    data_loaded = pyqtSignal(int, list)  # (generation, list[ModSyncInfo2])
    data_failed = pyqtSignal(int, str)  # (generation, 错误信息)

    def __init__(self, generation: int, scan_context: ScanContext):
        super().__init__()
        self.generation = generation
        self.scan_context = scan_context

    def run(self):
        # 在后台线程中调用"纯逻辑"的数据获取方法
        # 注意：这里千万不要操作任何 UI 控件（如 QLabel, QTable 等），否则会崩
        try:
            data = scan(self.scan_context)
            if self.isInterruptionRequested():
                return
            data = sorted(
                data, key=lambda x: x.mo_info.sync_status.value
            )  # 按状态排序,SYNCABLE 最前面
            self.data_loaded.emit(self.generation, data)
        except Exception as e:
            logger_worker.error(f"数据加载出错: {e}")
            self.data_failed.emit(self.generation, str(e))


class IconLoaderSignals(QObject):
    """图标加载完成信号

    由于 QRunnable 不继承 QObject,无法直接发送信号,
    因此使用此辅助类来发送信号。
    """

    # (row, is_target_side, QImage)
    finished = pyqtSignal(int, bool, QImage)


class IconLoaderRunnable(QRunnable):
    """异步图标加载任务

    在线程池中执行图标加载,加载完成后通过信号通知UI线程。
    """

    def __init__(
        self,
        row: int,
        icon_path: Path | str | None,
        is_target_side: bool,
        signals: IconLoaderSignals,
        size: tuple[int, int] = (128, 128),
    ):
        super().__init__()
        self.row = row
        self.icon_path = icon_path
        self.is_target_side = is_target_side
        self.signals = signals
        self.size = size

    def run(self):
        """在后台线程中加载图标"""
        image = QImage()

        if self.icon_path:
            path_obj = Path(self.icon_path)
            if path_obj.exists():
                image = QImage(str(path_obj))
                if not image.isNull():
                    from PyQt6.QtCore import Qt

                    image = image.scaled(
                        self.size[0],
                        self.size[1],
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )

        # 发送完成信号
        self.signals.finished.emit(self.row, self.is_target_side, image)
