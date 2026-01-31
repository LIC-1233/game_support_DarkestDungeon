import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import mobase

from ..game_basic import DarkestDungeonGameBasic
from ..utils.logger import logger
from ..utils.steam_utils import find_workshop_data, find_workshop_path
from .data_types import ModSyncInfo, ModXmlData, SyncStatus


class SyncManager:
    def __init__(self, organizer: mobase.IOrganizer, plugin_name: str, game_path: Path):
        self._organizer = organizer
        self.plugin_name = plugin_name
        self.game_path = game_path

    def scan_all_mods(self) -> list[ModSyncInfo]:
        mod_status_map: dict[str, ModSyncInfo] = {}
        mod_status_map = self.get_mo_mods(mod_status_map)
        mod_status_map = self.get_workshop_mods(mod_status_map)
        mod_status_map = self.get_local_mods(mod_status_map)
        mod_status_map = self.refine_status(mod_status_map)
        return [i for i in mod_status_map.values()]

    def get_mo_mods(
        self, mod_status_map: dict[str, ModSyncInfo]
    ) -> dict[str, ModSyncInfo]:
        mod_list = self._organizer.modList()
        for mod_name in mod_list.allMods():
            if mod_name == "Overwrite":
                continue
            mod = mod_list.getMod(mod_name)
            mod_path = Path(mod.absolutePath())
            mod_icon_path = mod_path / "preview_icon.png.mohidden"
            mod_xml_path = mod_path / "project.xml.mohidden"

            mod_id = str(mod.pluginSetting(self.plugin_name, "id"))
            mod_timeupdated = str(mod.pluginSetting(self.plugin_name, "timeupdated"))
            _, mod_describe = self._get_xml_data(mod_xml_path)
            mod_isworkshop = mod.pluginSetting(self.plugin_name, "isworkshop")
            mod_icon = None
            if mod_icon_path.exists():
                mod_icon = mod_icon_path

            if mod_id in mod_status_map:
                status = mod_status_map[mod_id]
            else:
                status = ModSyncInfo(id=mod_id)
                mod_status_map[mod_id] = status

            status.update(
                icon2=mod_icon,
                name2=mod_name,
                describe2=mod_describe,
                path2=mod_path,
                timeupdated2=mod_timeupdated,
                isworkshop=mod_isworkshop,
            )
            logger.debug(f"mod_isworkshop: {mod_isworkshop}")
            if mod_isworkshop is False or mod_isworkshop == "false":
                source_path = mod.pluginSetting(self.plugin_name, "source_path")
                logger.debug(f"source_path: {source_path}")
                if source_path:
                    assert type(source_path) is str
                    status.path1 = self.game_path / "mods" / source_path
                    logger.debug(f"add mo: {status.path1}")
        logger.debug(f"get {len(mod_status_map)} mo managed mods")
        return mod_status_map

    def get_local_mods(
        self, mod_status_map: dict[str, ModSyncInfo]
    ) -> dict[str, ModSyncInfo]:
        mods_path = self.game_path / "mods"
        if not mods_path.exists():
            return mod_status_map

        # 预先计算已占用的 ID 集合 ---
        existing_ids = set()
        for m in mod_status_map.values():
            if m.id and m.id.isdigit():
                existing_ids.add(int(m.id))

        next_id = 0  # 游标

        path_status = {mod.path1: mod for mod in mod_status_map.values() if mod.path1}
        # 使用 scandir 迭代器
        with os.scandir(mods_path) as it:
            for entry in it:
                if not entry.is_dir() or entry.name == "!!MOD":
                    continue

                # 转换为 Path 对象前先判断关键文件是否存在（减少对象创建开销）
                xml_path = Path(entry.path) / "project.xml"
                if not xml_path.exists():
                    continue

                mod_dir = Path(entry.path).resolve()

                if mod_dir in path_status:
                    status = path_status[mod_dir]
                else:
                    # --- 优化点：快速查找下一个可用 ID ---
                    while next_id in existing_ids:
                        next_id += 1

                    new_id_str = str(next_id)
                    existing_ids.add(next_id)  # 标记为已用

                    status = ModSyncInfo(id=new_id_str, path1=mod_dir)
                    mod_status_map[new_id_str] = status

                status.path1 = mod_dir
                status.timeupdated1 = self.get_last_mtime(mod_dir)
                status.name1, status.describe1 = self._get_xml_data(xml_path)
                mod_icon_path = mod_dir / "preview_icon.png"
                if mod_icon_path.exists():
                    status.icon1 = mod_icon_path
        logger.debug(f"get {len(mod_status_map)} local mods")
        return mod_status_map

    def get_workshop_mods(
        self, mod_status_map: dict[str, ModSyncInfo]
    ) -> dict[str, ModSyncInfo]:
        workshop_rawdata = find_workshop_data(DarkestDungeonGameBasic.GameSteamId)
        workshop_path = find_workshop_path().get(DarkestDungeonGameBasic.GameSteamId)
        if not workshop_rawdata or not workshop_path:
            return mod_status_map
        workshop_path = workshop_path.resolve()
        workshop_data: dict[str, dict[str, str]] = workshop_rawdata["AppWorkshop"][
            "WorkshopItemsInstalled"
        ]
        for workshop_id, workshop_item in workshop_data.items():
            if workshop_id in mod_status_map:
                status = mod_status_map[workshop_id]
            else:
                status = ModSyncInfo(workshop_id)
                mod_status_map[workshop_id] = status
                status.isworkshop = True
            workshop_mod_path = workshop_path / workshop_id
            workshop_mod_path_icon = workshop_mod_path / "preview_icon.png"
            workshop_mod_path_xml = workshop_mod_path / "project.xml"
            status.timeupdated1 = int(workshop_item["timeupdated"])
            status.path1 = workshop_mod_path
            if workshop_mod_path_icon.exists():
                status.icon1 = workshop_mod_path_icon
            if workshop_mod_path_xml.exists():
                status.name1, status.describe1 = self._get_xml_data(
                    workshop_mod_path_xml
                )
        logger.debug(f"get {len(mod_status_map)} workshop mods")
        return mod_status_map

    def refine_status(
        self, mod_status_map: dict[str, ModSyncInfo]
    ) -> dict[str, ModSyncInfo]:
        """精炼同步状态并预设目标路径"""
        mods_root = Path(self._organizer.modsPath())

        for status in mod_status_map.values():
            # 情况 A: 只有源，没有 MO2 里的对应 Mod -> 需要同步
            if status.path2 is None and status.path1 is not None:
                status.status = SyncStatus.SYNCABLE
                # 过滤非法字符
                safe_name = re.sub(
                    r'[\\\/:*?"<>|]', "_", status.name1 or "Unnamed_Mod"
                ).strip()
                status.name2 = safe_name
                status.path2 = mods_root / safe_name
                status.describe2 = status.describe1
                status.icon2 = status.icon1

            # 情况 B: 只有 MO2 有，源头找不到了 (可能是手动移动过)
            elif status.path2 is not None and status.path1 is None:
                status.status = SyncStatus.SYNCED

            # 情况 C: 两边都有 -> 检查更新
            elif status.path2 is not None and status.path1 is not None:
                try:
                    t1 = int(status.timeupdated1 or 0)
                    t2 = int(status.timeupdated2 or 0)
                    if t1 > t2:
                        status.status = SyncStatus.UPDATEABLE
                    else:
                        status.status = SyncStatus.SYNCED
                except (ValueError, TypeError):
                    status.status = SyncStatus.SYNCED

        return mod_status_map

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

    def find_missing_number(self, nums_str: list[str]) -> int:
        """查找最小可用 ID (用于非工坊 mod)"""
        if not nums_str:
            return 0
        # 过滤非数字字符串，防止 int() 崩溃
        num_set = set()
        for x in nums_str:
            if x and x.isdigit():
                num_set.add(int(x))

        current = 0
        while current in num_set:
            current += 1
        return current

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
