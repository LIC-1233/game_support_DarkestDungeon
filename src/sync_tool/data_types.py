from typing import Any
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path

from PyQt6.QtGui import QPixmap


class PostLoadAction(Enum):
    NONE = auto()  # 仅刷新显示
    SYNC_ALL = auto()  # 刷新后执行全部同步
    UPDATE_ALL = auto()  # 刷新后执行全部更新
    UPGRADE_ALL = auto()  # 刷新后执行全部升级


class SyncStatus(Enum):
    SYNCABLE = auto()  # 没有对应mod，需要同步
    UPDATEABLE = auto()  # 有对应mod，需要更新
    OUTDATED = auto()  # 有对应mod，但是是v1版本
    SYNCED = auto()  # 有对应mod，已同步，无更新
    SYNCFAILED = auto()  # 同步失败


@dataclass
class ModXmlData:
    title: str = "无名称"
    description: str = "无描述"
    versions: tuple[int, int, int] = (0, 0, 0)
    tags: list[str] = field(default_factory=list[str])
    published_file_id: str = "0"


@dataclass
class MoModInfo:
    path: Path
    id: str | None = None
    name: str | None = None
    icon: Path | None = None
    describe: str | None = None
    source_path: Path | None = None
    timeupdated: int | None = None
    isworkshop: bool | None = None
    legacy_id: str | None = None
    legacy_icon: Path | None = None
    legacy_manifest: str | None = None
    legacy_isworkshop: bool | None = None


@dataclass
class SourceModInfo:
    path: Path
    id: str | None = None
    name: str | None = None
    icon: Path | None = None
    description: str | None = None
    timeupdated: int | None = None
    legacy_id: str | None = None
    manifest: str | None = None


@dataclass
class ModSyncInfo2:
    id: str
    mo_info: MoModInfo
    status: SyncStatus
    source_info: SourceModInfo | None = None
    cached_pixmap1: QPixmap | None = None  # 缓存源图标
    cached_pixmap2: QPixmap | None = None  # 缓存目标图标

    def update(self, **kwargs: Any):
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
                # 如果路径改变了，清空缓存以便重新加载
                if key in ["source_info", "mo_info", "status"]:
                    if key == "source_info":
                        self.cached_pixmap1 = None
                    if key == "mo_info":
                        self.cached_pixmap2 = None
                    if key == "status":
                        self._cached_pixmap2_gray = None
            else:
                raise AttributeError(f"ModSyncInfo2 没有属性: {key}")
