import shutil
from pathlib import Path
from time import time

import mobase
from PyQt6.QtCore import QObject, QRunnable, QThread, pyqtSignal
from PyQt6.QtGui import QImage

from ..utils.logger import logger
from .constants import (
    LEGACY_ICON_PATTERN,
    LEGACY_MANIFEST_PATTERN,
    LEGACY_XML_PATTERN,
)
from .data_types import ModSyncInfo2, MoModInfo, SyncStatus
from .logic import SyncManager


class ModCreationContext:
    """
    用于在 Worker 和 Main 线程之间传递数据的简单容器。
    Worker 创建它并发送给 Main，Main 填充结果，Worker 读取结果。
    """

    def __init__(self, name: str):
        self.name = name
        self.mod_interface: mobase.IModInterface | None = None
        self.success = False
        self.error_msg: str | None = None


class SyncWorker(QThread):
    # 信号定义
    progress_total = pyqtSignal(int, int)  # (当前处理的文件夹序号, 文件夹总数)
    progress_current = pyqtSignal(int, int)  # (当前文件序号, 当前文件夹文件总数)
    status_msg = pyqtSignal(str)  # 状态栏文字
    finished_all = pyqtSignal()  # 全部完成
    error_occurred = pyqtSignal(str)  # 错误信息
    request_create_mod = pyqtSignal(object)  # 请求主线程创建mod，参数为mod名称
    request_save_settings = pyqtSignal(object, object)

    def __init__(
        self,
        tasks: list[ModSyncInfo2],
        organizer: mobase.IOrganizer,
        plugin_name: str,
        manager: SyncManager,
    ):
        """
        tasks: list of ModSyncInfo objects containing source and destination paths
        organizer: IOrganizer instance to create mods
        manager: SyncManager instance for logic operations
        """
        super().__init__()
        self.tasks = tasks
        self._organizer = organizer
        self._plugin_name = plugin_name
        self._manager = manager
        self._is_cancelled = False
        self._current_mod_interface: mobase.IModInterface | None = None

    def _handle_outdated_sync(self, task: ModSyncInfo2) -> SyncStatus | None:
        """
        处理 OUTDATED 状态的同步逻辑。
        不进行全量文件同步，只迁移关键元数据文件和配置。

        Args:
            task: 包含同步信息的任务对象

        Returns:
            成功时返回新状态 (SYNCED/UPDATEABLE)，失败时返回 None
        """
        if task.mo_info is None or not task.mo_info.path:
            raise ValueError("任务信息不完整")

        # 获取源路径和目标路径
        dst = task.mo_info.path
        mod_name = task.mo_info.name

        self.status_msg.emit(f"正在升级结构: {mod_name}")
        # 1. 获取现有 Mod 接口 (不需要创建新 Mod)
        mod_interface = self._organizer.modList().getMod(mod_name)
        if not mod_interface:
            raise RuntimeError(f"无法找到 Mod: {mod_name}")

        # 2. 复制关键文件 (xml, icon) 并重命名
        # 只有源文件存在时才复制
        source_xml = source_icon = source_modfiles = None
        if task.source_info and task.source_info.path.exists():
            source_path = task.source_info.path
            source_files = {
                name: (source_path / name)
                for name in [
                    "project.xml",
                    "preview_icon.png",
                    "modfiles.txt",
                ]
                if (source_path / name).exists()
            }

            source_xml = source_files.get("project.xml")
            source_icon = source_files.get("preview_icon.png")
            source_modfiles = source_files.get("modfiles.txt")

        mod_path = Path(mod_interface.absolutePath())

        legacy_xml_files = list(mod_path.glob(LEGACY_XML_PATTERN))
        legacy_manifest_files = list(mod_path.glob(LEGACY_MANIFEST_PATTERN))
        legacy_icon_files = list(mod_path.glob(LEGACY_ICON_PATTERN))

        legacy_xml = None
        legacy_manifest = None
        legacy_icon = None
        modfiles_txt = mod_path / "modfiles.txt"

        if legacy_xml_files:
            # 选择最新的 xml 文件
            legacy_xml = legacy_xml_files[0]
        if legacy_manifest_files:
            legacy_manifest = legacy_manifest_files[0]
        if legacy_icon_files:
            legacy_icon = legacy_icon_files[0]

        if legacy_xml:
            shutil.copy2(legacy_xml, dst / "project.xml.mohidden")
        elif source_xml:
            shutil.copy2(source_xml, dst / "project.xml.mohidden")
        if legacy_icon:
            shutil.copy2(legacy_icon, dst / "preview_icon.png.mohidden")
        elif source_icon:
            shutil.copy2(source_icon, dst / "preview_icon.png.mohidden")
        if modfiles_txt.exists():
            shutil.copy2(modfiles_txt, dst / "modfiles.txt.mohidden")
        elif source_modfiles:
            shutil.copy2(source_modfiles, dst / "modfiles.txt.mohidden")

        # 3. 删除旧的文件
        for file in [legacy_xml, legacy_manifest, legacy_icon]:
            try:
                if file and file.exists():
                    file.unlink()
            except OSError as e:
                raise RuntimeError(f"无法删除文件 {file}: {e}")

        for folder in [dst / "project_file", dst / "preview_file"]:
            if folder and folder.exists():
                try:
                    folder.rmdir()
                except OSError as e:
                    raise RuntimeError(f"无法删除文件夹 {folder}: {e}")

        # 4. 写入新的 Plugin Settings (记录 ID 等)
        isworkshop = task.mo_info.legacy_isworkshop
        assert isworkshop is not None
        id_val = task.mo_info.legacy_id
        timeupdated = task.mo_info.timeupdated or 0
        source_path_prefix = "%WORKSHOP%/" if isworkshop else "%LOCAL%/"
        if task.source_info:
            source_path_str = source_path_prefix + task.source_info.path.name
        else:
            source_path_str = None

        # 5. 更新 task 的 mo_info 信息并自动保存
        task.mo_info.id = id_val
        task.mo_info.isworkshop = isworkshop
        task.mo_info.timeupdated = timeupdated
        task.mo_info.source_path = Path(source_path_str) if source_path_str else None
        task.mo_info.icon = dst / "preview_icon.png.mohidden"

        # [关键] 发送信号给主线程保存，而不是在这里直接调用 save_to_plugin_settings
        # 注意：mod_name 必须传过去，因为 mo_info.name 可能在某些极端情况下未更新
        self.request_save_settings.emit(mod_interface, task.mo_info)

        # 6. 确定最终状态
        if (
            task.source_info
            and task.source_info.timeupdated
            and task.source_info.timeupdated > timeupdated
        ):
            result_status = SyncStatus.UPDATEABLE
        else:
            result_status = SyncStatus.SYNCED

        self.status_msg.emit(f"升级完成: {mod_name}")
        return result_status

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

            # 2. 创建目标根目录
            if not dst.exists():
                dst.mkdir(parents=True, exist_ok=True)

            # 3. 开始复制
            last_emit_time = 0
            for file_idx, file_path in enumerate(all_files):
                if self.isInterruptionRequested() or self._is_cancelled:
                    return False

                # 计算相对路径，以便在目标处保持结构
                rel_path = file_path.relative_to(src)
                if (
                    rel_path == Path("modfiles.txt")
                    or rel_path == Path("preview_icon.png")
                    or rel_path == Path("project.xml")
                ):
                    target_file = dst / f"{rel_path.name}.mohidden"
                else:
                    target_file = dst / rel_path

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

            return True

        except Exception as e:
            raise RuntimeError(f"复制文件时出错: {e}")

    def run(self):
        total_folders = len(self.tasks)

        for i, task in enumerate(self.tasks):
            if self._check_cancel():
                break

            self.progress_total.emit(i, total_folders)

            # 使用统一的异常处理包装单个任务
            try:
                self._process_single_task(task)
            except Exception as e:
                task.mo_info.sync_status = SyncStatus.SYNCFAILED
                logger.error(f"处理任务 {task.mo_info.name} 时发生错误: {e}")
                self.error_occurred.emit(f"任务出错 [{task.mo_info.name}]: {str(e)}")

        if not self._is_cancelled:
            self.progress_total.emit(total_folders, total_folders)
            self.status_msg.emit("同步完成")
            self.finished_all.emit()

    def cancel(self):
        self._is_cancelled = True

    def _check_cancel(self) -> bool:
        """检查是否被取消"""
        return self.isInterruptionRequested() or self._is_cancelled

    def _process_single_task(self, task: ModSyncInfo2):
        """处理单个同步任务的核心流程"""
        if not task.mo_info or not task.source_info:
            raise ValueError(f"任务信息不完整 ID: {task.id}")

        source_status = task.mo_info.sync_status

        # 1. 处理旧版升级 (OUTDATED)
        if source_status == SyncStatus.OUTDATED:
            self._process_outdated_task(task)
            return

        # 2. 验证路径
        src = task.source_info.path
        if not src or not src.exists():
            raise FileNotFoundError(f"源路径不存在: {src}")

        # 3. 准备 Mod 接口 (获取现有 或 创建新)
        #    这一步会处理 UPDATEABLE 的清理工作或 SYNCABLE 的创建工作
        mod_interface = self._prepare_mod_interface(task)
        if not mod_interface:
            raise RuntimeError(f"无法获取或创建 Mod 接口: {task.mo_info.name}")

        self._current_mod_interface = mod_interface

        # 更新任务的目标路径 (因为创建新Mod或重命名可能改变路径)
        dst = Path(mod_interface.absolutePath())
        task.mo_info.path = dst
        task.mo_info.name = mod_interface.name()

        # 4. 执行文件复制
        if not self._perform_file_copy(src, dst):
            # 如果复制失败或取消，抛出异常或直接返回
            if self._check_cancel():
                return
            raise RuntimeError("文件复制失败")

        # 5. 应用元数据 (Project XML)
        self._apply_xml_metadata(mod_interface, src, task)

        # 6. 更新状态并保存设置
        task.mo_info.sync_status = SyncStatus.SYNCED
        task.mo_info.timeupdated = task.source_info.timeupdated or 0

        self.status_msg.emit(f"保存设置: {task.mo_info.name}")
        self.request_save_settings.emit(mod_interface, task.mo_info)

        logger.info(f"任务完成: {task.mo_info.name}")

    def _process_outdated_task(self, task: ModSyncInfo2):
        """专门处理 OUTDATED 状态的任务"""
        result_status = self._handle_outdated_sync(task)
        if result_status is not None:
            task.mo_info.sync_status = result_status
            # 获取接口用于保存
            mod_interface = self._organizer.modList().getMod(task.mo_info.name)
            if mod_interface:
                self.request_save_settings.emit(mod_interface, task.mo_info)
        else:
            raise RuntimeError("升级旧版 Mod 结构失败")

    def _prepare_mod_interface(self, task: ModSyncInfo2) -> mobase.IModInterface | None:
        """根据状态决定是更新现有 Mod 还是创建新 Mod"""
        status = task.mo_info.sync_status
        mod_name = task.mo_info.name

        if status == SyncStatus.UPDATEABLE:
            # === 更新模式 ===
            mod_interface = self._organizer.modList().getMod(mod_name)
            if not mod_interface:
                return None

            self.status_msg.emit(f"正在清理旧文件: {mod_name}")
            self._clean_destination_folder(Path(mod_interface.absolutePath()))
            return mod_interface

        else:
            # === 创建模式 (SYNCABLE) ===
            self.status_msg.emit(f"请求创建 Mod: {mod_name}")
            ctx = ModCreationContext(mod_name)

            # 阻塞调用主线程创建 Mod
            self.request_create_mod.emit(ctx)

            # 检查结果
            if self._check_cancel():
                return None

            if ctx.success and ctx.mod_interface:
                # 预先保存一次设置，防止中间崩溃丢失关联
                self._initial_save_new_mod(ctx.mod_interface, task)
                return ctx.mod_interface
            else:
                raise RuntimeError(f"Mod 创建失败: {ctx.error_msg}")

    def _initial_save_new_mod(
        self, mod_interface: mobase.IModInterface, task: ModSyncInfo2
    ):
        """新 Mod 创建后的初始保存"""
        id_val = task.mo_info.id
        isworkshop = id_val is not None
        source_path_prefix = "%WORKSHOP%/" if isworkshop else "%LOCAL%/"
        source_path = source_path_prefix + task.source_info.path.name  # type: ignore

        # 创建临时 info 用于保存
        temp_info = MoModInfo(
            path=Path(mod_interface.absolutePath()),
            sync_status=SyncStatus.SYNCED,
            id=id_val,
            name=mod_interface.name(),
            source_path=Path(source_path),
            timeupdated=0,  # 尚未完成复制
            isworkshop=isworkshop,
        )
        self.request_save_settings.emit(mod_interface, temp_info)

    def _clean_destination_folder(self, dst: Path):
        """清理目标文件夹，保留 meta.ini"""
        if not dst.exists():
            return

        for item in dst.iterdir():
            if item.name.lower() == "meta.ini":
                continue
            try:
                if item.is_file():
                    item.unlink()
                elif item.is_dir():
                    shutil.rmtree(item)
            except OSError as e:
                logger.warning(f"无法删除 {item}: {e}")

    def _apply_xml_metadata(
        self, mod_interface: mobase.IModInterface, src_path: Path, task: ModSyncInfo2
    ):
        """解析 project.xml 并应用到 Mod 属性（版本、分类、URL）"""
        project_xml = src_path / "project.xml"
        if not project_xml.exists():
            return

        try:
            mod_xml_data = self._manager.parse_project_xml(project_xml)
            isworkshop = task.mo_info.isworkshop

            # 1. 设置版本
            if not mod_interface.version().isValid() and mod_xml_data.versions:
                # 假设 versions 是一个可以解包为 version 构造函数的列表/元组
                mod_interface.setVersion(mobase.VersionInfo(*mod_xml_data.versions))

            # 2. 添加分类
            current_categories = mod_interface.categories()
            for tag in mod_xml_data.tags:
                if tag not in current_categories:
                    mod_interface.addCategory(str(tag))

            # 3. 设置 URL (仅 Workshop)
            if (
                not mod_interface.url()
                and isworkshop
                and mod_xml_data.published_file_id
            ):
                mod_interface.setUrl(
                    f"https://steamcommunity.com/sharedfiles/filedetails/?id={mod_xml_data.published_file_id}"
                )
        except Exception as e:
            logger.warning(f"应用元数据失败，但不影响文件同步: {e}")


class DataLoader(QThread):
    # 定义信号：任务完成时发送数据列表
    data_loaded = pyqtSignal(list)

    def __init__(self, manager_instance: SyncManager):
        super().__init__()
        self.tool = manager_instance

    def run(self):
        # 在后台线程中调用"纯逻辑"的数据获取方法
        # 注意：这里千万不要操作任何 UI 控件（如 QLabel, QTable 等），否则会崩
        try:
            # 调用 tool 实例的方法获取数据
            data = self.tool.scan_all_mods()
            self.data_loaded.emit(data)
        except Exception as e:
            logger.error(f"数据加载出错: {e}")
            self.data_loaded.emit([])  # 出错发个空列表防止死等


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
