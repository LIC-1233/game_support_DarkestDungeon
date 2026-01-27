from pathlib import Path

from .utils.json_merger import mergeFile_regex_data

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

REORDER_FILES = [
    "campaign/town/provision/*layout.darkest",
    "inventory/*inventory.system_configs.darkest",
    "effects/*.effects.darkest",
    "localization/*.loc2",
]
