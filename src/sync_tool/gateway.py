"""MobaseGateway:主线程唯一的 mobase 出口。

线程规则见 docs/mobase_threading_manual.md:
- 本类所有方法只能从 Qt 主线程调用;
- 返回值只含纯 Python 数据(绝不返回 mobase 对象引用);
- workshop/local 路径在 snapshot() 时采集一次并缓存,避免反复扫 Steam。

worker 线程对 MO2 的一切诉求经由 controller 转发到这里
(BlockingQueuedConnection,模态进度框保证主线程事件循环存活)。
"""

from dataclasses import dataclass
from pathlib import Path

import mobase
from PyQt6.QtCore import QTimer

from ..game import DarkestDungeonGame
from ..game_basic import DarkestDungeonGameBasic
from ..utils.instance_manager import Registry
from ..utils.logger import logger
from ..utils.steam_utils import find_workshop_data, find_workshop_path
from .constants import (
    KEY_ID,
    KEY_ISWORKSHOP,
    KEY_LOCAL_ID,
    KEY_SOURCE_PATH,
    KEY_SYNC_STATUS,
    KEY_TIMEUPDATED,
    PLUGIN_NAME,
    TOKEN_LOCAL,
    TOKEN_WORKSHOP,
)
from .data import ModXmlData, MoModInfo, ScanContext, SyncStatus


class GatewayError(Exception):
    """mobase 操作失败,消息面向用户。"""


@dataclass
class ModRef:
    """createMod 的结果快照:只含字符串/路径,不持有 C++ 对象。"""

    name: str  # createMod 实际确认的名称(可能与请求名不同,如重名后缀)
    path: Path


def _raw_setting(mod: mobase.IModInterface, key: str):
    return mod.pluginSetting(PLUGIN_NAME, key)


def _get_str_setting(mod: mobase.IModInterface, key: str) -> str | None:
    raw = _raw_setting(mod, key)
    return str(raw) if raw is not None else None


def _get_int_setting(mod: mobase.IModInterface, key: str) -> int | None:
    raw = _raw_setting(mod, key)
    if raw is None:
        return None
    try:
        return int(str(raw))
    except ValueError:
        return None


def _get_optional_bool_setting(mod: mobase.IModInterface, key: str) -> bool | None:
    raw = _raw_setting(mod, key)
    if raw is None:
        return None
    if isinstance(raw, str):
        return raw.lower() == "true"
    return bool(raw)


class MobaseGateway:
    def __init__(self, organizer: mobase.IOrganizer):
        self._organizer = organizer
        # 路径缓存:snapshot() 时刷新;None 表示未采集
        self._workshop_path: Path | None = None
        self._local_mods_path: Path | None = None
        self._paths_discovered = False
        self._refresh_pending = False

    # ------------------------------------------------------------------
    # 路径(缓存)
    # ------------------------------------------------------------------

    def _discover_paths(self) -> None:
        """采集 Steam 工坊路径与游戏本地 mods 路径(主线程,有 IO 成本)。"""
        self._workshop_path = find_workshop_path().get(
            DarkestDungeonGameBasic.GameSteamId
        )
        game = Registry.get(DarkestDungeonGame)
        self._local_mods_path = Path(game.gameDirectory().absolutePath()) / "mods"
        self._paths_discovered = True

    def _ensure_paths(self) -> None:
        if not self._paths_discovered:
            self._discover_paths()

    @property
    def mods_root(self) -> Path:
        return Path(self._organizer.modsPath())

    # ------------------------------------------------------------------
    # 快照:主线程 → 后台的数据边界
    # ------------------------------------------------------------------

    def snapshot(self) -> ScanContext:
        """采集全部 MO2/Steam 状态为纯数据。较重(Steam 库扫描 + 逐 mod 读设置)。"""
        self._discover_paths()
        workshop_items = self._read_workshop_items()

        mod_list = self._organizer.modList()
        mo_mods: list[tuple[MoModInfo, Path]] = []
        for mod_name in mod_list.allMods():
            if mod_name == "Overwrite":
                continue
            mod_interface = mod_list.getMod(mod_name)
            if mod_interface is None:
                # allMods 与 getMod 之间存在 TOCTOU(手册 §3),mod 刚被删除
                logger.warning(f"扫描时 Mod 已不存在,跳过: {mod_name}")
                continue
            mo_mods.append(
                (
                    self._read_mod_info(mod_interface),
                    Path(mod_interface.absolutePath()),
                )
            )

        return ScanContext(
            mods_root=self.mods_root,
            workshop_path=self._workshop_path,
            local_mods_path=self._local_mods_path,
            workshop_items=workshop_items,
            mo_mods=mo_mods,
        )

    def _read_workshop_items(self) -> dict[str, dict[str, str]]:
        try:
            workshop_rawdata = find_workshop_data(DarkestDungeonGameBasic.GameSteamId)
            if not workshop_rawdata:
                return {}
            return workshop_rawdata["AppWorkshop"]["WorkshopItemsInstalled"]
        except (KeyError, OSError):
            logger.warning("读取 Steam 工坊数据失败,本次扫描将不包含工坊 Mod")
            return {}

    def _read_mod_info(self, mod: mobase.IModInterface) -> MoModInfo:
        source_path_str = _get_str_setting(mod, KEY_SOURCE_PATH)
        if source_path_str:
            self._ensure_paths()
            if self._workshop_path is not None:
                source_path_str = source_path_str.replace(
                    TOKEN_WORKSHOP, str(self._workshop_path)
                )
            if self._local_mods_path is not None:
                source_path_str = source_path_str.replace(
                    TOKEN_LOCAL, str(self._local_mods_path)
                )

        sync_status = SyncStatus.SYNCED
        status_str = _get_str_setting(mod, KEY_SYNC_STATUS)
        if status_str:
            try:
                sync_status = SyncStatus[status_str]
            except KeyError:
                pass

        return MoModInfo(
            path=Path(mod.absolutePath()),
            id=_get_str_setting(mod, KEY_ID),
            local_id=_get_str_setting(mod, KEY_LOCAL_ID),
            name=mod.name(),
            source_path=Path(source_path_str) if source_path_str else None,
            timeupdated=_get_int_setting(mod, KEY_TIMEUPDATED),
            isworkshop=_get_optional_bool_setting(mod, KEY_ISWORKSHOP),
            sync_status=sync_status,
        )

    # ------------------------------------------------------------------
    # 写操作(全部主线程)
    # ------------------------------------------------------------------

    def _resolve_mod(self, mod_name: str, action: str) -> mobase.IModInterface:
        mod = self._organizer.modList().getMod(mod_name)
        if mod is None:
            raise GatewayError(f"无法找到 Mod 来{action}: {mod_name}")
        return mod

    def create_mod(self, name: str) -> ModRef:
        """创建新的 MO2 mod,并立即 refresh 使其名字登记进索引。

        目标目录已存在时 MO2 会弹覆盖/合并/改名对话框,因此只能主线程调用
        (手册 §3)。refresh 不是可选优化而是安全前提(手册 §5 坑 1):
        createMod 只把新 ModInfo 放进 s_Collection、不更新名字索引
        s_ModsByName;若不 refresh 就继续 addCategory(新标签) →
        CategoryFactory::saveCategories → MainWindow::categoriesSaved
        会遍历 allMods() 并对每个 mod 调 ModInfo::getByName ——
        该函数对未知名字做 s_Collection[UINT_MAX] 野读,直接崩溃
        (实测 dump 定位,2026-08-28)。refresh → updateFromDisc →
        updateIndices 是唯一能登记新名字的公开途径。
        实测本规模实例 updateFromDisc 约 44ms,每个新 mod 一次可接受。
        """
        mod = self._organizer.createMod(mobase.GuessedString(name))
        if mod is None:
            raise GatewayError(f"创建 Mod 失败: {name}(organizer 返回空接口)")
        mod_name = mod.name()
        mod_path = Path(mod.absolutePath())

        # refresh 会重建全部 ModInfo 对象,上面拿到的接口随即失效,
        # 刷新后重新按名字解析(此时名字已登记,一定能找到)
        self._organizer.refresh()
        registered = self._organizer.modList().getMod(mod_name)
        if registered is None:
            raise GatewayError(f"创建 Mod 后无法在列表中找到它: {mod_name}")
        return ModRef(name=mod_name, path=mod_path)

    def write_state(self, mod_name: str, mo_info: MoModInfo) -> None:
        """把 mo_info 的持久化字段写入 MO2 plugin settings(meta.ini)。"""
        mod = self._resolve_mod(mod_name, "保存设置")
        self._ensure_paths()

        if mo_info.id is not None:
            mod.setPluginSetting(PLUGIN_NAME, KEY_ID, mo_info.id)
        if mo_info.local_id is not None:
            mod.setPluginSetting(PLUGIN_NAME, KEY_LOCAL_ID, mo_info.local_id)

        if mo_info.source_path is not None:
            src_path = str(mo_info.source_path.absolute())
            if (
                self._workshop_path
                and self._workshop_path in mo_info.source_path.parents
            ):
                src_path = src_path.replace(
                    str(self._workshop_path.absolute()), TOKEN_WORKSHOP
                )
            if (
                self._local_mods_path
                and self._local_mods_path in mo_info.source_path.parents
            ):
                src_path = src_path.replace(
                    str(self._local_mods_path.absolute()), TOKEN_LOCAL
                )
            mod.setPluginSetting(PLUGIN_NAME, KEY_SOURCE_PATH, src_path)

        if mo_info.timeupdated is not None:
            mod.setPluginSetting(PLUGIN_NAME, KEY_TIMEUPDATED, mo_info.timeupdated)
        if mo_info.isworkshop is not None:
            mod.setPluginSetting(PLUGIN_NAME, KEY_ISWORKSHOP, mo_info.isworkshop)
        # sync_status 理论上不会为 None;显式判断保持与旧逻辑一致
        if mo_info.sync_status is not None:
            mod.setPluginSetting(PLUGIN_NAME, KEY_SYNC_STATUS, mo_info.sync_status.name)
        logger.info(f"设置已保存到 Mod: {mod.name()}")

    def apply_metadata(self, mod_name: str, xml_data: ModXmlData) -> None:
        """把 project.xml 的元数据回填到 MO2(版本/分类/URL)。

        注意:MO2 的 setVersion 只把 meta.ini 标脏,并不立即落盘;
        依赖随后的 write_state → saveMeta() 把版本一起写盘,
        所以 worker 里必须先 apply_metadata 再 write_state(顺序不能反)。
        """
        mod = self._resolve_mod(mod_name, "更新元数据")

        if xml_data.versions:
            mod.setVersion(mobase.VersionInfo(*xml_data.versions))

        current_categories = mod.categories()
        for tag in xml_data.tags:
            if tag not in current_categories:
                mod.addCategory(str(tag))

        if not mod.url() and xml_data.published_file_id:
            mod.setUrl(
                "https://steamcommunity.com/sharedfiles/filedetails/"
                f"?id={xml_data.published_file_id}"
            )

    # ------------------------------------------------------------------
    # refresh 节流
    # ------------------------------------------------------------------

    def save_setting(self, key: str, value) -> None:
        """插件全局设置(pluginSetting)。需要在 settings() 注册过键名,
        否则 MO2 会抛"unknown plugin"异常。"""
        self._organizer.setPluginSetting(PLUGIN_NAME, key, value)

    def request_refresh(self) -> None:
        """请求刷新 MO2(全 mods 目录重扫,昂贵)。

        同一轮事件循环内的多次请求合并为一次;调用方也应尽量
        只在批次结束时调用一次,而不是每个 mod 一次。
        """
        if self._refresh_pending:
            return
        self._refresh_pending = True
        QTimer.singleShot(0, self._do_refresh)

    def _do_refresh(self) -> None:
        self._refresh_pending = False
        self._organizer.refresh()
