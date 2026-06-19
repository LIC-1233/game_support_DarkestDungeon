import shutil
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
from .data_types import ModSyncInfo2, MoModInfo, SyncStatus
from .logic import ScanContext, SyncManager


class ModCreationContext:
    """
    用于在 Worker 和 Main 线程之间传递数据的简单容器。
    Worker 创建它并发送给 Main，Main 填充结果，Worker 读取结果。
    """

    def __init__(self, name: str):
        self.name = name
        self.created_path: Path
        self.created_name: str
        self.success = False
        self.error_msg: str | None = None


class SyncWorker(QThread):
    # 信号定义
    progress_total = pyqtSignal(int, int)  # (当前处理的文件夹序号, 文件夹总数)
    progress_current = pyqtSignal(int, int)  # (当前文件序号, 当前文件夹文件总数)
    status_msg = pyqtSignal(str)  # 状态栏文字
    finished_all = pyqtSignal()  # 全部完成
    error_occurred = pyqtSignal(str)  # 错误信息
    request_info_msg = pyqtSignal(str)
    request_create_mod = pyqtSignal(object)  # 请求主线程创建mod，参数为mod名称
    request_save_settings = pyqtSignal(object, object)
    request_update_metadata = pyqtSignal(str, object)

    def __init__(
        self,
        tasks: list[ModSyncInfo2],
    ):
        """
        tasks: list of ModSyncInfo objects containing source and destination paths
        organizer: IOrganizer instance to create mods
        manager: SyncManager instance for logic operations
        """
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
                        self._process_single_task(task)
                except Exception as e:
                    task.mo_info.sync_status = SyncStatus.SYNCFAILED
                    logger_worker.error(
                        f"处理同步任务 {task.mo_info.name} 时发生错误: {e}"
                    )
                    self.request_info_msg.emit(
                        f"任务 [{task.mo_info.name}] 同步失败:\n{str(e)}\n\n点击确定继续下一个任务。"
                    )

        if not self._check_cancel():
            self.progress_total.emit(total_folders, total_folders)
            self.status_msg.emit("同步完成")
            self.finished_all.emit()
        else:
            self.status_msg.emit("同步已取消")
            self.finished_all.emit()

    def cancel(self):
        self._is_cancelled = True

    def _check_cancel(self) -> bool:
        """检查是否被取消"""
        return self.isInterruptionRequested() or self._is_cancelled

    def _process_single_task(self, task: ModSyncInfo2):
        """处理单个同步任务的核心流程"""
        source_status = task.mo_info.sync_status

        # 1. 处理旧版升级 (OUTDATED)
        if source_status == SyncStatus.OUTDATED:
            with LogTimer(
                f"升级旧版 Mod: {task.mo_info.name}", logger_obj=logger_worker
            ):
                self._process_outdated_task(task)
            return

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
        if not mod_name:
            raise RuntimeError(f"无法获取或创建 Mod 名称: {task.mo_info.name}")

        task.mo_info.name = mod_name

        #   先持久化标记为同步失败，防止中途崩溃导致状态不一致
        task.mo_info.sync_status = SyncStatus.SYNCFAILED
        self.request_save_settings.emit(mod_name, task.mo_info)
        task.mo_info.sync_status = source_status

        #   应用元数据 (Project XML)
        with LogTimer(f"应用元数据: {task.mo_info.name}", logger_obj=logger_worker):
            self._apply_xml_metadata(mod_name, src, task)

        #   执行文件复制
        with LogTimer(f"复制文件: {task.mo_info.name}", logger_obj=logger_worker):
            if not self._perform_file_copy(src, dst):
                # 如果复制失败或取消，抛出异常或直接返回
                if self._check_cancel():
                    return
                raise RuntimeError("文件复制失败")

        #   更新状态并保存设置
        task.mo_info.sync_status = SyncStatus.SYNCED
        task.mo_info.timeupdated = task.source_info.timeupdated or 0

        self.status_msg.emit(f"保存设置: {task.mo_info.name}")
        self.request_save_settings.emit(mod_name, task.mo_info)

    def _process_outdated_task(self, task: ModSyncInfo2) -> None:
        """
        处理 OUTDATED 状态的同步逻辑。
        不进行全量文件同步，只迁移关键元数据文件和配置。

        Args:
            task: 包含同步信息的任务对象

        Returns:
            成功时返回新状态 (SYNCED/UPDATEABLE)，失败时返回 None
        """

        # 获取源路径和目标路径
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

        # 4. 写入新的 Plugin Settings (记录 ID 等)
        isworkshop = task.mo_info.legacy_isworkshop
        assert isworkshop is not None
        if isworkshop:
            id_val = task.mo_info.legacy_id
        else:
            id_val = None
        timeupdated = task.mo_info.timeupdated or 0
        if task.source_info:
            source_path = task.source_info.path
        else:
            source_path = None

        # 5. 更新 task 的 mo_info 信息并自动保存
        task.mo_info.id = id_val
        task.mo_info.isworkshop = isworkshop
        task.mo_info.timeupdated = timeupdated
        task.mo_info.source_path = source_path
        task.mo_info.icon = dst / "preview_icon.png.mohidden"

        # 6. 确定最终状态
        if (
            task.source_info
            and task.source_info.timeupdated
            and task.source_info.timeupdated > timeupdated
        ):
            result_status = SyncStatus.UPDATEABLE
        else:
            result_status = SyncStatus.SYNCED

        task.mo_info.sync_status = result_status

        # [关键] 发送信号给主线程保存，而不是在这里直接调用 save_to_plugin_settings
        # 注意：mod_name 必须传过去，因为 mo_info.name 可能在某些极端情况下未更新
        self.request_save_settings.emit(mod_name, task.mo_info)

        self.status_msg.emit(f"升级完成: {mod_name}")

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
            # 请求主线程创建 Mod，等待结果
            self.status_msg.emit(f"请求创建 Mod: {mod_name}")
            ctx = ModCreationContext(mod_name)

            # 阻塞调用主线程创建 Mod
            logger_worker.debug(f"发送创建Mod请求到主线程: {mod_name}")
            self.request_create_mod.emit(ctx)
            logger_worker.debug(f"主线程创建Mod完成: {mod_name}")

            if ctx.success and ctx.created_name:
                # 预先保存一次设置，防止中间崩溃丢失关联
                logger_worker.debug(
                    f"主线程创建Mod完成: {ctx.created_name}, 开始请求主线程保存Mod设置"
                )
                self._initial_save_new_mod(ctx, task)  # 传 ctx 而不是 interface
                logger_worker.debug(f"保存Mod设置完成: {ctx.created_name}")
                return ctx.created_name, ctx.created_path
            else:
                raise RuntimeError(f"Mod 创建失败: {ctx.error_msg}")

    def _initial_save_new_mod(self, ctx: ModCreationContext, task: ModSyncInfo2):
        """新 Mod 创建后的初始保存"""
        id_val = task.mo_info.id
        isworkshop = id_val is not None
        source_path = task.source_info.path  # type: ignore

        # 安全：直接使用主线程回填的字符串/路径，不触碰 C++ 对象
        safe_path = ctx.created_path
        safe_name = ctx.created_name

        temp_info = MoModInfo(
            path=safe_path,
            sync_status=SyncStatus.SYNCED,
            id=id_val,
            name=safe_name,
            source_path=source_path,
            timeupdated=0,
            isworkshop=isworkshop,
        )

        # 发送给主线程保存，ctx.mod_interface 仅作为一个“指针”传回去，Worker 不碰它
        self.request_save_settings.emit(ctx.created_name, temp_info)

    def _perform_file_copy(self, src: Path, dst: Path) -> bool:
        """
        执行从源路径到目标路径的文件复制操作。

        Args:
            src: 源文件夹路径
            dst: 目标文件夹路径

        Returns:
            复制成功返回 True，失败或被取消返回 False
        """
        try:
            # 1. 统计文件总数（用于下方进度条）
            self.status_msg.emit(f"正在分析: {src.name} ...")
            all_files = [f for f in src.rglob("*") if f.is_file()]
            total_files = len(all_files)
            self.progress_current.emit(0, total_files)

            # 2. 创建目标根目录和临时目录。先完整复制到临时目录，避免目标目录半同步。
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

                # 计算相对路径，以便在目标处保持结构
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

                # 稍微sleep一下让UI刷新更丝滑（可选，文件极小时防止太快看不到）
                # time.sleep(0.001)

            logger_worker.debug(f"文件复制完成: {src.name} -> {dst.name}")
            self.status_msg.emit(f"正在替换目标文件: {dst.name}")
            self._replace_destination_contents(dst, staging_dir)
            return True

        except Exception as e:
            raise RuntimeError(f"复制文件时出错: {e}")

    def _replace_destination_contents(self, dst: Path, staging_dir: Path) -> None:
        """用已经复制完成的临时目录替换目标内容，保留 meta.ini 并尽量失败回滚。"""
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

    def _apply_xml_metadata(self, mod_name: str, src_path: Path, task: ModSyncInfo2):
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
    # 定义信号：任务完成时发送数据列表
    data_loaded = pyqtSignal(int, list)

    def __init__(self, generation: int, scan_context: ScanContext):
        super().__init__()
        self.generation = generation
        self.scan_context = scan_context

    def run(self):
        # 在后台线程中调用"纯逻辑"的数据获取方法
        # 注意：这里千万不要操作任何 UI 控件（如 QLabel, QTable 等），否则会崩
        try:
            data = SyncManager.scan_from_context(self.scan_context)
            if self.isInterruptionRequested():
                return
            data = sorted(
                data, key=lambda x: x.mo_info.sync_status.value
            )  # 按状态排序，SYNCABLE 最前面
            self.data_loaded.emit(self.generation, data)
        except Exception as e:
            logger_worker.error(f"数据加载出错: {e}")
            self.data_loaded.emit(self.generation, [])  # 出错发个空列表防止死等


class IconLoaderSignals(QObject):
    """图标加载完成信号

    由于 QRunnable 不继承 QObject，无法直接发送信号，
    因此使用此辅助类来发送信号。
    """

    # (row, is_target_side, QImage)
    finished = pyqtSignal(int, bool, QImage)


class IconLoaderRunnable(QRunnable):
    """异步图标加载任务

    在线程池中执行图标加载，加载完成后通过信号通知UI线程。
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
