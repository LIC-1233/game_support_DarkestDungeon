from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, Callable

from .data_types import ModSyncInfo2

# Placeholder tokens
TOKEN_WORKSHOP = "%WORKSHOP%"
TOKEN_LOCAL = "%LOCAL%"

# Legacy patterns
LEGACY_XML_PATTERN = "project_file/*.xml"
LEGACY_MANIFEST_PATTERN = "project_file/*.manifest"
LEGACY_ICON_PATTERN = "preview_file/*.png"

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
    value_getter: Callable[[ModSyncInfo2], Any]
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
