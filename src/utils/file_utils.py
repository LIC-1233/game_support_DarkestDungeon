import os
from pathlib import Path

from .logger import logger


def get_local_mod_last_mtime(path: Path) -> int:
    """高效获取文件夹内最后修改时间 (Unix时间戳)"""
    max_mtime = 0
    try:
        for entry in os.scandir(path):
            if entry.is_file() and not entry.name.endswith(".manifest"):
                # 仅对比秒级即可，ns 可能会因文件系统差异导致误判更新
                max_mtime = max(max_mtime, int(entry.stat().st_mtime))
            elif (
                entry.is_dir()
                and entry.name != "preview_file"
                and entry.name != "project_file"
            ):
                max_mtime = max(max_mtime, get_local_mod_last_mtime(Path(entry.path)))
    except PermissionError:
        logger.warning(f"无权访问路径: {path}")
    return max_mtime
