"""纯后台扫描:ScanContext(纯数据)→ list[ModSyncInfo2]。

不 import mobase,不触碰任何 Qt UI(见 docs/mobase_threading_manual.md 模式 A)。
Steam 工坊数据已由 gateway.snapshot() 采集进 context,这里不再重复扫 Steam。
"""

import os
import time
from pathlib import Path

from ..utils.dd_xml_parse import parse_project_xml
from ..utils.file_utils import get_local_mod_last_mtime
from ..utils.logger import logger
from .constants import (
    LEGACY_ICON_PATTERN,
    LEGACY_MANIFEST_PATTERN,
    LEGACY_XML_PATTERN,
)
from .data import (
    ModSyncInfo2,
    MoModInfo,
    ScanContext,
    SourceModInfo,
    SyncStatus,
    sanitize_mod_name,
)


class IdGenerator:
    """辅助类:用于管理并生成唯一的数字 ID"""

    def __init__(self, existing_ids: set[int]):
        self.existing_ids = existing_ids
        self.current = 0

    def next(self) -> str:
        while self.current in self.existing_ids:
            self.current += 1
        self.existing_ids.add(self.current)
        return str(self.current)


def scan(context: ScanContext) -> list[ModSyncInfo2]:
    mo_data = _scan_mo_mods(context.mo_mods)
    local_data = _scan_local_mods(context.local_mods_path)
    workshop_data = _scan_workshop_mods(context.workshop_path, context.workshop_items)
    return _finalize_sync_status(mo_data, local_data, workshop_data, context.mods_root)


def _scan_mo_mods(
    mo_mods: list[tuple[MoModInfo, Path]],
) -> list[MoModInfo]:
    result: list[MoModInfo] = []

    for mo_mod_info, mod_path in mo_mods:
        # legacy 信息(v1 旧结构)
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
                    f"无法识别旧版 Mod {mo_mod_info.name} 的 manifest 文件名格式: "
                    f"{legacy_manifest_file_name}"
                )
            if legacy_id != legacy_manifest_file_name[1:-9]:
                logger.warning(
                    f"旧版 Mod {mo_mod_info.name} 的 xml 和 manifest 文件 ID 不匹配: "
                    f"{legacy_id} vs {legacy_manifest_file_name[1:-9]}"
                )
            legacy_manifest = legacy_manifest_file.read_text(encoding="utf-8")
            if not mo_mod_info.timeupdated:
                mo_mod_info.timeupdated = get_local_mod_last_mtime(mod_path)

        if legacy_icon_files:
            legacy_icon = legacy_icon_files[0]

        # 非legacy 信息(新结构,.mohidden)
        mod_icon_path = mod_path / "preview_icon.png.mohidden"
        mod_xml_path = mod_path / "project.xml.mohidden"

        mod_description = None
        mod_icon = mod_icon_path if mod_icon_path.exists() else None
        mod_xml = mod_xml_path if mod_xml_path.exists() else None

        if mod_xml and mod_xml.exists():
            _, mod_description = _get_xml_data(mod_xml)

        mo_mod_info.icon = mod_icon or legacy_icon
        mo_mod_info.description = mod_description
        mo_mod_info.legacy_id = legacy_id
        mo_mod_info.legacy_icon = legacy_icon
        mo_mod_info.legacy_manifest = legacy_manifest
        mo_mod_info.legacy_isworkshop = legacy_isworkshop

        result.append(mo_mod_info)
    return result


def _scan_local_mods(local_mods_path: Path | None) -> list[SourceModInfo]:
    local_mods: list[SourceModInfo] = []
    if not local_mods_path or not local_mods_path.exists():
        return local_mods

    with os.scandir(local_mods_path) as it:
        for entry in it:
            if not entry.is_dir() or entry.name == "!!MOD":
                continue

            xml_path = Path(entry.path) / "project.xml"
            if not xml_path.exists():
                continue

            mod_path = Path(entry.path).resolve()
            mod_name, describe = _get_xml_data(xml_path)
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


def _scan_workshop_mods(
    workshop_path: Path | None,
    workshop_items: dict[str, dict[str, str]],
) -> list[SourceModInfo]:
    workshop_mods: list[SourceModInfo] = []
    if not workshop_path or not workshop_path.exists():
        return workshop_mods

    for workshop_id, workshop_item in workshop_items.items():
        mod_path = workshop_path / workshop_id
        xml_path = mod_path / "project.xml"
        if not xml_path.exists():
            continue
        mod_name, describe = _get_xml_data(xml_path)
        icon_path = mod_path / "preview_icon.png"
        mod_icon = icon_path if icon_path.exists() else None
        timeupdated = int(workshop_item["timeupdated"])
        manifest = workshop_item["manifest"]

        workshop_mods.append(
            SourceModInfo(
                id=workshop_id,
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
    mo2_data: list[MoModInfo],
    local_data: list[SourceModInfo],
    workshop_data: list[SourceModInfo],
    mods_root: Path,
) -> list[ModSyncInfo2]:
    """最终确定同步状态"""
    mod_sync_info_map: list[ModSyncInfo2] = []

    # 建立快速查找索引
    local_path_map = {m.path: m for m in local_data if m.path}
    local_legacy_id_map = {m.legacy_id: m for m in local_data if m.legacy_id}
    workshop_id_map = {m.id: m for m in workshop_data if m.id}
    # 追踪已使用的资源,用于后续找出“新增/未管理”的 Mod
    used_local_paths: set[Path] = set()
    used_workshop_ids: set[str] = set()

    # 预先计算已占用的 ID 集合(含本地 mod 持久化的 local_id,避免重号)
    existing_ids = set()
    for m in mo2_data:
        for v in (m.id, m.local_id):
            if v and v.isdigit():
                existing_ids.add(int(v))
    for m in workshop_data:
        if m.id and m.id.isdigit():
            existing_ids.add(int(m.id))
    id_gen = IdGenerator(existing_ids)

    # 1. 处理已存在的 MO2 Mods
    for mo_info in mo2_data:
        # 尝试找到对应的源 Mod (Local 或 Workshop)
        source_info = _find_source_for_mo_mod(
            mo_info, local_path_map, local_legacy_id_map, workshop_id_map
        )

        _update_mo_status(mo_info, source_info)
        final_id = _determine_mod_id(mo_info, id_gen)

        # 如果完全没有源信息且找不到源,跳过
        if not source_info and not _has_basic_info(mo_info):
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
            _create_new_sync_info(
                new_id, source, is_workshop=False, mods_root=mods_root
            )
        )

    # 3. 处理新增/未管理的工坊 Mods
    unused_workshop_mods = [m for m in workshop_data if m.id not in used_workshop_ids]
    for source in unused_workshop_mods:
        if not source.id:
            continue
        mod_sync_info_map.append(
            _create_new_sync_info(
                source.id, source, is_workshop=True, mods_root=mods_root
            )
        )

    return mod_sync_info_map


def _has_basic_info(mo_info: MoModInfo) -> bool:
    return bool(mo_info.id or mo_info.legacy_id or mo_info.source_path)


def _find_source_for_mo_mod(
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
        return workshop_id_map.get(mo_info.id)

    # 优先级 3: Local Path (新版本地)
    if mo_info.source_path and mo_info.source_path in local_path_map:
        return local_path_map.get(mo_info.source_path)

    return None


def _determine_mod_id(mo_info: MoModInfo, id_gen: IdGenerator) -> str:
    """确定 Mod 的最终 ID。本地 Mod 优先复用持久化的 local_id"""

    # 情况 A: Legacy Mod
    if mo_info.legacy_id:
        if mo_info.legacy_isworkshop:
            return mo_info.legacy_id  # 工坊 Legacy 使用原 ID
        else:
            return mo_info.local_id or id_gen.next()  # 本地 Legacy 复用或分配数字 ID

    # 情况 B: 现有 ID (工坊 ID)
    if mo_info.id:
        return mo_info.id

    # 情况 C: 本地 Mod,复用持久化 ID 或分配新数字 ID
    return mo_info.local_id or id_gen.next()


def _update_mo_status(mo_info: MoModInfo, source_info: SourceModInfo | None):
    """原地更新 mo_info 的状态和时间戳(对象此时为后台线程独占)"""
    if mo_info.sync_status == SyncStatus.SYNCFAILED:
        return  # 失败状态粘滞,不被重扫描覆盖

    # 默认设为 SYNCED,后续根据条件降级
    mo_info.sync_status = SyncStatus.SYNCED

    # 逻辑 1: Legacy Mod 总是 OUTDATED
    if mo_info.legacy_id:
        mo_info.sync_status = SyncStatus.OUTDATED
        # 特殊处理:如果是工坊 Legacy,且 manifest 匹配,更新时间戳
        if (
            mo_info.legacy_isworkshop
            and source_info
            and mo_info.legacy_manifest == source_info.manifest
        ):
            mo_info.timeupdated = source_info.timeupdated
        return

    if not source_info:
        # 如果找不到源,保持 SYNCED
        return

    # 逻辑 2: 检查更新 (时间戳比较)
    if (
        source_info.timeupdated
        and mo_info.timeupdated
        and source_info.timeupdated > mo_info.timeupdated
    ):
        mo_info.sync_status = SyncStatus.UPDATEABLE


def _create_new_sync_info(
    mod_id: str,
    source_info: SourceModInfo,
    is_workshop: bool,
    mods_root: Path,
) -> ModSyncInfo2:
    """为未管理的源 Mod 创建新的 SyncInfo"""
    safe_name = sanitize_mod_name(source_info.name)

    mo_info = MoModInfo(
        id=mod_id if is_workshop else None,  # 本地mod在mo_info里不存id,存None
        # 本地 mod 的临时数字 ID(首次同步时持久化)
        local_id=None if is_workshop else mod_id,
        name=safe_name,
        icon=source_info.icon,
        path=mods_root / safe_name,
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


def _get_xml_data(xml_path: Path) -> tuple[str, str]:
    data = parse_project_xml(xml_path)
    return data.title, data.description
