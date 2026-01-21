from pathlib import Path

import mobase


class DarkestDungeonModDataContent(mobase.ModDataContent):
    def __init__(self, modPath: str):
        super().__init__()
        self.modPath = modPath
        self.modIdMap: dict[str, int] = {}

    def getAllContents(self) -> list[mobase.ModDataContent.Content]:
        contents: list[mobase.ModDataContent.Content] = []
        
        icon_paths = [i for i in Path(self.modPath).glob(r"*/preview_file/*.png")]
        for index in range(len(icon_paths)):
            icon = icon_paths[index]
            self.modIdMap[icon.parent.parent.name] = index + 1
            contents.append(mobase.ModDataContent.Content(index + 1, "缩略图", str(icon)))

        icon_paths = [i for i in Path(self.modPath).glob(r"*/preview_icon.png.mohidden")]
        for index in range(len(icon_paths)):
            icon = icon_paths[index]
            self.modIdMap[icon.parent.name] = index + 1
            contents.append(mobase.ModDataContent.Content(index + 1, "缩略图", str(icon)))

        return contents

    def getContentsFor(self, filetree: mobase.IFileTree) -> list[int]:
        if filetree.name() in self.modIdMap:
            return [self.modIdMap[filetree.name()]]
        return []
