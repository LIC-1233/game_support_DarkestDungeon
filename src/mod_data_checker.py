import mobase

from .utils.logger import logger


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
        self.FixableFileNames = ["project.xml", "preview_icon.png", "modfiles.txt"]

    def dataLooksValid(
        self, filetree: mobase.IFileTree
    ) -> mobase.ModDataChecker.CheckReturn:
        logger.debug(
            f"Checking validity of mod data in filetree with {len(list(filetree))} entries in mod [{filetree.path()}]"
        )

        for fixable_name in self.FixableFileNames:
            if filetree.exists(fixable_name):
                logger.debug(f"Found fixable file '{fixable_name}', marking as FIXABLE")
                return mobase.ModDataChecker.FIXABLE

        for entry in filetree:
            casefold_name = entry.name().casefold()
            if not entry.isDir():
                continue
            elif casefold_name in self.validDirNames:
                logger.debug("All valid, marking as VALID")
                return mobase.ModDataChecker.VALID

        logger.warning(
            f"mod [{filetree.path()}] No valid directories found, marking as INVALID"
        )
        return mobase.ModDataChecker.INVALID

    def fix(self, filetree: mobase.IFileTree) -> mobase.IFileTree:
        logger.debug("Starting fix operation on mod data")

        for invalid_name in self.FixableFileNames:
            invalid_file = filetree.find(invalid_name)
            if type(invalid_file) is mobase.FileTreeEntry:
                logger.debug(
                    f"Moving invalid file '{invalid_name}' to '{invalid_name}.mohidden'"
                )
                filetree.move(invalid_file, f"{invalid_name}.mohidden")

        logger.debug("Fix operation completed")
        return filetree
