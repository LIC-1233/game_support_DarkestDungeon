import os
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import mobase

from ..game import DarkestDungeonGame
from ..game_basic import DarkestDungeonGameBasic
from ..utils.dd_xml_parse import parse_project_xml
from ..utils.file_utils import get_local_mod_last_mtime
from ..utils.instance_manager import Registry
from ..utils.logger import logger
from ..utils.steam_utils import find_workshop_data, find_workshop_path
from .constants import (
    DEFAULT_MOD_NAME,
    LEGACY_ICON_PATTERN,
    LEGACY_MANIFEST_PATTERN,
    LEGACY_XML_PATTERN,
)
from .data_types import (
    ModSyncInfo2,
    ModXmlData,
    MoModInfo,
    SourceModInfo,
    SyncStatus,
)


@dataclass
class ScanContext:
    mods_root: Path
    workshop_path: Path | None
    local_mods_path: Path
    mo_mods: list[tuple[MoModInfo, Path]]


class IdGenerator:
    """辅助类：用于管理并生成唯一的数字 ID"""

    def __init__(self, existing_ids: set[int]):
        self.existing_ids = existing_ids
        self.current = 0

    def next(self) -> str:
        while self.current in self.existing_ids:
            self.current += 1
        self.existing_ids.add(self.current)
        return str(self.current)


class SyncManager:
    def __init__(self, organizer: mobase.IOrganizer):
        self._organizer = organizer

    @property
    def mods_root(self) -> Path:
        return Path(self._organizer.modsPath())

    @property
    def game_path(self) -> Path:
        return Path(Registry.get(DarkestDungeonGame).gameDirectory().absolutePath())

    @property
    def local_mods_path(self) -> Path:
        return self.game_path / "mods"

    @property
    def workshop_path(self) -> Path | None:
        return find_workshop_path().get(DarkestDungeonGameBasic.GameSteamId)

    def update_status(self, mod_info: ModSyncInfo2, new_status: SyncStatus):
        """在主线程安全地更新 Mod 的同步状态"""
        mod_name = mod_info.mo_info.name
        try:
            mod = self._organizer.modList().getMod(mod_name)
            if not mod:
                raise ValueError(f"无法找到 Mod 来更新状态: {mod_name}")
            mod_info.set_sync_status(new_status)
            self.save_settings(mod_name, mod_info.mo_info)  # 同步状态改变后保存设置
            logger.info(f"Mod '{mod_name}' 状态已更新为 {new_status.name}")
        except Exception as e:
            raise ValueError(f"Error updating status for {mod_name}: {e}")

    def update_metadata(self, mod_name: str, xml_data: ModXmlData):
        """[新增] 在主线程安全更新 Mod 元数据"""
        try:
            mod = self._organizer.modList().getMod(mod_name)
            if not mod:
                raise ValueError(f"无法找到 Mod 来更新元数据: {mod_name}")

            if xml_data.versions:
                mod.setVersion(mobase.VersionInfo(*xml_data.versions))

            current_categories = mod.categories()
            for tag in xml_data.tags:
                if tag not in current_categories:
                    mod.addCategory(str(tag))

            if not mod.url() and xml_data.published_file_id:
                mod.setUrl(
                    f"https://steamcommunity.com/sharedfiles/filedetails/?id={xml_data.published_file_id}"
                )
        except Exception as e:
            raise ValueError(f"Error updating metadata for {mod_name}: {e}")

    def save_settings(self, mod_name: str, mo_info: MoModInfo):
        """在主线程中安全地保存插件设置"""
        try:
            mod_interface = self._organizer.modList().getMod(mod_name)
            if not mod_interface:
                # 这种情况可能发生，如果 mod 刚刚被删除了
                raise ValueError(f"无法找到 Mod 来保存设置: {mod_name}")

            mo_info.save_to_plugin_settings(
                mod_interface,
                self.workshop_path or Path(),
                self.local_mods_path,
            )
            logger.info(f"设置已保存到 Mod: {mod_interface.name()}")
        except Exception as e:
            raise ValueError(f"Error saving settings for {mod_name}: {e}")

    def create_scan_context(self) -> ScanContext:
        # 所有与mobase的交互必需在主线程调用
        workshop_path = self.workshop_path
        local_mods_path = self.local_mods_path
        mod_list = self._organizer.modList()
        mo_mods: list[tuple[MoModInfo, Path]] = []
        for mod_name in mod_list.allMods():
            if mod_name == "Overwrite":
                continue

            mod_interface: mobase.IModInterface = mod_list.getMod(mod_name)
            mod_path = Path(mod_interface.absolutePath())

            mo_mods.append((
                MoModInfo.from_plugin_settings(
                    mod_interface,
                    str(workshop_path) if workshop_path else "",
                    str(local_mods_path),
                ),
                mod_path,
            ))

        return ScanContext(
            mods_root=self.mods_root,
            workshop_path=workshop_path,
            local_mods_path=local_mods_path,
            mo_mods=mo_mods,
        )

    def scan_all_mods(self) -> list[ModSyncInfo2]:
        return self.scan_from_context(self.create_scan_context())

    @staticmethod
    def scan_from_context(context: ScanContext) -> list[ModSyncInfo2]:
        sync_helper = ScanHelper(
            mods_root=context.mods_root,
            workshop_path=context.workshop_path,
            local_mods_path=context.local_mods_path,
        )
        return sync_helper.scan(context.mo_mods)


class ScanHelper:
    """扫描相关的辅助类，提供执行扫描任务的能力"""

    def __init__(
        self,
        mods_root: Path,
        workshop_path: Path | None = None,
        local_mods_path: Path | None = None,
    ):
        super().__init__()
        self.mods_root = mods_root
        self.workshop_path = workshop_path
        self.local_mods_path = local_mods_path

    def scan(self, mo_mods: list[tuple[MoModInfo, Path]]) -> list[ModSyncInfo2]:
        mo_data = self._scan_mo_mods(mo_mods)
        local_data = self._scan_local_mods()
        workshop_data = self._scan_workshop_mods()
        return self._finalize_sync_status(mo_data, local_data, workshop_data)

    def _scan_mo_mods(self, mo_mod: list[tuple[MoModInfo, Path]]) -> list[MoModInfo]:
        mo_mods: list[MoModInfo] = []

        for mo_mod_info, mod_path in mo_mod:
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
                        f"无法识别旧版 Mod {mo_mod_info.name} 的 manifest 文件名格式: {legacy_manifest_file_name}"
                    )
                if legacy_id != legacy_manifest_file_name[1:-9]:
                    logger.warning(
                        f"旧版 Mod {mo_mod_info.name} 的 xml 和 manifest 文件 ID 不匹配: {legacy_id} vs {legacy_manifest_file_name[1:-9]}"
                    )
                legacy_manifest = legacy_manifest_file.read_text(encoding="utf-8")
                if not mo_mod_info.timeupdated:
                    legacy_manifest_mtime = get_local_mod_last_mtime(mod_path)
                    mo_mod_info.timeupdated = legacy_manifest_mtime

            if legacy_icon_files:
                legacy_icon = legacy_icon_files[0]

            # 非legacy 信息
            mod_icon_path = mod_path / "preview_icon.png.mohidden"
            mod_xml_path = mod_path / "project.xml.mohidden"

            mod_description = None
            mod_icon = mod_icon_path if mod_icon_path.exists() else None
            mod_xml = mod_xml_path if mod_xml_path.exists() else None

            if mod_xml and mod_xml.exists():
                _, mod_description = self._get_xml_data(mod_xml)

            mo_mod_info.icon = mod_icon or legacy_icon
            mo_mod_info.description = mod_description
            mo_mod_info.legacy_id = legacy_id
            mo_mod_info.legacy_icon = legacy_icon
            mo_mod_info.legacy_manifest = legacy_manifest
            mo_mod_info.legacy_isworkshop = legacy_isworkshop

            mo_mods.append(mo_mod_info)
        return mo_mods

    def _scan_local_mods(self) -> list[SourceModInfo]:
        local_mods: list[SourceModInfo] = []
        if not self.local_mods_path or not self.local_mods_path.exists():
            return local_mods

        with os.scandir(self.local_mods_path) as it:
            for entry in it:
                if not entry.is_dir() or entry.name == "!!MOD":
                    continue

                xml_path = Path(entry.path) / "project.xml"
                if not xml_path.exists():
                    continue

                mod_path = Path(entry.path).resolve()
                mod_name, describe = self._get_xml_data(xml_path)
                icon_path = mod_path / "preview_icon.png"
                icon_path = icon_path if icon_path.exists() else None

                start_time = time.perf_counter()
                timeupdated = get_local_mod_last_mtime(mod_path)
                elapsed = time.perf_counter() - start_time
                logger.debug(f"扫描路径 {mod_path} 耗时: {elapsed:.4f}s")
                legacy_id = None

                legacy_manifest_files = list(mod_path.glob("*.manifest"))
                if legacy_manifest_files:
                    legacy_manifest_file = legacy_manifest_files[0]
                    legacy_id = legacy_manifest_file.name[1:-9]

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
        workshop_data: dict[str, dict[str, str]] = workshop_rawdata["AppWorkshop"][
            "WorkshopItemsInstalled"
        ]
        for workshop_id, workshop_item in workshop_data.items():
            mod_path = self.workshop_path / workshop_id
            mod_id = workshop_id
            xml_path = mod_path / "project.xml"
            if not xml_path.exists():
                continue
            mod_name, describe = self._get_xml_data(xml_path)
            icon_path = mod_path / "preview_icon.png"
            mod_icon = icon_path if icon_path.exists() else None
            timeupdated = workshop_item["timeupdated"]
            timeupdated = int(timeupdated)
            manifest = workshop_item["manifest"]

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

        # 建立快速查找索引
        local_path_map = {m.path: m for m in local_data if m.path}
        local_legacy_id_map = {m.legacy_id: m for m in local_data if m.legacy_id}
        workshop_id_map = {m.id: m for m in workshop_data if m.id}
        # 追踪已使用的资源，用于后续找出“新增/未管理”的 Mod
        used_local_paths: set[Path] = set()
        used_workshop_ids: set[str] = set()

        # 预先计算已占用的 ID 集合 ---
        existing_ids = set()
        for m in mo2_data + workshop_data:
            if m.id and m.id.isdigit():
                existing_ids.add(int(m.id))
        id_gen = IdGenerator(existing_ids)

        # 1. 处理已存在的 MO2 Mods
        for mo_info in mo2_data:
            # 尝试找到对应的源 Mod (Local 或 Workshop)
            source_info = self._find_source_for_mo_mod(
                mo_info, local_path_map, local_legacy_id_map, workshop_id_map
            )

            self._update_mo_status(mo_info, source_info)
            final_id = self._determine_mod_id(mo_info, source_info, id_gen)

            # 如果完全没有源信息且找不到源，跳过
            if not source_info and not self._has_basic_info(mo_info):
                logger.info(f"跳过无任何源信息的 Mod: {mo_info.name}")
                continue

            # 标记资源为已使用
            if source_info:
                if source_info.id in workshop_id_map:
                    used_workshop_ids.add(source_info.id)
                elif source_info.path in local_path_map:
                    used_local_paths.add(source_info.path)

            # 计算最终 ID 和 状态
            mod_sync_info_map.append(
                ModSyncInfo2(id=final_id, mo_info=mo_info, source_info=source_info)
            )

        # 2. 处理新增/未管理的本地 Mods
        unused_local_mods = [m for m in local_data if m.path not in used_local_paths]
        for source in unused_local_mods:
            new_id = id_gen.next()
            mod_sync_info_map.append(
                self._create_new_sync_info(new_id, source, is_workshop=False)
            )

        # 3. 处理新增/未管理的工坊 Mods
        unused_workshop_mods = [
            m for m in workshop_data if m.id not in used_workshop_ids
        ]
        for source in unused_workshop_mods:
            if not source.id:
                continue
            mod_sync_info_map.append(
                self._create_new_sync_info(source.id, source, is_workshop=True)
            )

        return mod_sync_info_map

    def _has_basic_info(self, mo_info: MoModInfo) -> bool:
        return bool(mo_info.id or mo_info.legacy_id or mo_info.source_path)

    def _find_source_for_mo_mod(
        self,
        mo_info: MoModInfo,
        local_path_map: dict[Path, SourceModInfo],
        local_legacy_id_map: dict[str, SourceModInfo],
        workshop_id_map: dict[str, SourceModInfo],
    ) -> SourceModInfo | None:
        """根据 MO Mod 的元数据查找对应的源 Mod"""

        # 优先级 1: Legacy ID (旧版逻辑)
        if mo_info.legacy_id:
            if mo_info.legacy_isworkshop:
                return workshop_id_map.get(mo_info.legacy_id)
            else:
                return local_legacy_id_map.get(mo_info.legacy_id)

        # 优先级 2: Workshop ID (新版工坊)
        if mo_info.id and mo_info.id in workshop_id_map:
            return workshop_id_map[mo_info.id]

        # 优先级 3: Local Path (新版本地)
        if mo_info.source_path and mo_info.source_path in local_path_map:
            return local_path_map[mo_info.source_path]

        return None

    def _determine_mod_id(
        self, mo_info: MoModInfo, source_info: SourceModInfo | None, id_gen: IdGenerator
    ) -> str:
        """确定 Mod 的最终 ID。如果是旧版或本地 Mod，可能需要生成新 ID"""

        # 情况 A: Legacy Mod
        if mo_info.legacy_id:
            if mo_info.legacy_isworkshop:
                return mo_info.legacy_id  # 工坊 Legacy 使用原 ID
            else:
                return id_gen.next()  # 本地 Legacy 分配新数字 ID

        # 情况 B: 现有 ID (工坊 ID)
        if mo_info.id:
            return mo_info.id

        # 情况 C: 无 ID (本地 Mod)
        return id_gen.next()

    def _update_mo_status(self, mo_info: MoModInfo, source_info: SourceModInfo | None):
        """原地更新 mo_info 的状态和时间戳"""
        if mo_info.sync_status == SyncStatus.SYNCFAILED:
            return

        # 默认设为 SYNCED，后续根据条件降级
        mo_info.sync_status = SyncStatus.SYNCED

        # 逻辑 1: Legacy Mod 总是 OUTDATED
        if mo_info.legacy_id:
            mo_info.sync_status = SyncStatus.OUTDATED
            # 特殊处理：如果是工坊 Legacy，且 manifest 匹配，更新时间戳
            if (
                mo_info.legacy_isworkshop
                and source_info
                and mo_info.legacy_manifest == source_info.manifest
            ):
                mo_info.timeupdated = source_info.timeupdated
            return

        if not source_info:
            # 如果找不到源，可能需要设为 SYNCED
            return

        # 逻辑 2: 检查更新 (时间戳比较)
        if (
            source_info.timeupdated
            and mo_info.timeupdated
            and source_info.timeupdated > mo_info.timeupdated
        ):
            mo_info.sync_status = SyncStatus.UPDATEABLE

    def _create_new_sync_info(
        self, mod_id: str, source_info: SourceModInfo, is_workshop: bool
    ) -> ModSyncInfo2:
        """为未管理的源 Mod 创建新的 SyncInfo"""
        safe_name = re.sub(
            r'[\\\/:*?"<>|]', "_", source_info.name or DEFAULT_MOD_NAME
        ).strip(" .")
        safe_name = "".join(ch for ch in safe_name if unicodedata.category(ch) != "Cc")

        mo_path = self.mods_root / safe_name

        mo_info = MoModInfo(
            id=mod_id if is_workshop else None,  # 本地mod在mo_info里不存id，存None
            name=safe_name,
            icon=source_info.icon,
            path=mo_path,
            description=source_info.description,
            source_path=source_info.path,
            timeupdated=source_info.timeupdated,
            sync_status=SyncStatus.SYNCABLE,
            isworkshop=is_workshop,
            # Legacy 字段置空
            legacy_id=None,
            legacy_icon=None,
            legacy_manifest=None,
            legacy_isworkshop=None,
        )

        return ModSyncInfo2(id=mod_id, mo_info=mo_info, source_info=source_info)

    def _get_xml_data(self, xml_path: Path) -> tuple[str, str]:
        data = parse_project_xml(xml_path)
        return data.title, data.description
