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
        self.mutex.lock()
        self._last_created_mod = mod
        self.condition.wakeOne()  # 唤醒正在等待的一个线程
        self.mutex.unlock()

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

            # 使用organizer创建mod
            if mod_name:
                try:
                    # 主线程创建新的mod
                    locker = QMutexLocker(self.mutex)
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
                        source_path_prefix = "%WORKSHOP%/" if isworkshop else "%LOCAL%/"
                        source_path = source_path_prefix + task.source_info.path.name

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
                            mod_xml_data = self._manager.parse_project_xml(project_xml)

                            # set version
                            if not self._last_created_mod.version().isValid():
                                self._last_created_mod.setVersion(
                                    mobase.VersionInfo(*mod_xml_data.versions)
                                )

                            # add categories
                            if not self._last_created_mod.categories():
                                for tag in mod_xml_data.tags:
                                    if tag not in self._last_created_mod.categories():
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
                        self.error_occurred.emit(f"无法创建mod: {mod_name}")
                        task.status = source_status  # 恢复原状态
                        continue

                    del locker
                except Exception as e:
                    self.error_occurred.emit(f"创建mod出错: {str(e)}")
                    continue

            try:
                # 2. 统计文件总数（用于下方进度条）
                self.status_msg.emit(f"正在分析: {src.name} ...")
                all_files = [f for f in src.rglob("*") if f.is_file()]
                total_files = len(all_files)
                self.progress_current.emit(0, total_files)

                # 3. 创建目标根目录
                if not dst.exists():
                    dst.mkdir(parents=True, exist_ok=True)

                # 4. 开始复制
                for file_idx, file_path in enumerate(all_files):
                    if self.isInterruptionRequested() or self._is_cancelled:
                        break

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

            except Exception as e:
                self.error_occurred.emit(f"复制出错: {str(e)}")
                return
            task.status = SyncStatus.SYNCED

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
