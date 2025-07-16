import logging
import mobase

logger = logging.getLogger()
logger.setLevel(logging.DEBUG)

class DarkestDungeonModDataChecker(mobase.ModDataChecker):
    def __init__(self):
        super().__init__()
        self.validDirNames = [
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
        ]
        self.invalidFileNames = ["project.xml", "preview_icon.png", "modfiles.txt"]

    def dataLooksValid(self, filetree: mobase.IFileTree) -> mobase.ModDataChecker.CheckReturn:
        for invalid_name in self.invalidFileNames:
            if filetree.exists(invalid_name):
                return mobase.ModDataChecker.FIXABLE
            
        for entry in filetree:
            casefold_name = entry.name().casefold()
            if not entry.isDir():
                continue
            elif casefold_name in self.validDirNames:
                return mobase.ModDataChecker.VALID
            
        return mobase.ModDataChecker.INVALID

    def fix(self, filetree: mobase.IFileTree) -> mobase.IFileTree:
        for invalid_name in self.invalidFileNames:
            invalid_file=filetree.find(invalid_name)
            if type(invalid_file) is mobase.FileTreeEntry:
                filetree.move(invalid_file, f"{invalid_name}.mohidden")
        return filetree
