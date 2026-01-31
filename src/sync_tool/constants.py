from dataclasses import dataclass
from enum import Enum, auto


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
    width_type: WidthType = WidthType.STRETCH  # "fixed" or "stretch"
    default_width: int = 100
    min_width: int = 60
    weight: float = 1.0


COLUMNS = [
    ColumnDefinition("id", "ID", ColumnType.TEXT, WidthType.FIXED, 90),
    ColumnDefinition("icon1", "源图标", ColumnType.ICON, WidthType.FIXED, 140),
    ColumnDefinition("name1", "源名称", ColumnType.TEXT, WidthType.STRETCH),
    ColumnDefinition(
        "describe1", "源描述", ColumnType.TEXT, WidthType.STRETCH, weight=1.25
    ),
    ColumnDefinition(
        "path1", "源路径", ColumnType.PATH, WidthType.STRETCH, weight=1.67
    ),
    ColumnDefinition("action", "操作", ColumnType.ACTION, WidthType.FIXED, 95),
    ColumnDefinition("icon2", "目标图标", ColumnType.ICON, WidthType.FIXED, 140),
    ColumnDefinition("name2", "目标名称", ColumnType.TEXT, WidthType.STRETCH),
    ColumnDefinition(
        "describe2", "目标描述", ColumnType.TEXT, WidthType.STRETCH, weight=1.25
    ),
    ColumnDefinition(
        "path2", "目标路径", ColumnType.PATH, WidthType.STRETCH, weight=1.67
    ),
]
