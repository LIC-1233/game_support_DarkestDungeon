from dataclasses import dataclass
from pathlib import Path

from .utils.json_merger import mergeFile_regex_data


@dataclass
class reorder_data:
    regex: str
    is_reorder_all: bool


VALID_DIR_NAMES = {
    "activity_log",
    "audio",
    "campaign",
    "colours",
    "curios",
    "cursors",
    "dlc",
    "dungeons",
    "effects",
    "fe_flow",
    "fonts",
    "fx",
    "game_over",
    "heroes",
    "inventory",
    "loading_screen",
    "localization",
    "loot",
    "maps",
    "modes",
    "monsters",
    "overlays",
    "panels",
    "props",
    "raid",
    "raid_result",
    "scripts",
    "scrolls",
    "shaders",
    "shared",
    "trinkets",
    "upgrades",
    "video",
}

ASSETS_PATH = Path("plugins/game_support_DarkestDungeon/assets")

STATIC_RESOURCE_FOLDER = {
    "fe_flow",
    "fonts",
    "cursors",
    "overlays",
}

SAME_TO_MERGE_JSON = [
    mergeFile_regex_data("trinkets/*entries.trinkets.json", {"id"}),
    mergeFile_regex_data("scripts/*raid_settings.json", {"key"}),
    mergeFile_regex_data("raid/ai/*monster_brains.json", {"id"}),
    mergeFile_regex_data("campaign/quest/*quest.plot_quests.json", {"id"}),
    mergeFile_regex_data("loot/*loot.json", {"id", "difficulty", "dungeon"}),
    mergeFile_regex_data("shared/quirk/*quirk_library.json", {"id"}),
    mergeFile_regex_data("shared/buffs/*buffs.json", {"id"}),
    mergeFile_regex_data("shared/quirk/*quirk_act_outs.json", {"quirk_id"}),
]

SAME_TO_MERGE_DARKEST = ["colours/*.colours.darkest"]

REORDER_FILES: list[reorder_data] = [
    reorder_data("campaign/town/provision/*layout.darkest", True),
    reorder_data("inventory/*inventory.system_configs.darkest", True),
    reorder_data("effects/*.effects.darkest", True),
    reorder_data("localization/*.loc2", True),
    reorder_data("shared/*.rules.json", True),
    reorder_data("shared/quirk/*quirk_library.json", False),
]

SYNC_TOOL_TABLE_STYLE = """
/* 表格整体 */
QTableView {
    background-color: #ffffff;
    border: 1px solid #e0e0e0;
    border-radius: 8px;
    selection-background-color: #f0f7ff; /* 选中行变为极淡的蓝色 */
    selection-color: #333333; /* 选中文字颜色 */
    font-family: 'Segoe UI', 'Microsoft YaHei', sans-serif;
    font-size: 13px;
    outline: 0; /* 去除点击时的虚线框 */
}

/* 每一项 (单元格) */
QTableView::item {
    padding: 5px;
    border-bottom: 1px solid #f0f0f0; /* 只保留极淡的下划线 */
}

QTableView::item:selected {
    background-color: #e3f2fd; /* 选中状态 */
    border-bottom: 1px solid #bbdefb;
}

/* 表头 */
QHeaderView::section {
    background-color: #fafafa;
    color: #5f6368;
    padding: 8px;
    border: none;
    border-bottom: 2px solid #eeeeee;
    font-weight: bold;
    font-size: 12px;
    text-transform: uppercase; /* 英文大写，看起来更专业 */
}

/* 滚动条美化 (可选，防止原生滚动条太丑) */
QScrollBar:vertical {
    border: none;
    background: #f1f1f1;
    width: 8px;
    margin: 0px;
}
QScrollBar::handle:vertical {
    background: #c1c1c1;
    min-height: 20px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #a8a8a8;
}
"""

SYNC_TOOL_CHECKBOX_STYLE = """
QCheckBox {
    font-size: 14px;
    color: #555;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border: 1px solid #ccc;
    border-radius: 3px;
    background: white;
}
QCheckBox::indicator:checked {
    background-color: #1976d2; /* 与按钮颜色一致 */
    border-color: #1976d2;
    image: url(:/qt-project.org/styles/commonstyle/images/standardbutton-apply-16.png); /* 这里用内置资源或者你自己画个勾 */
}
/* 由于Qt内置check图标比较麻烦，这里用纯色示意选中，或者你可以去掉image行 */
"""

SYNC_TOOL_SYNC_BUTTON_STYLE = """
QPushButton {
    background-color: #ffffff;
    color: #1976d2; /* 谷歌蓝 */
    border: 1px solid #1976d2;
    border-radius: 4px;
    font-weight: bold;
    font-size: 12px;
}
QPushButton:hover {
    background-color: #1976d2;
    color: #ffffff;
}
QPushButton:pressed {
    background-color: #1565c0;
    color: #ffffff;
}
"""

SYNC_TOOL_WINDOW_TITLE_STYLE = """
font-size: 20px;
font-weight: bold;
color: #2c3e50;
margin-bottom: 10px;
"""

SYNC_TOOL_CLOSE_BUTTON_STYLE = """
QPushButton {
    background-color: #f5f5f5;
    color: #333;
    border: 1px solid #ddd;
    border-radius: 4px;
}
QPushButton:hover {
    background-color: #e0e0e0;
}
"""
