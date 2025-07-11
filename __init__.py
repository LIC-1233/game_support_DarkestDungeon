import mobase

from .src.DarkestDungeonGame import DarkestDungeonGame


def createPlugins():
    game_plugins: list[mobase.IPluginGame] = [DarkestDungeonGame()]
    return game_plugins
