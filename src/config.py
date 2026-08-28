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
