from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any

import mobase
from PyQt6.QtGui import QPixmap

from .constants import PLUGIN_NAME, TOKEN_LOCAL, TOKEN_WORKSHOP


def _get_str_setting(mod_interface: mobase.IModInterface, key: str) -> str | None:
    """获取字符串类型的插件设置"""
    raw = mod_interface.pluginSetting(PLUGIN_NAME, key)
    return str(raw) if raw is not None else None


def _get_int_setting(mod_interface: mobase.IModInterface, key: str) -> int | None:
    """获取整数类型的插件设置"""
    raw = mod_interface.pluginSetting(PLUGIN_NAME, key)
    return int(str(raw)) if raw is not None else None


def _get_bool_setting(
    mod_interface: mobase.IModInterface, key: str, default: bool
) -> bool:
    """获取布尔类型的插件设置

    处理可能返回的字符串 "True"/"False" 情况
    """
    raw = mod_interface.pluginSetting(PLUGIN_NAME, key)
    if raw is None:
        return default
    # 处理字符串形式的布尔值
    if isinstance(raw, str):
        return raw.lower() == "true"
    return bool(raw)


def _get_optional_bool_setting(
    mod_interface: mobase.IModInterface, key: str
) -> bool | None:
    """获取可选的布尔类型插件设置

    处理可能返回的字符串 "True"/"False" 情况
    """
    raw = mod_interface.pluginSetting(PLUGIN_NAME, key)
    if raw is None:
        return None
    if isinstance(raw, str):
        return raw.lower() == "true"
    return bool(raw)


class PostLoadAction(Enum):
    NONE = auto()  # 仅刷新显示
    SYNC_ALL = auto()  # 刷新后执行全部同步
    UPDATE_ALL = auto()  # 刷新后执行全部更新
    UPGRADE_ALL = auto()  # 刷新后执行全部升级


class SyncStatus(Enum):
    SYNCFAILED = auto()  # 同步失败
    OUTDATED = auto()  # 有对应mod，但是是v1版本
    UPDATEABLE = auto()  # 有对应mod，需要更新
    SYNCABLE = auto()  # 没有对应mod，需要同步
    SYNCED = auto()  # 有对应mod，已同步，无更新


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
    sync_status: SyncStatus  # 同步状态
    name: str
    id: str | None = None
    icon: Path | None = None
    description: str | None = None
    source_path: Path | None = None
    timeupdated: int | None = None
    isworkshop: bool | None = None
    legacy_id: str | None = None
    legacy_icon: Path | None = None
    legacy_manifest: str | None = None
    legacy_isworkshop: bool | None = None

    # 配置键名常量
    _CONFIG_KEY_ID = "id"
    _CONFIG_KEY_SOURCE_PATH = "source_path"
    _CONFIG_KEY_TIMEUPDATED = "timeupdated"
    _CONFIG_KEY_ISWORKSHOP = "isworkshop"
    _CONFIG_KEY_SYNC_STATUS = "sync_status"  # 存储同步状态
    _CONFIG_KEY_SYNC_ENABLED = "sync_enabled"  # TODO: 这个配置项目前没有使用，可以在后续功能中添加同步忽略相关逻辑
    _CONFIG_KEY_UPDATE_ENABLED = "update_enabled"  # 同上，暂未使用

    @classmethod
    def from_plugin_settings(
        cls,
        mod_interface: mobase.IModInterface,
        workshop_path: str,
        local_mods_path: str,
    ) -> "MoModInfo":
        """从MO2插件设置创建MoModInfo实例

        Args:
            mod_interface: MO2插件接口对象
            mod_path: 模组路径
            mod_name: 模组名称

        Returns:
            MoModInfo 实例
        """
        # 加载配置设置
        plugin_id = _get_str_setting(mod_interface, cls._CONFIG_KEY_ID)
        plugin_source_path = _get_str_setting(
            mod_interface, cls._CONFIG_KEY_SOURCE_PATH
        )
        if plugin_source_path:
            if TOKEN_WORKSHOP in plugin_source_path and workshop_path:
                plugin_source_path = plugin_source_path.replace(
                    TOKEN_WORKSHOP, str(workshop_path)
                )
            if TOKEN_LOCAL in plugin_source_path:
                plugin_source_path = plugin_source_path.replace(
                    TOKEN_LOCAL, str(local_mods_path)
                )

        plugin_timeupdated = _get_int_setting(
            mod_interface, cls._CONFIG_KEY_TIMEUPDATED
        )
        plugin_isworkshop = _get_optional_bool_setting(
            mod_interface, cls._CONFIG_KEY_ISWORKSHOP
        )

        # 读取同步状态
        plugin_sync_status: SyncStatus = SyncStatus.SYNCED
        status_str = _get_str_setting(mod_interface, cls._CONFIG_KEY_SYNC_STATUS)
        if status_str:
            try:
                plugin_sync_status = SyncStatus[status_str]
            except KeyError:
                pass

        return cls(
            path=Path(mod_interface.absolutePath()),
            id=plugin_id,
            name=mod_interface.name(),
            source_path=Path(plugin_source_path) if plugin_source_path else None,
            timeupdated=plugin_timeupdated,
            isworkshop=plugin_isworkshop,
            sync_status=plugin_sync_status,
        )

    def save_to_plugin_settings(
        self,
        mod_interface: mobase.IModInterface,
        workshop_path: Path,
        local_mods_path: Path,
    ) -> None:
        """将当前实例保存到MO2插件设置

        Args:
            mod_interface: MO2插件接口对象
        """
        # 保存各个配置项
        if self.id is not None:
            mod_interface.setPluginSetting(PLUGIN_NAME, self._CONFIG_KEY_ID, self.id)

        if self.source_path is not None:
            src_path = str(self.source_path.absolute())
            if workshop_path in self.source_path.parents:
                src_path = src_path.replace(
                    str(workshop_path.absolute()), TOKEN_WORKSHOP
                )
            if local_mods_path in self.source_path.parents:
                src_path = src_path.replace(
                    str(local_mods_path.absolute()), TOKEN_LOCAL
                )
            mod_interface.setPluginSetting(
                PLUGIN_NAME, self._CONFIG_KEY_SOURCE_PATH, src_path
            )

        if self.timeupdated is not None:
            mod_interface.setPluginSetting(
                PLUGIN_NAME, self._CONFIG_KEY_TIMEUPDATED, self.timeupdated
            )

        if self.isworkshop is not None:
            mod_interface.setPluginSetting(
                PLUGIN_NAME, self._CONFIG_KEY_ISWORKSHOP, self.isworkshop
            )

        if self.sync_status is not None:
            mod_interface.setPluginSetting(
                PLUGIN_NAME, self._CONFIG_KEY_SYNC_STATUS, self.sync_status.name
            )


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

    def to_plugin_settings_dict(self) -> dict[str, Any]:
        """转换为插件设置字典格式

        Returns:
            包含配置信息的字典
        """
        settings = {}
        if self.id is not None:
            settings["id"] = self.id
        if self.timeupdated is not None:
            settings["timeupdated"] = self.timeupdated
        return settings


@dataclass
class ModSyncInfo2:
    id: str
    mo_info: MoModInfo
    source_info: SourceModInfo | None = None
    cached_pixmap1: QPixmap | None = None  # 缓存源图标
    cached_pixmap2: QPixmap | None = None  # 缓存目标图标

    def set_sync_status(self, new_status: SyncStatus):
        """更新同步状态并清除相关缓存"""
        if self.mo_info.sync_status == new_status:
            return  # 状态未改变，无需更新
        self.mo_info.sync_status = new_status

        if new_status == SyncStatus.SYNCED:
            if self.source_info:
                self.mo_info.timeupdated = self.source_info.timeupdated
                self.mo_info.sync_status = SyncStatus.SYNCED
            else:
                raise ValueError("没有源模组信息，无法将状态设置为 SYNCED")
        else:
            raise ValueError("目前尚未支持设置为该状态.")
