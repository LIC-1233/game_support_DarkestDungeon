import os
import site

site.addsitedir(os.path.join(os.path.dirname(__file__), "lib"))

import configparser
from pathlib import Path

import mobase

from .src.game import DarkestDungeonGame
from .src.sync_tool.plugin import DarkestDungeonModSyncTool
from .src.utils.logger import set_debug_level

# 读取并持久化配置文件
_config = configparser.ConfigParser()
_config_path = Path(__file__).parent / "docs" / "main.ini"
if _config_path.exists():
    _config.read(_config_path, encoding="utf-8")

    # 将配置持久化到全局变量中
    CONFIG = {section: dict(_config[section]) for section in _config.sections()}
else:
    # 如果配置文件不存在，则设置默认值
    CONFIG = {}


def createPlugins():
    # 在创建插件前根据配置设置日志级别
    debug_enabled = CONFIG.get("debug", {}).get("debug", "false").lower() == "true"
    set_debug_level(debug_enabled)

    game_plugins: list[mobase.IPlugin] = [
        DarkestDungeonGame(),
        DarkestDungeonModSyncTool(),
    ]
    return game_plugins
