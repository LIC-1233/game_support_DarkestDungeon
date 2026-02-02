import shutil
from pathlib import Path

import mobase
from PyQt6.QtCore import QMutex, QMutexLocker, QThread, QWaitCondition, pyqtSignal

from ..utils.logger import logger
from .data_types import ModSyncInfo2, SyncStatus
from .logic import SyncManager


class SyncWorker(QThread):
    # 信号定义
    progress_total: pyqtSignal = pyqtSignal(
        int, int
    )  # (当前处理的文件夹序号, 文件夹总数)
    progress_current: pyqtSignal = pyqtSignal(
        int, int
    )  # (当前文件序号, 当前文件夹文件总数)
    status_msg: pyqtSignal = pyqtSignal(str)  # 状态栏文字
    finished_all: pyqtSignal = pyqtSignal()  # 全部完成
    error_occurred: pyqtSignal = pyqtSignal(str)  # 错误信息
    request_create_mod: pyqtSignal = pyqtSignal(str)  # 请求主线程创建mod，参数为mod名称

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

        # 同步控制
        self.mutex = QMutex()
        self.condition = QWaitCondition()
        self._last_created_mod: mobase.IModInterface | None = None

    def receive_mod_path(self, mod: mobase.IModInterface):
        """主线程调用此方法传递结果并唤醒子线程"""
        with QMutexLocker(self.mutex):
            self._last_created_mod = mod
            self.condition.wakeOne()

    def _handle_outdated_sync(self, task: ModSyncInfo2) -> SyncStatus | None:
        """
        处理 OUTDATED 状态的同步逻辑。
        不进行全量文件同步，只迁移关键元数据文件和配置。

        Args:
            task: 包含同步信息的任务对象

        Returns:
            成功时返回新状态 (SYNCED/UPDATEABLE)，失败时返回 None
        """
        if task.mo_info is None:
            self.error_occurred.emit(f"任务信息不完整，跳过 ID: {task.id}")
            return None

        # 获取源路径和目标路径
        dst = task.mo_info.path
        mod_name = task.mo_info.name
        assert mod_name is not None

        if dst is None:
            self.error_occurred.emit("源路径或目标路径为None")
            return None

        self.status_msg.emit(f"正在升级结构: {mod_name}")
        try:
            # 1. 获取现有 Mod 接口 (不需要创建新 Mod)
            mod_interface = self._organizer.modList().getMod(mod_name)
            if not mod_interface:
                self.error_occurred.emit(f"无法找到 Mod: {mod_name}")
                return None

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

            legacy_xml_files = list(mod_path.glob("project_file/*.xml"))
            legacy_manifest_files = list(
                mod_path.glob("project_file/*.manifest")
            )
            legacy_icon_files = list(mod_path.glob("preview_file/*.png"))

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
                    logger.warning(f"无法删除文件 {file}: {e}")

            for folder in [dst / "project_file", dst / "preview_file"]:
                try:
                    if folder and folder.exists():
                        folder.rmdir()
                except OSError as e:
                    logger.warning(f"无法删除文件夹 {folder}: {e}")

            # 4. 写入新的 Plugin Settings (记录 ID 等)
            isworkshop = task.mo_info.legacy_isworkshop
            assert isworkshop is not None
            id_val = task.mo_info.legacy_id
            timeupdated = task.mo_info.timeupdated or 0
            source_path_prefix = "%WORKSHOP%/" if isworkshop else "%LOCAL%/"
            if task.source_info:
                source_path_str = source_path_prefix + task.source_info.path.name
                task.mo_info.source_path = task.source_info.path
            else:
                source_path_str = None

            if isworkshop and id_val is not None:
                mod_interface.setPluginSetting(self._plugin_name, "id", id_val)
            mod_interface.setPluginSetting(
                self._plugin_name, "isworkshop", isworkshop
            )
            mod_interface.setPluginSetting(
                self._plugin_name, "timeupdated", timeupdated
            )
            if source_path_str:
                mod_interface.setPluginSetting(
                    self._plugin_name, "source_path", source_path_str
                )

            # 5. 更新 task 的 mo_info 信息
            task.mo_info.icon = dst / "preview_icon.png.mohidden"
            task.mo_info.timeupdated = timeupdated
            task.mo_info.isworkshop = isworkshop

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

        except Exception as e:
            self.error_occurred.emit(f"升级出错: {str(e)}")
            return None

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
                self.progress_current.emit(file_idx + 1, total_files)

                # 稍微sleep一下让UI刷新更丝滑（可选，文件极小时防止太快看不到）
                # time.sleep(0.001)

            return True

        except Exception as e:
            self.error_occurred.emit(f"复制出错: {str(e)}")
            return False

    def run(self):
        total_folders = len(self.tasks)

        for i, task in enumerate(self.tasks):
            if self.isInterruptionRequested() or self._is_cancelled:
                break
            source_status = task.status
            task.status = SyncStatus.SYNCFAILED  # 默认失败，成功后改为SUCCESS
            if self._is_cancelled:
                break

            self.progress_total.emit(i, total_folders)

            # ========================================================
            # 处理 "升级" (OUTDATED) 逻辑
            # ========================================================
            if source_status == SyncStatus.OUTDATED:
                result_status = self._handle_outdated_sync(task)
                if result_status is not None:
                    task.status = result_status
                continue

            # ========================================================
            # 使用organizer创建mod (针对 SYNCABLE 情况或需要新建的情况)
            # ========================================================

            if task.source_info is None or task.mo_info is None:
                self.error_occurred.emit(f"任务信息不完整，跳过 ID: {task.id}")
                continue

            # 获取源路径和目标路径
            src = task.source_info.path
            dst = task.mo_info.path
            mod_name = task.mo_info.name

            if src is None or dst is None:
                self.error_occurred.emit("源路径或目标路径为None")
                continue

            # 1. 检查源路径
            if not src or not src.exists():
                self.error_occurred.emit(f"源路径不存在: {src}")
                continue

            if mod_name:
                try:
                    # 主线程创建新的mod
                    with QMutexLocker(self.mutex):
                        self._last_created_mod = None
                        self.request_create_mod.emit(mod_name)
                        if not self.condition.wait(self.mutex, 3000000):
                            self.error_occurred.emit("创建 Mod 超时，主线程未响应")
                            continue
                        if self._last_created_mod:
                            # 更新dst为目标路径
                            id = task.mo_info.id
                            isworkshop = id is not None
                            timeupdated = task.mo_info.timeupdated or 0
                            source_path_prefix = (
                                "%WORKSHOP%/" if isworkshop else "%LOCAL%/"
                            )
                            source_path = (
                                source_path_prefix + task.source_info.path.name
                            )

                            if id:
                                self._last_created_mod.setPluginSetting(
                                    self._plugin_name, "id", id
                                )
                            self._last_created_mod.setPluginSetting(
                                self._plugin_name, "isworkshop", isworkshop
                            )
                            self._last_created_mod.setPluginSetting(
                                self._plugin_name, "timeupdated", timeupdated
                            )
                            self._last_created_mod.setPluginSetting(
                                self._plugin_name, "source_path", source_path
                            )

                            dst = Path(self._last_created_mod.absolutePath())
                            mod_name = self._last_created_mod.name()

                            # 应用元数据
                            project_xml = src / "project.xml"
                            if project_xml.exists():
                                mod_xml_data = self._manager.parse_project_xml(
                                    project_xml
                                )

                                # set version
                                if not self._last_created_mod.version().isValid():
                                    self._last_created_mod.setVersion(
                                        mobase.VersionInfo(*mod_xml_data.versions)
                                    )

                                # add categories
                                if not self._last_created_mod.categories():
                                    for tag in mod_xml_data.tags:
                                        if (
                                            tag
                                            not in self._last_created_mod.categories()
                                        ):
                                            self._last_created_mod.addCategory(str(tag))

                                # set url
                                if not self._last_created_mod.url() and isworkshop:
                                    self._last_created_mod.setUrl(
                                        f"https://steamcommunity.com/sharedfiles/filedetails/?id={mod_xml_data.published_file_id}"
                                    )

                            # 更新task的path2
                            task.mo_info.path = dst
                            task.mo_info.name = mod_name
                            logger.info(f"创建新mod: {mod_name}, 路径: {dst}")
                        else:
                            logger.info(
                                f"用户取消或无法创建 Mod: {mod_name}，跳过该任务"
                            )
                            task.status = source_status  # 恢复原状态
                            continue
                except Exception as e:
                    self.error_occurred.emit(f"创建mod出错: {str(e)}")
                    continue

            # 执行文件复制
            if self._perform_file_copy(src, dst):
                task.status = SyncStatus.SYNCED
            else:
                # 复制失败或被取消，保持 SYNCFAILED 状态
                if not (self.isInterruptionRequested() or self._is_cancelled):
                    # 只有在非取消情况下才算真正失败，取消时直接退出循环
                    pass
                else:
                    break

        self.progress_total.emit(total_folders, total_folders)
        self.status_msg.emit("同步完成")
        self.finished_all.emit()

    def cancel(self):
        self._is_cancelled = True


class DataLoader(QThread):
    # 定义信号：任务完成时发送数据列表
    data_loaded: pyqtSignal = pyqtSignal(list)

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
