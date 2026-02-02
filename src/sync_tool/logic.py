import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import mobase

from ..game_basic import DarkestDungeonGameBasic
from ..utils.logger import logger
from ..utils.steam_utils import find_workshop_data, find_workshop_path
from .constants import (
    DEFAULT_MOD_NAME,
    FILE_PREVIEW_ICON,
    FILE_PREVIEW_ICON_HIDDEN,
    FILE_PROJECT_XML,
    FILE_PROJECT_XML_HIDDEN,
    FOLDER_LOCAL_MOD_SKIP,
    KEY_APP_WORKSHOP,
    KEY_MANIFEST,
    KEY_WORKSHOP_ITEMS_INSTALLED,
    LEGACY_ICON_PATTERN,
    LEGACY_MANIFEST_PATTERN,
    LEGACY_XML_PATTERN,
    MO2_OVERWRITE_MOD_NAME,
    PATTERN_MANIFEST,
    SETTING_ID,
    SETTING_IS_WORKSHOP,
    SETTING_SOURCE_PATH,
    SETTING_TIME_UPDATED,
    TOKEN_LOCAL,
    TOKEN_WORKSHOP,
)
from .data_types import (
    ModSyncInfo2,
    ModXmlData,
    MoModInfo,
    SourceModInfo,
    SyncStatus,
)


class SyncManager:
    def __init__(self, organizer: mobase.IOrganizer, plugin_name: str, game_path: Path):
        self._organizer = organizer
        self.plugin_name = plugin_name
        self.game_path = game_path
        self.mods_root = Path(self._organizer.modsPath())
        self.local_mods_path = self.game_path / "mods"
        self.workshop_path = None
        workshop_path = find_workshop_path().get(DarkestDungeonGameBasic.GameSteamId)
        if workshop_path:
            self.workshop_path = workshop_path.resolve()

    def scan_all_mods(self) -> list[ModSyncInfo2]:
        mo_data = self._scan_mo_mods()
        local_data = self._scan_local_mods()
        workshop_data = self._scan_workshop_mods()
        mod_status_map = self._finalize_sync_status(mo_data, local_data, workshop_data)
        return mod_status_map

    def _scan_mo_mods(self) -> list[MoModInfo]:
        mo_mods: list[MoModInfo] = []
        mod_list = self._organizer.modList()

        for mod_name in mod_list.allMods():
            if mod_name == MO2_OVERWRITE_MOD_NAME:
                continue

            mod_interface: mobase.IModInterface = mod_list.getMod(mod_name)
            mod_path = Path(mod_interface.absolutePath())

            # legacy 信息
            legacy_isworkshop: bool | None = None
            legacy_id: str | None = None
            legacy_icon: Path | None = None
            legacy_manifest: str | None = None

            legacy_xml_files = list(mod_path.glob(LEGACY_XML_PATTERN))
            legacy_manifest_files = list(mod_path.glob(LEGACY_MANIFEST_PATTERN))
            legacy_icon_files = list(mod_path.glob(LEGACY_ICON_PATTERN))

            if legacy_xml_files:
                legacy_xml_file_name = legacy_xml_files[0].name
                legacy_id = legacy_xml_file_name[0:-4]  # 去掉前缀和后缀

            if legacy_manifest_files:
                legacy_manifest_file = legacy_manifest_files[0]
                legacy_manifest_file_name = legacy_manifest_file.name
                w_or_l = legacy_manifest_file_name[0]
                if w_or_l == "w":
                    legacy_isworkshop = True
                elif w_or_l == "l":
                    legacy_isworkshop = False
                else:
                    logger.warning(
                        f"无法识别旧版 Mod {mod_name} 的 manifest 文件名格式: {legacy_manifest_file_name}"
                    )
                if legacy_id != legacy_manifest_file_name[1:-9]:
                    logger.warning(
                        f"旧版 Mod {mod_name} 的 xml 和 manifest 文件 ID 不匹配: {legacy_id} vs {legacy_manifest_file_name[1:-9]}"
                    )
                legacy_manifest = legacy_manifest_file.read_text(encoding="utf-8")

            if legacy_icon_files:
                legacy_icon = legacy_icon_files[0]

            # 非legacy 信息
            mod_icon_path = mod_path / FILE_PREVIEW_ICON_HIDDEN
            mod_xml_path = mod_path / FILE_PROJECT_XML_HIDDEN

            mod_id = None
            mod_timeupdated = None
            mod_isworkshop = None
            mod_describe = None
            mod_source_path = None
            mod_icon = mod_icon_path if mod_icon_path.exists() else None
            mod_xml = mod_xml_path if mod_xml_path.exists() else None

            plugin_id = mod_interface.pluginSetting(self.plugin_name, SETTING_ID)
            plugin_source_path = mod_interface.pluginSetting(
                self.plugin_name, SETTING_SOURCE_PATH
            )
            plugin_timeupdated = mod_interface.pluginSetting(
                self.plugin_name, SETTING_TIME_UPDATED
            )
            plugin_isworkshop = mod_interface.pluginSetting(
                self.plugin_name, SETTING_IS_WORKSHOP
            )

            if plugin_id:
                mod_id = str(plugin_id)
            if plugin_timeupdated:
                mod_timeupdated = int(str(plugin_timeupdated))
            if plugin_source_path:
                assert type(plugin_source_path) is str
                if plugin_source_path.find(TOKEN_WORKSHOP) != -1 and self.workshop_path:
                    plugin_source_path = plugin_source_path.replace(
                        TOKEN_WORKSHOP,
                        str(self.workshop_path),
                    )
                if plugin_source_path.find(TOKEN_LOCAL) != -1:
                    plugin_source_path = plugin_source_path.replace(
                        TOKEN_LOCAL,
                        str(self.local_mods_path),
                    )
                mod_source_path = Path(plugin_source_path)
            if plugin_isworkshop is not None:
                mod_isworkshop = (
                    plugin_isworkshop is False or plugin_isworkshop == "false"
                )

            if mod_xml and mod_xml.exists():
                _, mod_describe = self._get_xml_data(mod_xml)

            mo_mods.append(
                MoModInfo(
                    id=mod_id,
                    name=mod_name,
                    icon=mod_icon or legacy_icon,
                    path=mod_path,
                    describe=mod_describe,
                    source_path=mod_source_path,
                    timeupdated=mod_timeupdated,
                    isworkshop=mod_isworkshop,
                    legacy_id=legacy_id,
                    legacy_icon=legacy_icon,
                    legacy_manifest=legacy_manifest,
                    legacy_isworkshop=legacy_isworkshop,
                )
            )
        return mo_mods

    def _scan_local_mods(self) -> list[SourceModInfo]:
        local_mods: list[SourceModInfo] = []
        if not self.local_mods_path.exists():
            return local_mods

        with os.scandir(self.local_mods_path) as it:
            for entry in it:
                if not entry.is_dir() or entry.name == FOLDER_LOCAL_MOD_SKIP:
                    continue

                xml_path = Path(entry.path) / FILE_PROJECT_XML
                if not xml_path.exists():
                    continue

                mod_path = Path(entry.path).resolve()
                mod_name, describe = self._get_xml_data(xml_path)
                icon_path = mod_path / FILE_PREVIEW_ICON
                icon_path = icon_path if icon_path.exists() else None
                timeupdated = self.get_last_mtime(mod_path)
                legacy_id = None

                legacy_manifest_files = list(mod_path.glob(PATTERN_MANIFEST))
                if legacy_manifest_files:
                    legacy_manifest_file = legacy_manifest_files[0]
                    legacy_manifest_file_name = legacy_manifest_file.name
                    legacy_id = legacy_manifest_file_name[1:-9]

                local_mods.append(
                    SourceModInfo(
                        id=None,
                        name=mod_name,
                        icon=icon_path,
                        path=mod_path,
                        description=describe,
                        timeupdated=timeupdated,
                        legacy_id=legacy_id,
                    )
                )
        return local_mods

    def _scan_workshop_mods(self) -> list[SourceModInfo]:
        workshop_mods: list[SourceModInfo] = []
        if not self.workshop_path or not self.workshop_path.exists():
            return workshop_mods

        workshop_rawdata = find_workshop_data(DarkestDungeonGameBasic.GameSteamId)
        if not workshop_rawdata:
            return workshop_mods
        workshop_data: dict[str, dict[str, str]] = workshop_rawdata[KEY_APP_WORKSHOP][
            KEY_WORKSHOP_ITEMS_INSTALLED
        ]
        with os.scandir(self.local_mods_path) as it:
            for entry in it:
                if not entry.is_dir():
                    continue

                mod_path = Path(entry.path).resolve()
                mod_id = mod_path.name
                xml_path = mod_path / FILE_PROJECT_XML
                if not xml_path.exists():
                    continue

                mod_name, describe = self._get_xml_data(xml_path)
                icon_path = mod_path / FILE_PREVIEW_ICON
                mod_icon = icon_path if icon_path.exists() else None
                timeupdated = workshop_data[mod_id][SETTING_TIME_UPDATED]
                timeupdated = int(timeupdated)
                manifest = workshop_data[mod_id][KEY_MANIFEST]

                workshop_mods.append(
                    SourceModInfo(
                        id=mod_id,
                        name=mod_name,
                        icon=mod_icon,
                        path=mod_path,
                        description=describe,
                        timeupdated=timeupdated,
                        manifest=manifest,
                    )
                )
        return workshop_mods

    def _finalize_sync_status(
        self,
        mo2_data: list[MoModInfo],
        local_data: list[SourceModInfo],
        workshop_data: list[SourceModInfo],
    ) -> list[ModSyncInfo2]:
        """最终确定同步状态"""

        mod_sync_info_map: list[ModSyncInfo2] = []

        local_path_map = {mod.path: mod for mod in local_data if mod.path}
        local_legacy_id_map = {
            mod.legacy_id: mod for mod in local_data if mod.legacy_id
        }
        workshop_id_map = {mod.id: mod for mod in workshop_data if mod.id}
        used_local_mod_paths: set[Path] = set()
        used_workshop_mod_ids: set[str] = set()

        # 预先计算已占用的 ID 集合 ---
        existing_ids = set()
        for m in mo2_data + workshop_data:
            if m.id and m.id.isdigit():
                existing_ids.add(int(m.id))

        next_id = 0  # 游标

        # 处理 MO2 Mod 列表
        for mo_info in mo2_data:
            if not mo_info.id and not mo_info.legacy_id and not mo_info.source_path:
                logger.info(f"跳过无任何源信息的 Mod: {mo_info.name}")
                continue

            while next_id in existing_ids:
                next_id += 1

            mod_id = None
            source_info = None
            mod_status = SyncStatus.SYNCED

            if mo_info.legacy_id:  # 旧版信息优先级更高
                mod_status = SyncStatus.OUTDATED

                if mo_info.legacy_isworkshop:  # 来自工坊
                    mod_id = mo_info.legacy_id

                    if mo_info.legacy_id in workshop_id_map:
                        source_info = workshop_id_map[mo_info.legacy_id]
                        if mo_info.legacy_manifest == source_info.manifest:
                            mo_info.timeupdated = source_info.timeupdated
                        used_workshop_mod_ids.add(mo_info.legacy_id)
                else:  # 来自本地
                    mod_id = str(next_id)
                    existing_ids.add(next_id)  # 标记为已用

                    if mo_info.legacy_id in local_legacy_id_map:
                        source_info = local_legacy_id_map[mo_info.legacy_id]
                        used_local_mod_paths.add(source_info.path)

            elif mo_info.id:  # 新版有 ID，来自工坊
                mod_id = mo_info.id

                if mo_info.id in workshop_id_map:  # 找到对应工坊源
                    source_info = workshop_id_map[mo_info.id]
                    if (
                        source_info.timeupdated
                        and mo_info.timeupdated
                        and source_info.timeupdated > mo_info.timeupdated
                    ):
                        mod_status = SyncStatus.UPDATEABLE
                    used_workshop_mod_ids.add(mo_info.id)

            elif mo_info.source_path:  # 新版无 ID，来自本地
                mod_id = str(next_id)
                existing_ids.add(next_id)  # 标记为已用

                if mo_info.source_path in local_path_map:  # 找到对应本地源
                    source_info = local_path_map[mo_info.source_path]
                    used_local_mod_paths.add(source_info.path)

            else:
                logger.warning(f"跳过无任何源信息的 MoMod: {mo_info.name}")
                continue

            mod_sync_info_map.append(
                ModSyncInfo2(
                    id=mod_id,
                    mo_info=mo_info,
                    source_info=source_info,
                    status=mod_status,
                )
            )

        # 处理剩余的本地 Mod (新增同步)
        unused_local_mod = [
            mod for mod in local_data if mod.path not in used_local_mod_paths
        ]
        for source_info in unused_local_mod:
            while next_id in existing_ids:
                next_id += 1

            mod_id = str(next_id)
            existing_ids.add(next_id)  # 标记为已用

            safe_name = re.sub(
                r'[\\\/:*?"<>|]', "_", source_info.name or DEFAULT_MOD_NAME
            ).strip()
            mo_path = self.mods_root / safe_name
            mo_info = MoModInfo(
                id=None,
                name=safe_name,
                icon=source_info.icon,
                path=mo_path,
                describe=source_info.description,
                source_path=source_info.path,
                timeupdated=source_info.timeupdated,
                isworkshop=False,
                legacy_id=None,
                legacy_icon=None,
                legacy_manifest=None,
                legacy_isworkshop=None,
            )

            mod_sync_info_map.append(
                ModSyncInfo2(
                    id=mod_id,
                    mo_info=mo_info,
                    source_info=source_info,
                    status=SyncStatus.SYNCABLE,
                )
            )

        # 处理剩余的工坊 Mod (新增同步)
        unused_workshop_mod = [
            mod for mod in workshop_data if mod.id not in used_workshop_mod_ids
        ]
        for source_info in unused_workshop_mod:
            mod_id = source_info.id
            if not mod_id:
                continue

            safe_name = re.sub(
                r'[\\\/:*?"<>|]', "_", source_info.name or DEFAULT_MOD_NAME
            ).strip()
            mo_path = self.mods_root / safe_name
            mo_info = MoModInfo(
                id=mod_id,
                name=safe_name,
                icon=source_info.icon,
                path=mo_path,
                describe=source_info.description,
                source_path=source_info.path,
                timeupdated=source_info.timeupdated,
                isworkshop=True,
                legacy_id=None,
                legacy_icon=None,
                legacy_manifest=None,
                legacy_isworkshop=None,
            )

            mod_sync_info_map.append(
                ModSyncInfo2(
                    id=mod_id,
                    mo_info=mo_info,
                    source_info=source_info,
                    status=SyncStatus.SYNCABLE,
                )
            )
        return mod_sync_info_map

    def get_last_mtime(self, path: Path) -> int:
        """高效获取文件夹内最后修改时间 (Unix时间戳)"""
        max_mtime = 0
        try:
            for entry in os.scandir(path):
                if entry.is_file():
                    # 仅对比秒级即可，ns 可能会因文件系统差异导致误判更新
                    max_mtime = max(max_mtime, int(entry.stat().st_mtime))
                elif entry.is_dir():
                    max_mtime = max(max_mtime, self.get_last_mtime(Path(entry.path)))
        except PermissionError:
            logger.warning(f"无权访问路径: {path}")
        return max_mtime

    def parse_project_xml(self, xml_path: Path) -> ModXmlData:
        if not xml_path.exists():
            return ModXmlData()
        try:
            tree = ET.parse(xml_path)
            root = tree.getroot()
            name = root.findtext("Title", default="无名称")
            desc = root.findtext("ItemDescription", default="无描述")

            # Version
            try:
                v_major = int(root.findtext("VersionMajor", default="0"))
                v_minor = int(root.findtext("VersionMinor", default="0"))
                v_patch = int(root.findtext("TargetBuild", default="0"))
            except (ValueError, TypeError):
                v_major, v_minor, v_patch = 0, 0, 0
            versions = (v_major, v_minor, v_patch)

            # Tags
            tags = []
            tags_elem = root.find("Tags")
            if tags_elem is not None:
                for child in tags_elem:
                    if child.text:
                        tags.append(child.text)

            # PublishedFileId
            published_file_id = root.findtext("PublishedFileId", default="0")

            return ModXmlData(
                title=name,
                description=desc,
                versions=versions,
                tags=tags,
                published_file_id=published_file_id,
            )
        except (ET.ParseError, OSError):
            return ModXmlData()

    def _get_xml_data(self, xml_path: Path) -> tuple[str, str]:
        data = self.parse_project_xml(xml_path)
        return data.title, data.description
