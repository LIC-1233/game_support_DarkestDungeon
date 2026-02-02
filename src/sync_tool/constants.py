from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Callable

from .data_types import ModSyncInfo2, SyncStatus

# Placeholder tokens
TOKEN_WORKSHOP = "%WORKSHOP%"
TOKEN_LOCAL = "%LOCAL%"

# Filenames
FILE_PROJECT_XML = "project.xml"
FILE_PREVIEW_ICON = "preview_icon.png"
FILE_PROJECT_XML_HIDDEN = "project.xml.mohidden"
FILE_PREVIEW_ICON_HIDDEN = "preview_icon.png.mohidden"

# Special folders/files to skip
FOLDER_LOCAL_MOD_SKIP = "!!MOD"
MO2_OVERWRITE_MOD_NAME = "Overwrite"

# Plugin Setting Keys
SETTING_ID = "id"
SETTING_SOURCE_PATH = "source_path"
SETTING_TIME_UPDATED = "timeupdated"
SETTING_IS_WORKSHOP = "isworkshop"

# Workshop JSON keys
KEY_APP_WORKSHOP = "AppWorkshop"
KEY_WORKSHOP_ITEMS_INSTALLED = "WorkshopItemsInstalled"
KEY_MANIFEST = "manifest"

# Legacy patterns
LEGACY_XML_PATTERN = "project_file/*.xml"
LEGACY_MANIFEST_PATTERN = "project_file/*.manifest"
LEGACY_ICON_PATTERN = "preview_file/*.png"
PATTERN_MANIFEST = "*.manifest"

# Default values
DEFAULT_MOD_NAME = "Unnamed_Mod"


class ColumnType(Enum):
    TEXT = auto()  # 普通文本/ID
    PATH = auto()  # 路径对象
    ICON = auto()  # 图标显示
    ACTION = auto()  # 操作按钮（数据层返回空）


class WidthType(Enum):
    FIXED = auto()  # 固定宽度
    STRETCH = auto()  # 拉伸宽度


@dataclass
class ColumnDefinition:
    field: str
    header: str
    col_type: ColumnType
    value_getter: Callable[[ModSyncInfo2], str | Path | SyncStatus | None]
    width_type: WidthType = WidthType.STRETCH  # "fixed" or "stretch"
    default_width: int = 100
    min_width: int = 60
    weight: float = 1.0


COLUMNS = [
    ColumnDefinition(
        "id",
        "ID",
        ColumnType.TEXT,
        lambda m: m.id,
        WidthType.FIXED,
        90,
    ),
    ColumnDefinition(
        "status",
        "状态",
        ColumnType.TEXT,
        lambda m: m.status,
        WidthType.FIXED,
        100,
    ),
    ColumnDefinition(
        "icon1",
        "源图标",
        ColumnType.ICON,
        lambda m: m.source_info.icon if m.source_info else None,
        WidthType.FIXED,
        140,
    ),
    ColumnDefinition(
        "name1",
        "源名称",
        ColumnType.TEXT,
        lambda m: m.source_info.name if m.source_info else None,
        WidthType.STRETCH,
    ),
    ColumnDefinition(
        "path1",
        "源路径",
        ColumnType.PATH,
        lambda m: m.source_info.path if m.source_info else None,
        WidthType.STRETCH,
        weight=1.67,
    ),
    ColumnDefinition(
        "action",
        "操作",
        ColumnType.ACTION,
        lambda m: None,
        WidthType.FIXED,
        95,
    ),
    ColumnDefinition(
        "icon2",
        "目标图标",
        ColumnType.ICON,
        lambda m: m.mo_info.icon if m.mo_info else None,
        WidthType.FIXED,
        140,
    ),
    ColumnDefinition(
        "name2",
        "目标名称",
        ColumnType.TEXT,
        lambda m: m.mo_info.name if m.mo_info else None,
        WidthType.STRETCH,
    ),
    ColumnDefinition(
        "path2",
        "目标路径",
        ColumnType.PATH,
        lambda m: m.mo_info.path if m.mo_info else None,
        WidthType.STRETCH,
        weight=1.67,
    ),
]
