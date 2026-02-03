from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any

import mobase
from PyQt6.QtGui import QPixmap

from .constants import TOKEN_LOCAL, TOKEN_WORKSHOP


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
    _CONFIG_KEY_SYNC_ENABLED = "sync_enabled"  # TODO: 这个配置项目前没有使用，可以在后续功能中添加同步忽略相关逻辑
    _CONFIG_KEY_UPDATE_ENABLED = "update_enabled"  # 同上，暂未使用

    @classmethod
    def from_plugin_settings(
        cls,
        mod_interface: mobase.IModInterface,
        plugin_name: str,
        workshop_path: str,
        local_mods_path: str,
    ) -> "MoModInfo":
        """从MO2插件设置创建MoModInfo实例

        Args:
            mod_interface: MO2插件接口对象
            plugin_name: 插件名称
            mod_path: 模组路径
            mod_name: 模组名称

        Returns:
            MoModInfo 实例
        """
        # 加载配置设置并进行类型转换
        plugin_id_raw = mod_interface.pluginSetting(plugin_name, cls._CONFIG_KEY_ID)
        plugin_id = str(plugin_id_raw) if plugin_id_raw is not None else None

        plugin_source_path_raw = mod_interface.pluginSetting(
            plugin_name, cls._CONFIG_KEY_SOURCE_PATH
        )
        plugin_source_path = (
            str(plugin_source_path_raw) if plugin_source_path_raw is not None else None
        )
        if plugin_source_path:
            if plugin_source_path.find(TOKEN_WORKSHOP) != -1 and workshop_path:
                plugin_source_path = plugin_source_path.replace(
                    TOKEN_WORKSHOP,
                    str(workshop_path),
                )
            if plugin_source_path.find(TOKEN_LOCAL) != -1:
                plugin_source_path = plugin_source_path.replace(
                    TOKEN_LOCAL,
                    str(local_mods_path),
                )
                plugin_source_path = Path(plugin_source_path)

        plugin_timeupdated_raw = mod_interface.pluginSetting(
            plugin_name, cls._CONFIG_KEY_TIMEUPDATED
        )
        plugin_timeupdated = (
            int(str(plugin_timeupdated_raw))
            if plugin_timeupdated_raw is not None
            else None
        )

        plugin_isworkshop_raw = mod_interface.pluginSetting(
            plugin_name, cls._CONFIG_KEY_ISWORKSHOP
        )
        plugin_isworkshop = (
            bool(plugin_isworkshop_raw) if plugin_isworkshop_raw is not None else None
        )

        return cls(
            path=Path(mod_interface.absolutePath()),
            id=plugin_id,
            name=mod_interface.name(),
            source_path=Path(plugin_source_path) if plugin_source_path else None,
            timeupdated=plugin_timeupdated,
            isworkshop=plugin_isworkshop,
        )

    def save_to_plugin_settings(
        self, mod_interface: mobase.IModInterface, plugin_name: str
    ) -> None:
        """将当前实例保存到MO2插件设置

        Args:
            mod_interface: MO2插件接口对象
            plugin_name: 插件名称
        """
        # 保存各个配置项
        if self.id is not None:
            mod_interface.setPluginSetting(plugin_name, self._CONFIG_KEY_ID, self.id)

        if self.source_path is not None:
            mod_interface.setPluginSetting(
                plugin_name, self._CONFIG_KEY_SOURCE_PATH, str(self.source_path)
            )

        if self.timeupdated is not None:
            mod_interface.setPluginSetting(
                plugin_name, self._CONFIG_KEY_TIMEUPDATED, self.timeupdated
            )

        if self.isworkshop is not None:
            mod_interface.setPluginSetting(
                plugin_name, self._CONFIG_KEY_ISWORKSHOP, self.isworkshop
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
