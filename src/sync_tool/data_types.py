from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path

from PyQt6.QtGui import QPixmap


class PostLoadAction(Enum):
    NONE = auto()  # 仅刷新显示
    SYNC_ALL = auto()  # 刷新后执行全部同步
    UPDATE_ALL = auto()  # 刷新后执行全部更新


class SyncStatus(Enum):
    SYNCABLE = auto()  # 没有对应mod，需要同步
    UPDATEABLE = auto()  # 有对应mod，需要更新
    SYNCED = auto()  # 有对应mod，已同步，无更新
    SYNCFAILED = auto()  # 同步失败


@dataclass
class ModXmlData:
    title: str = "无名称"
    description: str = "无描述"
    versions: tuple[int, int, int] = (0, 0, 0)
    tags: list[str] = field(default_factory=list)
    published_file_id: str = "0"


@dataclass
class ModSyncInfo:
    id: str
    icon1: Path | None = None
    name1: str | None = ""
    describe1: str | None = ""
    path1: Path | None = None
    timeupdated1: int | None = None
    icon2: Path | None = None
    name2: str | None = ""
    describe2: str | None = ""
    path2: Path | None = None
    timeupdated2: int | None = None
    isworkshop: bool = False
    status: SyncStatus = SyncStatus.SYNCED
    _cached_pixmap1: QPixmap | None = None  # 缓存源图标
    _cached_pixmap2: QPixmap | None = None  # 缓存目标图标
    _cached_pixmap2_gray: QPixmap | None = None  # 缓存目标图标（置灰状态）

    def update(self, **kwargs):
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
                # 如果路径改变了，清空缓存以便重新加载
                if key in ["icon1", "icon2", "status"]:
                    if key == "icon1":
                        self._cached_pixmap1 = None
                    if key == "icon2":
                        self._cached_pixmap2 = None
                    if key == "status":
                        self._cached_pixmap2_gray = None
            else:
                raise AttributeError(f"ModSyncInfo 没有属性: {key}")
