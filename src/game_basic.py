from pathlib import Path

import mobase
from PyQt6.QtCore import QDir, QFileInfo, QStandardPaths
from PyQt6.QtGui import QIcon

from .save import DarkestDungeonSaveGame
from .utils.logger import logger
from .utils.steam_utils import find_steam_path


class DarkestDungeonGameBasic(mobase.IPluginGame):
    steam_games: dict[str, Path]
    gog_games: dict[str, Path]
    _organizer: mobase.IOrganizer

    Name = "DarkestDungeon"
    Author = "LIC"
    Description = "Darkest Dungeon Mod Organizer Plugin"
    Version = "1.0.0"
    GameName = "Darkest Dungeon"
    GameShortName = "darkestdungeon"
    GameNexusName = "darkestdungeon"
    GameNexusId = 804
    GameSteamId = "262060"
    GameGogId = "1719198803"
    GameSupportURL = (
        r"https://github.com/ModOrganizer2/modorganizer-basic_games/wiki/"
        "Game:-Darkest-Dungeon"
    )

    @staticmethod
    def setup():
        from .utils.gog_utils import find_games as find_gog_games
        from .utils.steam_utils import find_games as find_steam_games

        DarkestDungeonGameBasic.steam_games = find_steam_games()
        DarkestDungeonGameBasic.gog_games = find_gog_games()

    def is_steam(self) -> bool:
        return self.GameSteamId in self.steam_games

    def __init__(self):
        super().__init__()

    def name(self) -> str:
        return self.Name

    def author(self) -> str:
        return self.Author

    def description(self) -> str:
        return self.Description

    def version(self) -> mobase.VersionInfo:
        return mobase.VersionInfo(self.Version)

    def isActive(self) -> bool:
        if not self._organizer.managedGame():
            return False
        return self.name() == self._organizer.managedGame().name()

    def settings(self) -> list[mobase.PluginSetting]:
        # 目前还不使用这个
        return [mobase.PluginSetting("enable_logging", "Enable detailed logging", True)]

    def gameName(self) -> str:
        return self.GameName

    def gameShortName(self) -> str:
        return self.GameShortName

    def gameIcon(self) -> QIcon:
        return mobase.getIconForExecutable(
            self.gameDirectory().absoluteFilePath(self.binaryName())
        )

    def validShortNames(self) -> list[str]:
        return [self.GameShortName]

    def gameNexusName(self) -> str:
        return self.GameNexusName

    def nexusModOrganizerID(self) -> int:
        return 0

    def nexusGameID(self) -> int:
        return self.GameNexusId

    def getSupportURL(self) -> str:
        return self.GameSupportURL

    def binaryName(self: mobase.IPluginGame) -> str:
        possible_paths = [
            "_windows/win64/Darkest.exe",
            "_windows/Darkest.exe",
        ]
        for path in possible_paths:
            full_path = self.gameDirectory().absoluteFilePath(path)
            if Path(full_path).exists():
                return path
        logger.error(
            f"Binary file not found in any of the expected paths: {possible_paths}"
        )
        return possible_paths[0]

    def executables(self) -> list[mobase.ExecutableInfo]:
        game_name = self.gameName()
        game_dir = self.gameDirectory()
        return [
            mobase
            .ExecutableInfo(
                f"{game_name} Steam x64",
                QFileInfo(game_dir, "_windows/win64/Darkest.exe"),
            )
            .withWorkingDirectory(game_dir)
            .withArgument("-skipvalidation"),
            mobase
            .ExecutableInfo(
                f"{game_name} x64",
                QFileInfo(game_dir, "_windowsnosteam/win64/Darkest.exe"),
            )
            .withWorkingDirectory(game_dir)
            .withArgument("-skipvalidation"),
            mobase
            .ExecutableInfo(
                f"{game_name} Steam x32",
                QFileInfo(game_dir, "_windows/win32/Darkest.exe"),
            )
            .withWorkingDirectory(game_dir)
            .withArgument("-skipvalidation"),
            mobase
            .ExecutableInfo(
                f"{game_name} x32",
                QFileInfo(game_dir, "_windowsnosteam/win32/Darkest.exe"),
            )
            .withWorkingDirectory(game_dir)
            .withArgument("-skipvalidation"),
        ]

    def getLauncherName(self) -> str:
        return ""

    def isInstalled(self) -> bool:
        return bool(self._gamePath)

    def setGameVariant(self, variant: str) -> None:
        pass

    def dataDirectory(self: mobase.IPluginGame) -> QDir:
        data_dir = self.gameDirectory().absoluteFilePath("mods/!!MOD")
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        return QDir(data_dir)

    def detectGame(self):
        if self.GameSteamId in self.steam_games:
            self.setGamePath(self.steam_games[self.GameSteamId])
        if self.GameGogId in self.gog_games:
            self.setGamePath(self.gog_games[self.GameGogId])
        return

    def documentsDirectory(self) -> QDir:
        return QDir("")

    def executableForcedLoads(self) -> list[mobase.ExecutableForcedLoadSetting]:
        return []

    def gameDirectory(self) -> QDir:
        return QDir(self._gamePath)

    @staticmethod
    def getCloudSaveDirectory() -> str | None:
        steamPath = find_steam_path()
        if steamPath is None:
            return None

        userData = steamPath.joinpath("userdata")
        for child in userData.iterdir():
            name = child.name
            try:
                userID = int(name)
            except ValueError:
                userID = -1
            if userID == -1:
                continue
            cloudSaves = child.joinpath("262060", "remote")
            if cloudSaves.exists() and cloudSaves.is_dir():
                return str(cloudSaves)
        return None

    def savesDirectory(self) -> QDir:
        if self.is_steam() and (save_dir := self.getCloudSaveDirectory()):
            pass
        else:
            save_dir = f"{QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)}/Darkest"

        return QDir(save_dir)

    def listSaves(self, folder: QDir) -> list[mobase.ISaveGame]:
        folder = self.savesDirectory()
        profiles: list[Path] = list(
            Path(folder.absolutePath()).glob("profile_[0-8]/persist.game.json")
        )
        # profile_9 是对战模式存档
        return [DarkestDungeonSaveGame(path) for path in profiles]

    def looksValid(self, directory: QDir):
        return directory.exists(self.binaryName())

    def initializeProfile(
        self, directory: QDir, settings: mobase.ProfileSetting
    ) -> None:
        return

    def gameVersion(self) -> str:
        return mobase.getFileVersion(
            self.gameDirectory().absoluteFilePath(self.binaryName())
        )

    def setGamePath(self, path: str | Path) -> None:
        self._gamePath = str(path)

    def _register_feature(self, feature: mobase.GameFeature) -> bool:
        return self._organizer.gameFeatures().registerFeature(self, feature, 0, True)
