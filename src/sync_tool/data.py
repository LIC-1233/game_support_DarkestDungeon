"""纯数据层:跨线程边界的数据契约与状态机。

本模块不得 import mobase —— 所有 MO2 交互都收敛在 gateway.py(主线程)。
后台线程(scanner/workers)与 UI 之间只传递这里定义的纯数据。
"""

import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path

from PyQt6.QtGui import QPixmap

from .constants import DEFAULT_MOD_NAME


class PostLoadAction(Enum):
    """扫描完成后要自动执行的批量动作(由 UI 持有,一次性消费)。"""

    NONE = auto()  # 仅刷新显示
    SYNC_ALL = auto()  # 刷新后执行全部同步
    UPDATE_ALL = auto()  # 刷新后执行全部更新
    UPGRADE_ALL = auto()  # 刷新后执行全部升级


class SyncStatus(Enum):
    SYNCFAILED = auto()  # 同步失败
    OUTDATED = auto()  # 有对应mod,但是是v1版本
    UPDATEABLE = auto()  # 有对应mod,需要更新
    SYNCABLE = auto()  # 没有对应mod,需要同步
    SYNCED = auto()  # 有对应mod,已同步,无更新


class SyncEvent(Enum):
    """运行期状态迁移事件。

    重扫描时的状态推导(基于源时间戳/legacy 结构)在 scanner 中完成,
    不走这里;这里只处理同步执行与手动操作产生的事件。
    """

    SYNC_DONE = auto()  # 全量同步/更新/重同步成功
    SYNC_FAILED = auto()  # 同步失败
    UPGRADE_DONE = auto()  # 旧版结构升级完成(终态由调用方给出)
    MARK_SYNCED = auto()  # 手动"设为已就绪"


class TransitionError(Exception):
    """非法状态迁移,消息面向用户。"""


def apply_event(
    task: "ModSyncInfo2",
    event: SyncEvent,
    final_status: SyncStatus | None = None,
) -> None:
    """对任务应用一次状态迁移。非法迁移抛 TransitionError。

    这是运行期修改 SyncStatus 的唯一入口(主线程调用)。
    """
    if event == SyncEvent.SYNC_DONE:
        task.mo_info.sync_status = SyncStatus.SYNCED
        if task.source_info and task.source_info.timeupdated is not None:
            task.mo_info.timeupdated = task.source_info.timeupdated
        return

    if event == SyncEvent.SYNC_FAILED:
        task.mo_info.sync_status = SyncStatus.SYNCFAILED
        return

    if event == SyncEvent.UPGRADE_DONE:
        if final_status not in (SyncStatus.SYNCED, SyncStatus.UPDATEABLE):
            raise TransitionError("旧版升级的终态只能是 SYNCED 或 UPDATEABLE")
        task.mo_info.sync_status = final_status
        return

    if event == SyncEvent.MARK_SYNCED:
        if not task.source_info:
            raise TransitionError("该 Mod 没有对应的源模组,无法标记为已就绪")
        task.mo_info.sync_status = SyncStatus.SYNCED
        task.mo_info.timeupdated = task.source_info.timeupdated or 0
        return

    raise TransitionError(f"未知事件: {event}")


@dataclass
class ModXmlData:
    title: str = "无名称"
    description: str = "无描述"
    versions: tuple[int, int, int] = (0, 0, 0)
    tags: list[str] = field(default_factory=list[str])
    published_file_id: str = "0"


@dataclass
class MoModInfo:
    """MO2 侧 mod 的纯数据快照。

    持久化字段(id/local_id/source_path/timeupdated/isworkshop/sync_status)
    由 gateway 读写 MO2 plugin settings;legacy_* 与 icon/description 是
    每次扫描的派生值,不持久化。
    """

    path: Path
    sync_status: SyncStatus
    name: str
    id: str | None = None  # 工坊 ID(仅工坊 mod)
    local_id: str | None = None  # 本地 mod 的稳定数字 ID(持久化)
    icon: Path | None = None
    description: str | None = None
    source_path: Path | None = None
    timeupdated: int | None = None
    isworkshop: bool | None = None
    legacy_id: str | None = None
    legacy_icon: Path | None = None
    legacy_manifest: str | None = None
    legacy_isworkshop: bool | None = None


@dataclass
class SourceModInfo:
    """源侧 mod(Steam 创意工坊或游戏本地 mods/ 目录)的纯数据快照。"""

    path: Path
    id: str | None = None  # 工坊 ID,本地 mod 为 None
    name: str | None = None
    icon: Path | None = None
    description: str | None = None
    timeupdated: int | None = None
    legacy_id: str | None = None
    manifest: str | None = None  # 工坊 acf 里的 manifest 值


@dataclass
class ModSyncInfo2:
    """表格中的一行:MO2 侧与源侧的配对视图。"""

    id: str
    mo_info: MoModInfo
    source_info: SourceModInfo | None = None
    cached_pixmap1: QPixmap | None = None  # 缓存源图标
    cached_pixmap2: QPixmap | None = None  # 缓存目标图标


@dataclass
class ScanContext:
    """扫描输入:主线程快照的全部 MO2/Steam 状态(见手册铁律二)。

    由 gateway.snapshot() 在主线程构建,交给后台 scanner 消费。字段:
    workshop_items 为 appworkshop acf 的 WorkshopItemsInstalled 原始数据。
    """

    mods_root: Path
    workshop_path: Path | None
    local_mods_path: Path | None
    workshop_items: dict[str, dict[str, str]]
    mo_mods: list[tuple[MoModInfo, Path]]


@dataclass
class TaskResult:
    """同步任务的执行结果:worker → controller 的纯数据回传。

    worker 绝不修改任务对象本身;所有变更打包在这里,
    由 controller 在主线程"落账"(见手册铁律三)。
    """

    key: str  # 派发时的 mo_info.name,用于回找任务
    ok: bool
    error: str | None = None
    # 成功时:替换后的完整 mo_info(含终态、可能的改名/新路径)
    mo_info: MoModInfo | None = None
    # 因取消而中断(不是失败):不计入失败、不进入重试列表
    cancelled: bool = False


def sanitize_mod_name(raw: str | None) -> str:
    """把源 mod 名称清理成 Windows 目录安全的 MO2 mod 名。"""
    safe_name = re.sub(r'[\\\/:*?"<>|]', "_", raw or DEFAULT_MOD_NAME).strip(" .")
    return "".join(ch for ch in safe_name if unicodedata.category(ch) != "Cc")
