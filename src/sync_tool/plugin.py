import mobase
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon

from ..config import (
    ASSETS_PATH,
)
from ..utils.instance_manager import managed
from . import theme
from .constants import PLUGIN_NAME
from .controller import SyncController
from .gateway import MobaseGateway
from .ui import SyncUI


@managed
class DarkestDungeonModSyncTool(mobase.IPluginTool):
    def __init__(self):
        super().__init__()
        self._widget = None

    def init(self, organizer):
        self._organizer = organizer
        # 主题持久化:MO2 plugin settings(键需在 settings() 里注册)
        saved_theme = organizer.pluginSetting(PLUGIN_NAME, "theme")
        theme.set_theme(str(saved_theme) if saved_theme else "dark")

        self._gateway = MobaseGateway(organizer)
        self._controller = SyncController(self._gateway)
        if self._widget is None:
            self._widget = SyncUI(self._controller)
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
                "theme", "UI theme: 'dark' (Darkest Dungeon) or 'light'", "dark"
            ),
        ]

    def displayName(self):
        return "DD Mod Sync Tool"

    def tooltip(self):
        return "Darkest Dungeon Mod Sync Tool"

    def display(self):
        if self._widget is None:
            self._widget = SyncUI(self._controller, self._parentWidget())
        self._widget.refresh_data()
        self._widget.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._widget.show()
        self._widget.raise_()
        self._widget.activateWindow()
