import os
from pathlib import Path
from typing import Literal

from watchdog.events import FileSystemEventHandler

from ..config import VALID_DIR_NAMES
from ..utils.logger import logger_watchdog
from .scanner import ModFileScanner


class ModFileEventHandler(FileSystemEventHandler):
    """
    监听文件变化并更新缓存
    """

    def __init__(
        self, scanner_instance: ModFileScanner, base_path: Path, is_overwrite=False
    ) -> None:
        self.scanner: ModFileScanner = scanner_instance
        self.base_path: Path = base_path
        self.base_path_str = str(base_path)  # 预存字符串用于加速处理
        self.is_overwrite: bool = is_overwrite

    def _get_mod_and_relpath(
        self, file_path_str: str
    ) -> tuple[None, None] | tuple[Literal["_overwrite"], str] | tuple[str, str]:
        """
        辅助函数：解析绝对路径字符串，返回 (mod_name, relative_path_str)
        """
        # 快速检查路径前缀
        if not file_path_str.startswith(self.base_path_str):
            return None, None

        # 获取相对于 base_path 的路径字符串
        # +1 是为了去掉路径分隔符 (例如 / 或 \)
        rel_str: str = file_path_str[len(self.base_path_str) :].lstrip(os.sep)
        rel_str = rel_str.replace(os.sep, "/")  # 统一路径分隔符

        if self.is_overwrite:
            return "_overwrite", rel_str
        else:
            # 拆分第一级目录作为 mod_name
            parts: list[str] = rel_str.split("/", 1)
            if len(parts) < 2:
                return None, None  # 只是 Mod 根目录下的文件或目录，忽略

            mod_name: str = parts[0]
            rel_path = parts[1]

            return mod_name, rel_path

    def _process_event(self, event_type, src_path, dest_path=None) -> None:
        if os.path.isdir(src_path):
            return

        with self.scanner.manifest_lock:
            # 1. 处理删除 (Deleted 或 Moved_from)
            if event_type in ["deleted", "moved"]:
                mod_name, rel_path = self._get_mod_and_relpath(src_path)
                if (
                    mod_name
                    and mod_name in self.scanner.manifest_cache
                    and rel_path in self.scanner.manifest_cache[mod_name]
                ):
                    # 使用 pop 安全删除，防止并发导致的 key error
                    self.scanner.manifest_cache[mod_name].pop(rel_path)
                    logger_watchdog.debug(
                        f"[Watchdog] Removed: {mod_name} -> {rel_path}"
                    )

            # 2. 处理新增 (Created, Modified 或 Moved_to)
            target_path_str = dest_path if dest_path else src_path

            # 如果是 moved，且目标是目录，也不处理（通常 watchdog 的 is_directory 属性在 moved 事件中指的是 src，需再次判断 dest）
            if event_type == "moved" and os.path.isdir(target_path_str):
                return

            if event_type in ["created", "modified", "moved"]:
                # 必须确认文件存在（防止瞬间删除导致的竞争）
                if os.path.exists(target_path_str):
                    mod_name, rel_path = self._get_mod_and_relpath(target_path_str)
                    if (
                        mod_name
                        and rel_path
                        and rel_path.split("/")[0] in VALID_DIR_NAMES
                    ):
                        if mod_name not in self.scanner.manifest_cache:
                            self.scanner.manifest_cache[mod_name] = {}

                        try:
                            # 获取大小
                            size: int = os.stat(target_path_str).st_size
                            self.scanner.manifest_cache[mod_name][rel_path] = size
                            logger_watchdog.debug(
                                f"[Watchdog] Added/Updated: {mod_name} -> {rel_path}"
                            )
                        except OSError:
                            pass

    def on_created(self, event) -> None:
        if not event.is_directory:
            self._process_event("created", event.src_path)

    def on_deleted(self, event) -> None:
        if not event.is_directory:
            self._process_event("deleted", event.src_path)

    def on_modified(self, event) -> None:
        if not event.is_directory:
            self._process_event("modified", event.src_path)

    def on_moved(self, event) -> None:
        # moved 事件包含 src_path 和 dest_path
        if not event.is_directory:
            self._process_event("moved", event.src_path, event.dest_path)
