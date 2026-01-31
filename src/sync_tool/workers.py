import shutil
from pathlib import Path

from PyQt6.QtCore import (
    QThread,
    pyqtSignal,
)

from ..utils.logger import logger
from .logic import SyncManager


class SyncWorker(QThread):
    # 信号定义
    progress_total = pyqtSignal(int, int)  # (当前处理的文件夹序号, 文件夹总数)
    progress_current = pyqtSignal(int, int)  # (当前文件序号, 当前文件夹文件总数)
    status_msg = pyqtSignal(str)  # 状态栏文字
    finished_all = pyqtSignal()  # 全部完成
    error_occurred = pyqtSignal(str)  # 错误信息

    def __init__(self, tasks: list[tuple[Path, Path]]):
        """
        tasks: list of tuple (source_path: Path, dest_path: Path)
        """
        super().__init__()
        self.tasks = tasks
        self._is_cancelled = False

    def run(self):
        total_folders = len(self.tasks)

        for i, (src, dst) in enumerate(self.tasks):
            if self._is_cancelled:
                break

            self.progress_total.emit(i, total_folders)

            # 1. 检查源路径
            if not src.exists():
                self.error_occurred.emit(f"源路径不存在: {src}")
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
                    if self._is_cancelled:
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

        self.progress_total.emit(total_folders, total_folders)
        self.status_msg.emit("同步完成")
        self.finished_all.emit()

    def cancel(self):
        self._is_cancelled = True


class DataLoader(QThread):
    # 定义信号：任务完成时发送数据列表
    data_loaded = pyqtSignal(list)

    def __init__(self, manager_instance: SyncManager):
        super().__init__()
        self.tool = manager_instance

    def run(self):
        # 在后台线程中调用“纯逻辑”的数据获取方法
        # 注意：这里千万不要操作任何 UI 控件（如 QLabel, QTable 等），否则会崩
        try:
            # 调用 tool 实例的方法获取数据
            data = self.tool.scan_all_mods()
            self.data_loaded.emit(data)
        except Exception as e:
            logger.error(f"数据加载出错: {e}")
            self.data_loaded.emit([])  # 出错发个空列表防止死等
