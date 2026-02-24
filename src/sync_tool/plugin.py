from pathlib import Path

import mobase
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon

from ..config import (
    ASSETS_PATH,
)
from ..game import DarkestDungeonGame
from ..utils.instance_manager import Registry, managed
from ..utils.logger import logger
from .constants import PLUGIN_NAME
from .logic import SyncManager
from .ui import SyncUI


@managed
class DarkestDungeonModSyncTool(mobase.IPluginTool):
    def __init__(self):
        super().__init__()
        self._widget = None

    def init(self, organizer):
        self._organizer = organizer
        self._manager = SyncManager(organizer, self.get_game_path())
        if self._widget is None:
            self._widget = SyncUI(self._organizer, self._manager)
        logger.info("Darkest Dungeon Mod Sync Tool initialized")
        return True

    def name(self):
        return PLUGIN_NAME

    def author(self):
        return "LIC"

    def description(self):
        return "A Mod Sync tool for Darkest Dungeon"

    def icon(self):
        # 简单防御，防止icon文件不存在导致崩溃
        icon_p = ASSETS_PATH / "sync_tool_icon.png"
        if icon_p.exists():
            return QIcon(str(icon_p.absolute()))
        return QIcon()

    def version(self):
        return mobase.VersionInfo(1, 0, 0, 0)

    def isActive(self):
        return True

    def settings(self):
        return [
            mobase.PluginSetting(
                "auto_sync_enabled", "Enable mod auto synchronization feature", False
            ),
            mobase.PluginSetting(
                "auto_update_enabled", "Enable mod auto update feature", False
            ),
        ]

    def displayName(self):
        return "DD Mod Sync Tool"

    def tooltip(self):
        return "Darkest Dungeon Mod Sync Tool"

    def display(self):
        if self._widget is None:
            self._widget = SyncUI(self._organizer, self._manager, self._parentWidget())
        self._widget.refresh_data()
        self._widget.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._widget.show()
        self._widget.raise_()
        self._widget.activateWindow()

    def get_game_path(self) -> Path:
        game = Registry.get(DarkestDungeonGame)
        return Path(game.gameDirectory().absolutePath())
