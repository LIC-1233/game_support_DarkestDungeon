import ctypes
import os
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from watchdog.observers import Observer

from ..config import VALID_DIR_NAMES
from ..utils.logger import LogTimer, logger

try:
    import pytsk3

    HAS_PYTSK3 = True
except ImportError:
    HAS_PYTSK3 = False


def get_drive_path(path: Path) -> str | None:
    """获取路径所在的驱动器物理路径 (Windows)"""
    drive = path.drive
    if not drive:
        return None
    return f"\\\\.\\{drive}"


class ModFileScanner:
    def __init__(self, mod_path: Path, overwrite_path: Path):
        self.mod_path = mod_path
        self.overwrite_path = overwrite_path
        # manifest_cache 键/值统一为字符串类型路径
        self.manifest_cache: dict[str, dict[str, int]] = defaultdict(dict)
        self.manifest_lock = threading.Lock()
        self.excluded_manifest_files: set[str] = set()
        self._scan_complete_event = threading.Event()

    def _start_watchdog(self):

        from .watchdog import ModFileEventHandler

        # 2. 启动 Watchdog
        self.observer = Observer()
        # 监听 mods 目录
        mod_handler = ModFileEventHandler(self, self.mod_path)
        self.observer.schedule(mod_handler, str(self.mod_path), recursive=True)

        self.observer.start()
        logger.info("Watchdog observer started.")

    @LogTimer("file scan (TSK)")
    def scan_tsk(self) -> bool:
        """
        尝试使用 pytsk3 直接读取 MFT 进行快速扫描
        """
        if not HAS_PYTSK3:
            return False

        # 检查管理员权限
        try:
            is_admin = ctypes.windll.shell32.IsUserAnAdmin()
        except Exception:
            is_admin = False

        if not is_admin:
            logger.info("Skipping TSK scan: Administrator privileges required.")
            return False

        # 准备扫描目标
        targets: list[tuple[Path, bool]] = []
        if self.overwrite_path.exists():
            targets.append((self.overwrite_path, True))
        if self.mod_path.exists():
            targets.append((self.mod_path, False))

        if not targets:
            return False

        local_cache: dict[str, dict[str, int]] = defaultdict(dict)

        # 按驱动器分组
        by_drive: dict[str, list[tuple[Path, bool]]] = defaultdict(list)
        for p, is_ov in targets:
            drive_path = get_drive_path(p)
            if drive_path:
                by_drive[drive_path].append((p, is_ov))

        if not by_drive:
            return False

        try:
            for drive_path, items in by_drive.items():
                logger.info(f"Initializing TSK scanner for drive: {drive_path}")
                scanner = TSKScanner(drive_path)

                for path, is_overwrite in items:
                    logger.info(f"TSK Scanning: {path} (Overwrite={is_overwrite})")

                    if is_overwrite:
                        # Overwrite: 过滤深度为 0
                        data = scanner.scan_folder(path, filter_depth=0)
                        local_cache["_overwrite"] = data
                    else:
                        # Mods folder: 过滤深度为 1
                        full_data = scanner.scan_folder(path, filter_depth=1)

                        for rel_path, size in full_data.items():
                            parts = rel_path.split(os.sep)
                            if len(parts) < 2:
                                continue
                            mod_name = parts[0]
                            file_rel = os.path.join(*parts[1:])
                            local_cache[mod_name][file_rel] = size

        except Exception as e:
            logger.warning(
                f"TSK Scan failed, falling back to standard scan. Error: {e}"
            )
            return False

        # 更新全局缓存
        with self.manifest_lock:
            self.manifest_cache.update(local_cache)

        self._scan_complete_event.set()
        total_files = sum(len(v) for v in self.manifest_cache.values())
        logger.info(f"TSK Background scan completed. Total files: {total_files}")

        return True

    @LogTimer("mod file scan (OS)")
    def scan_mod_os(self):
        # 临时缓存，避免频繁锁竞争，最后一次性 update
        local_cache = defaultdict(dict[str, int])

        # 2. 扫描 Mods 文件夹
        # 为了效率，先列出所有 MOD 文件夹，再单独扫描每个文件夹
        # 这样避免了对每个文件做 relative_to(mods_path) 的昂贵操作
        if self.mod_path.exists():
            with os.scandir(self.mod_path) as it:
                mod_entries = [entry for entry in it if entry.is_dir()]

            def scan_single_mod(entry):
                mod_name = entry.name
                mod_root = Path(entry.path)
                mod_files: dict[str, int] = self._scan_folder(mod_root, mod_root)
                return mod_name, mod_files

            # 并发扫描每个 MOD
            with ThreadPoolExecutor() as executor:
                futures = [
                    executor.submit(scan_single_mod, entry) for entry in mod_entries
                ]
                for future in futures:
                    m_name, m_data = future.result()
                    if m_data:
                        local_cache[m_name] = m_data

        # 更新全局缓存
        with self.manifest_lock:
            self.manifest_cache.update(local_cache)

        self._scan_complete_event.set()
        total_files = sum(len(v) for v in self.manifest_cache.values())
        logger.info(f"Background scan completed. Total files: {total_files}")

    @LogTimer("overwrite file scan (OS)")
    def scan_overwrite_os(self):
        # 临时缓存，避免频繁锁竞争，最后一次性 update
        local_cache = defaultdict(dict[str, int])

        # 扫描 Overwrite (视为一个名为 "_overwrite" 的特殊 MOD)
        if self.overwrite_path.exists():
            local_cache["_overwrite"] = self._scan_folder(
                self.overwrite_path, self.overwrite_path
            )

        # 更新全局缓存
        with self.manifest_lock:
            self.manifest_cache.update(local_cache)

        self._scan_complete_event.set()
        total_files = sum(len(v) for v in local_cache.values())
        logger.info(f"Background scan completed. Total files: {total_files}")

    def _scan_folder(self, folder_path, base_path) -> dict[str, int]:
        """
        :param folder_path: 当前扫描的根目录
        :param base_path: 用于计算相对路径的基准
        """
        valid_first_level_dirs = VALID_DIR_NAMES
        local_data: dict[str, int] = {}
        base_p_str = str(base_path)
        if not base_p_str.endswith(os.sep):
            base_p_str += os.sep
        base_len = len(base_p_str)

        # stack 存储元组: (当前路径字符串, 当前深度)
        # 初始深度为 0 (代表 folder_path 本身)
        stack = [(str(folder_path), 0)]

        while stack:
            current_path, depth = stack.pop()
            try:
                with os.scandir(current_path) as it:
                    for entry in it:
                        # --- 核心过滤逻辑开始 ---
                        if depth == 0:
                            # 当前在根目录下，处理一级内容
                            if (
                                entry.is_dir(follow_symlinks=False)
                                and entry.name in valid_first_level_dirs
                            ):
                                # 只有在有效集合内的一级子文件夹才加入 stack，深度设为 1
                                stack.append((entry.path, 1))

                            # 如果是 entry.is_file()，根据需求直接不记录，不做处理
                            continue
                        # --- 核心过滤逻辑结束 ---

                        # 深度 > 0 的处理逻辑（已进入有效的一级子文件夹内部）
                        if entry.is_file():
                            rel_path = entry.path[base_len:]
                            local_data[rel_path] = entry.stat().st_size
                        elif entry.is_dir(follow_symlinks=False):
                            # 继续向下层扫描，深度不再需要精确计算，维持 > 0 即可
                            stack.append((entry.path, depth + 1))

            except PermissionError:
                continue

        return local_data


class TSKScanner:
    """使用 pytsk3 (The Sleuth Kit) 直接读取文件系统元数据"""

    def __init__(self, drive_path: str):
        if not HAS_PYTSK3:
            raise ImportError(
                "pytsk3 library is not installed. Please install it using 'pip install pytsk3'."
            )
        self.img = pytsk3.Img_Info(drive_path)  # type: ignore
        self.fs = pytsk3.FS_Info(self.img)  # type: ignore

    def scan_folder(self, folder_path: Path, filter_depth: int = -1) -> dict[str, int]:
        """
        扫描指定文件夹
        :param folder_path: 绝对路径
        :param filter_depth: 在相对路径的哪一层应用 VALID_DIR_NAMES 过滤 (-1 表示不过滤)
        """
        # 转换为 TSK 路径格式 (从驱动器根目录开始，使用正斜杠)
        # 例如 E:\Games\Mods -> /Games/Mods
        if not folder_path.drive:
            return {}

        rel_parts = folder_path.parts[1:]
        tsk_path = "/" + "/".join(rel_parts).replace("\\", "/")

        results: dict[str, int] = {}
        try:
            directory = self.fs.open_dir(path=tsk_path)
            self._recursive_scan(
                directory, "", results, depth=0, filter_depth=filter_depth
            )
        except Exception as e:
            logger.warning(f"TSK Error opening {tsk_path}: {e}")
            raise e
        return results

    def _recursive_scan(
        self, directory, current_rel_path, results, depth, filter_depth
    ):
        for entry in directory:
            # 跳过无效条目
            if not hasattr(entry, "info") or not hasattr(entry.info, "name"):
                continue

            try:
                name = entry.info.name.name.decode("utf-8")
            except Exception:
                continue

            if name in [".", ".."]:
                continue

            # 过滤逻辑
            if filter_depth != -1 and depth == filter_depth:
                if name not in VALID_DIR_NAMES:
                    continue

            new_rel_path = (
                os.path.join(current_rel_path, name) if current_rel_path else name
            )

            if entry.info.meta:
                # 检查是否为目录
                if entry.info.meta.type == pytsk3.TSK_FS_META_TYPE_DIR:  # type: ignore
                    try:
                        sub_dir = entry.as_directory()
                        self._recursive_scan(
                            sub_dir,
                            new_rel_path,
                            results,
                            depth + 1,
                            filter_depth,
                        )
                    except OSError:
                        pass
                # 检查是否为普通文件
                elif entry.info.meta.type == pytsk3.TSK_FS_META_TYPE_REG:  # type: ignore
                    results[new_rel_path] = entry.info.meta.size
