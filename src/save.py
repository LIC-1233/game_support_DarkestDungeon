import json
import struct
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path
from typing import Any, ClassVar, Literal

import mobase
from PyQt6.QtCore import QDateTime, Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .config import ASSETS_PATH
from .utils.logger import logger


class DarkestDungeonSaveGame(mobase.ISaveGame):
    def getFilepath(self) -> str:
        logger.info(f"{self._filepath.as_posix()}")
        return self._filepath.as_posix()

    def getName(self) -> str:
        if self.name == "":
            self.name = self._filepath.name
        return self.name

    def getCreationTime(self):
        return QDateTime.fromSecsSinceEpoch(
            int((self._filepath / "persist.game.json").stat().st_mtime)
        )

    def getSaveGroupIdentifier(self) -> str:
        return ""

    def __init__(self, filepath: Path):
        super().__init__()
        self.name: str = ""
        self._filepath = filepath.parent
        if self.isBinary(filepath):
            self.loadBinarySaveFile(filepath)
        else:
            self.loadJSONSaveFile(filepath)

    def allFiles(self) -> list[str]:
        return [str(i) for i in self._filepath.rglob("*.json")]

    @staticmethod
    def isBinary(dataPath: Path) -> bool:
        with dataPath.open(mode="rb") as fp:
            magic: bytes = fp.read(4)
            # magic number in binary save files
            return magic == b"/x01/xb1/x00/x00" or magic == b"\x01\xb1\x00\x00"

    def loadJSONSaveFile(self, dataPath: Path):
        text = dataPath.read_text()
        content = json.loads(text)
        data = content["data"]
        self.name = str(data["estatename"])

    def loadBinarySaveFile(self, dataPath: Path):
        # see https://github.com/robojumper/DarkestDungeonSaveEditor
        with dataPath.open(mode="rb") as fp:
            # read Header

            # skip to headerLength
            fp.seek(8, 0)
            headerLength = int.from_bytes(fp.read(4), "little")
            if headerLength != 64:
                raise ValueError("Save Header Length incorrect, cant read save file")
            fp.seek(4, 1)

            # meta1Size = int.from_bytes(fp.read(4), "little")
            fp.seek(4, 1)
            # numMeta1Entries = int.from_bytes(fp.read(4), "little")
            fp.seek(4, 1)

            meta1Offset = int.from_bytes(fp.read(4), "little")
            fp.seek(16, 1)
            numMeta2Entries = int.from_bytes(fp.read(4), "little")
            meta2Offset = int.from_bytes(fp.read(4), "little")
            fp.seek(4, 1)

            # dataLength = int.from_bytes(fp.read(4), "little")
            fp.seek(4, 1)

            dataOffset = int.from_bytes(fp.read(4), "little")

            # read Meta1 Block
            fp.seek(meta1Offset, 0)
            meta1DataLength = meta2Offset - meta1Offset
            if meta1DataLength % 16 != 0:
                raise ValueError(
                    "Meta1 has wrong number of bytes: " + str(meta1DataLength)
                )

            # read Meta2 Block
            fp.seek(meta2Offset, 0)
            meta2DataLength = dataOffset - meta2Offset
            if meta2DataLength % 12 != 0:
                raise ValueError(
                    "Meta2 has wrong number of bytes: " + str(meta2DataLength)
                )
            meta2list: list[tuple[int, int, int]] = []
            for _ in range(numMeta2Entries):
                entryHash = int.from_bytes(fp.read(4), "little")
                offset = int.from_bytes(fp.read(4), "little")
                fieldInfo = int.from_bytes(fp.read(4), "little")
                meta2list.append((entryHash, offset, fieldInfo))

            # read Data
            fp.seek(dataOffset, 0)
            for x in range(numMeta2Entries):
                meta2Entry = meta2list[x]
                fp.seek(dataOffset + meta2Entry[1], 0)
                nameLength = (meta2Entry[2] & 0b11111111100) >> 2
                # null terminated string
                nameBytes = fp.read(nameLength - 1)
                fp.seek(1, 1)
                name = bytes.decode(nameBytes, "utf-8")
                if name != "estatename":
                    continue
                valueLength = int.from_bytes(fp.read(4), "little")
                valueBytes = fp.read(valueLength - 1)
                value = bytes.decode(valueBytes, "utf-8")
                self.name = value
                break


class DarkestDungeonSaveGameInfoWidget(mobase.ISaveGameInfoWidget):
    GAME_MODE: ClassVar[dict[str, str]] = {
        "base": "极暗",
        "radiant": "光耀",
        "new_game_plus": "狱火",
        "bloodmoon": "血月",
    }

    def __init__(self, parent: QWidget, game: mobase.IPluginGame):
        super().__init__(parent)
        asset_path = ASSETS_PATH
        self._Vlayout = QVBoxLayout()
        self._save_name = QLabel()
        self._game_mode = QLabel()
        self._date_time = QLabel()
        self._isin_raid = QLabel()
        self._total_week = QLabel()
        self._estate_icon_pos = {
            "gold": asset_path / "currency.gold.icon.png",
            "bust": asset_path / "currency.bust.icon.png",
            "portrait": asset_path / "currency.portrait.icon.png",
            "deed": asset_path / "currency.deed.icon.png",
            "crest": asset_path / "currency.crest.icon.png",
            "shard": asset_path / "currency.shard.icon.png",
            "memory": asset_path / "currency.memory.icon.png",
            "blueprint": asset_path / "currency.blueprint.icon.png",
        }
        self._estate = {i: QLabel() for i in self._estate_icon_pos}
        first_H = QHBoxLayout()
        second_H = QHBoxLayout()
        third_H = QHBoxLayout()
        fourth_H = QHBoxLayout()
        first_H.addWidget(QLabel("存档:"))
        first_H.addWidget(self._save_name)
        second_H.addWidget(QLabel("难度:"))
        second_H.addWidget(self._game_mode)
        second_H.addWidget(QLabel("当前在:"))
        second_H.addWidget(self._isin_raid)
        third_H.addWidget(QLabel("最后游玩时间:"))
        third_H.addWidget(self._date_time)
        for k, v in self._estate.items():
            if self._estate_icon_pos[k].exists():
                label = QLabel()
                pixmap = QPixmap(str(self._estate_icon_pos[k]))
                pixmap.scaledToWidth(10)
                label.setPixmap(pixmap)
                fourth_H.addWidget(label)
                fourth_H.addWidget(v)
            else:
                logger.error(f"{self._estate_icon_pos[k]} no exist")
        first_H.addStretch()
        second_H.addStretch()
        third_H.addStretch()
        fourth_H.addStretch()
        self._Vlayout.addLayout(first_H)
        self._Vlayout.addLayout(second_H)
        self._Vlayout.addLayout(third_H)
        self._Vlayout.addLayout(fourth_H)
        self.setLayout(self._Vlayout)

    def setSave(self, save: mobase.ISaveGame):
        self._save_name.clear()
        self._game_mode.clear()
        self._date_time.clear()
        self._isin_raid.clear()
        for v in self._estate.values():
            v.clear()
        save_path = Path(save.getFilepath())
        game_data = persist.persist_parser(save_path / "persist.game.json")
        estate_data = persist.persist_parser(save_path / "persist.estate.json")
        if game_data and estate_data:
            self.hide()

            self._save_name.setText(f"{game_data['base_root']['estatename']}")

            if game_data["base_root"]["game_mode"] in self.GAME_MODE:
                self._game_mode.setText(
                    f"{self.GAME_MODE[game_data['base_root']['game_mode']]}"
                )
            else:
                self._game_mode.setText(f"{game_data['base_root']['game_mode']}")

            self._date_time.setText(f"{game_data['base_root']['date_time']}")

            self._isin_raid.setText(
                "地牢" if game_data["base_root"]["inraid"] else "小镇"
            )

            for v in estate_data["base_root"]["wallet"].values():
                if v["type"] in self._estate:
                    self._estate[v["type"]].setText(f"{v['amount']:,}")

            self.setWindowFlags(
                Qt.WindowType.ToolTip | Qt.WindowType.BypassGraphicsProxyWidget
            )

            self.show()
        else:
            self.hide()


class DarkestDungeonSaveGameInfo(mobase.SaveGameInfo):
    def __init__(self, game: mobase.IPluginGame):
        super().__init__()
        self._game = game

    def getMissingAssets(
        self: "DarkestDungeonSaveGameInfo", save: mobase.ISaveGame
    ) -> dict[str, Sequence[str]]:
        return {}

    def getSaveGameWidget(
        self: "DarkestDungeonSaveGameInfo", parent: QWidget
    ) -> DarkestDungeonSaveGameInfoWidget | None:
        return DarkestDungeonSaveGameInfoWidget(parent, self._game)


class persist:
    def __init__(self, file: str | Path):
        self.file = Path(file)

    TYPE_FLOAT: ClassVar[list[str]] = [
        "current_hp",
        "m_Stress",
        "actor",
        "buff_group",
        "amount",
        "chapters",
        "percent",
        "non_rolled_additional_chances",
        "chance",
    ]

    TYPE_INTVECTOR: ClassVar[list[str]] = [
        "read_page_indexes",
        "raid_read_page_indexes",
        "raid_unread_page_indexes",  # journal.json
        "dungeons_unlocked",
        "played_video_list",  # game_knowledge.json
        "trinket_retention_ids",  # quest.json
        "last_party_guids",
        "dungeon_history",
        "buff_group_guids",  # roster.json
        "result_event_history",  # town_event.json
        "dead_hero_entries",  # town_event.json
        "additional_mash_disabled_infestation_monster_class_ids",  # campaign_mash.json
        "mash",
        "valid_additional_mash_entry_indexes",  # raid.json
        "party",
        "heroes",  # raid.json
        "skill_cooldown_keys",  # raid.json
        "skill_cooldown_values",
        "bufferedSpawningSlotsAvailable",  # raid.json
        "curioGroups",
        "curios",  # raid.json
        "curioGroups",
        "curio_table_entries",  # raid.json
        "raid_finish_quirk_monster_class_ids",  # raid.json
        "narration_audio_event_queue_tags",  # loading_screen.json
        "dispatched_events",  # tutorial.json
        "backer_heroes",
        "combat_skills",
        "backer_heroes",
        "camping_skills",
        "backer_heroes",
        "quirks",
    ]

    TYPE_STRINGVECTOR: ClassVar[list[str]] = [
        "goal_ids",  # quest.json
        "roaming_dungeon_2_ids",
        "s",  # campaign_mash.json
        "quirk_group",  # campaign_log.json
        "backgroundNames",  # raid.json
        "backgroundGroups",
        "backgrounds",  # raid.json
        "backgroundGroups",
        "background_table_entries",
    ]

    TYPE_FLOATARRAY: ClassVar[list[str]] = [
        "map",
        "bounds",
        "areas",
        "bounds",
        "areas",
        "tiles",
        "mappos",
        "areas",
        "tiles",
        "sidepos",
    ]

    TYPE_TWOINT: ClassVar[list[str]] = ["killRange"]

    @staticmethod
    def isA(type: list[str], name: str):
        return name in type

    @staticmethod
    def parseFloatArray(
        name: str, valueBytes: bytes, alignment_skip: int, aligned_size: int
    ) -> list[str] | Literal[False]:
        if persist.isA(persist.TYPE_FLOATARRAY, name):
            floats = valueBytes[alignment_skip : alignment_skip + aligned_size]
            buffer = BytesIO(floats)
            sb: list[str] = []
            while buffer.tell() < len(floats):
                f = struct.unpack_from("<f", buffer.read(4))[0]
                sb.append(str(f))
            return sb
        return False

    @staticmethod
    def parseIntVector(
        name: str, valueBytes: bytes, alignment_skip: int, aligned_size: int
    ) -> list[str] | Literal[False]:
        if persist.isA(persist.TYPE_INTVECTOR, name):
            tempArr = valueBytes[alignment_skip : alignment_skip + 4]
            arrLen = struct.unpack("<I", tempArr)[0]
            if aligned_size == (arrLen + 1) * 4:
                tempArr2 = valueBytes[
                    alignment_skip + 4 : alignment_skip + (arrLen + 1) * 4
                ]
                buffer = BytesIO(tempArr2)
                sb: list[str] = []
                for _i in range(arrLen):
                    tempInt = struct.unpack_from("<I", buffer.read(4))[0]
                    sb.append(str(tempInt))
                return sb
        return False

    @staticmethod
    def parseStringVector(
        name: str, valueBytes: bytes, alignment_skip: int, aligned_size: int
    ) -> list[str] | Literal[False]:
        if persist.isA(persist.TYPE_STRINGVECTOR, name):
            tempArr = valueBytes[alignment_skip : alignment_skip + 4]
            arrLen = int.from_bytes(tempArr, "little")
            strings = valueBytes[alignment_skip + 4 : alignment_skip + aligned_size]
            bf = BytesIO(strings)
            sb: list[str] = []
            for _i in range(arrLen):
                strlen = struct.unpack_from("<I", bf.read(4))[0]
                tempArr2 = valueBytes[
                    alignment_skip + 4 + bf.tell() : alignment_skip
                    + 4
                    + bf.tell()
                    + strlen
                    - 1
                ]
                sb.append(tempArr2.decode("utf-8"))
                bf.seek(bf.tell() + strlen)
            return sb
        return False

    @staticmethod
    def parseFloat(
        name: str, valueBytes: bytes, alignment_skip: int, aligned_size: int
    ) -> float | Literal[False]:
        if persist.isA(persist.TYPE_FLOAT, name) and aligned_size == 4:
            tempArr = valueBytes[alignment_skip : alignment_skip + 4]
            return round(struct.unpack("f", tempArr)[0], 0)
        return False

    @staticmethod
    def parseTwoInt(
        name: str, valueBytes: bytes, alignment_skip: int, aligned_size: int
    ) -> list[int] | Literal[False]:
        if persist.isA(persist.TYPE_TWOINT, name) and aligned_size == 8:
            tempArr = valueBytes[alignment_skip : alignment_skip + 8]
            return [
                int.from_bytes(tempArr[0:4], "little"),
                int.from_bytes(tempArr[4:8], "little"),
            ]
        return False

    @staticmethod
    def parse_hardcoded_type(
        name: str, valueBytes: bytes, alignment_skip: int, aligned_size: int
    ):
        return (
            persist.parseFloatArray(name, valueBytes, alignment_skip, aligned_size)
            or persist.parseIntVector(name, valueBytes, alignment_skip, aligned_size)
            or persist.parseStringVector(name, valueBytes, alignment_skip, aligned_size)
            or persist.parseFloat(name, valueBytes, alignment_skip, aligned_size)
            or persist.parseTwoInt(name, valueBytes, alignment_skip, aligned_size)
        )

    @staticmethod
    def persist_parser(file: str | Path | bytes):
        meta1nodeManager = Meta1nodeManager()
        current_node_id = 0
        if isinstance(file, bytes):
            fp = BytesIO(file)
        else:
            with open(file, "rb") as fb:
                raw_data = fb.read()
                fp = BytesIO(raw_data)
        fp.seek(8, 1)
        headerLength = int.from_bytes(fp.read(4), "little")
        if headerLength != 64:
            logger.error("Header Length is not 64: " + str(headerLength))
            return False
        fp.seek(8, 1)
        numMeta1Entries = int.from_bytes(fp.read(4), "little")
        meta1Offset = int.from_bytes(fp.read(4), "little")
        fp.seek(16, 1)
        numMeta2Entries = int.from_bytes(fp.read(4), "little")
        meta2Offset = int.from_bytes(fp.read(4), "little")
        fp.seek(8, 1)
        dataOffset = int.from_bytes(fp.read(4), "little")
        fp.seek(0, 2)
        dataLength = fp.tell()
        # print(headerLength, meta1Offset, numMeta2Entries, meta2Offset, dataOffset)

        fp.seek(meta1Offset, 0)
        meta1nodeManager.parse_raw(
            BytesIO(fp.read(numMeta1Entries * 16)), numMeta1Entries
        )
        # logger.debug(meta1nodeManager.to_dict())

        fp.seek(meta2Offset, 0)
        meta2DataLength = dataOffset - meta2Offset
        if meta2DataLength % 12 != 0:
            logger.error("Meta2 has wrong number of bytes: " + str(meta2DataLength))
            return False
        meta2list: list[tuple[int, int, int]] = []
        for _ in range(numMeta2Entries):
            entryHash = int.from_bytes(fp.read(4), "little")
            entry_relative_offset = int.from_bytes(fp.read(4), "little")
            fieldInfo = int.from_bytes(fp.read(4), "little")
            meta2list.append((entryHash, entry_relative_offset, fieldInfo))

        for x in range(numMeta2Entries):
            meta2_entry = meta2list[x]
            entry_relative_offset = meta2_entry[1]
            is_raw = meta2_entry[2] & 0b1
            name_length = (meta2_entry[2] & 0b11111111100) >> 2
            meta1_index = (meta2_entry[2] & 0b1111111111111111111100000000000) >> 11

            entry_offset = dataOffset + entry_relative_offset
            alignment_skip = (4 - (entry_offset + name_length) % 4) % 4
            entry_relative_data_offset = entry_relative_offset + name_length
            next_relative_entry_offset = (
                meta2list[x + 1][1]
                if x + 1 < len(meta2list)
                else dataLength - dataOffset
            )
            value_length = next_relative_entry_offset - entry_relative_data_offset
            aligned_size = value_length - alignment_skip

            fp.seek(entry_offset, 0)
            nameBytes = fp.read(name_length - 1)
            fp.seek(1, 1)
            fp.seek(alignment_skip, 1)
            name = bytes.decode(nameBytes, "utf-8")
            # if name == "raw_data":
            #     logger.setLevel(logging.DEBUG)
            # else:
            #     logger.setLevel(logging.INFO)

            def get_value(
                is_raw: int,
                entry_offset: int,
                name: str,
                name_length: int,
                value_length: int,
                alignment_skip: int,
                aligned_size: int,
            ) -> (
                str
                | int
                | bytes
                | list[bool]
                | list[float]
                | list[int]
                | float
                | list[str]
                | dict[str, Any]
            ):
                if is_raw:
                    return ""
                fp.seek(entry_offset + name_length, 0)
                valueBytes = fp.read(value_length)
                if name == "raw_data":
                    # logger.debug(valueBytes[alignment_skip + 4 :])
                    return persist.persist_parser(valueBytes[alignment_skip + 4 :])
                if hardcoded_value := persist.parse_hardcoded_type(
                    name, valueBytes, alignment_skip, aligned_size
                ):
                    return hardcoded_value
                if value_length == 1:
                    # logger.debug(valueBytes[0])
                    if valueBytes[0] >= 0x20 and valueBytes[0] <= 0x7E:
                        return bytes.decode(valueBytes, "utf-8")
                    else:
                        return valueBytes[0] != 0x00

                if (
                    aligned_size == 8
                    and (
                        valueBytes[alignment_skip + 0] == 0x00
                        or valueBytes[alignment_skip + 0] == 0x01
                    )
                    and (
                        valueBytes[alignment_skip + 4] == 0x00
                        or valueBytes[alignment_skip + 4] == 0x01
                    )
                ):
                    return [
                        valueBytes[alignment_skip + 0] != 0x00,
                        valueBytes[alignment_skip + 4] != 0x00,
                    ]

                if aligned_size == 4:
                    return int.from_bytes(
                        valueBytes[alignment_skip : alignment_skip + 4], "little"
                    )
                if aligned_size >= 5:
                    str_len = int.from_bytes(
                        valueBytes[alignment_skip : alignment_skip + 4], "little"
                    )
                    # logger.debug(str_len)
                    if aligned_size == str_len + 4:
                        strBytes = valueBytes[
                            alignment_skip + 4 : alignment_skip + 4 + str_len - 1
                        ]
                        try:
                            return bytes.decode(strBytes, "utf-8")
                        except UnicodeDecodeError as e:
                            logger.debug(
                                f"Failed to decode string: {strBytes}, Exception:{e}"
                            )
                try:
                    return bytes.decode(valueBytes, "utf-8")
                except UnicodeDecodeError as e:
                    logger.debug(f"Failed to decode value: {valueBytes}, Exception:{e}")
                    return valueBytes

            value = get_value(
                is_raw,
                entry_offset,
                name,
                name_length,
                value_length,
                alignment_skip,
                aligned_size,
            )

            # logger.debug(
            #     f"is_raw:{is_raw}\tnameLength:{name_length}\tmeta1_block_index:{meta1_index}\talignment:{4 - (dataOffset + meta2_entry[1] + name_length) % 4}\tvalueLength{value_length}"
            # )
            # logger.debug(f"name:{name}\tvalue:{value}")
            if is_raw:
                if node := meta1nodeManager.get_node(meta1_index):
                    node.set_key(name)
                    current_node_id = meta1_index
            else:
                if node := meta1nodeManager.get_node(current_node_id):
                    node.add_value({name: value})

        return meta1nodeManager.to_dict()


class Meta1node:
    def __init__(self, id: int):
        self.id: int = id
        self.key: str = f"{id}"
        self.value: dict[str, Any] = {}
        self.children: dict[int, Meta1node] = {}
        self.parent: Meta1node

    def set_key(self, key: str):
        self.key = key

    def add_value(self, value: dict[str, Any]):
        self.value.update(value)

    def to_dict(self) -> dict[str, Any]:
        result = self.value.copy()
        for node in self.children.values():
            result.update(node.to_dict())
        return {self.key: result}


class Meta1nodeManager:
    def __init__(self) -> None:
        self._nodes: dict[int, Meta1node] = {}

    def get_node(self, id: int) -> Meta1node | None:
        return self._nodes.get(id)

    def add_node(self, id: int):
        self._nodes[id] = Meta1node(id)
        return self._nodes[id]

    def add_child(self, parent: Meta1node, child: Meta1node):
        parent.children[child.id] = child
        child.parent = parent

    def to_dict(self) -> dict[str, Any]:
        return self._nodes[0].to_dict()

    def parse_raw(self, raw_data: BytesIO, numMeta1Entries: int):
        for x in range(numMeta1Entries):
            parent_id = int.from_bytes(raw_data.read(4), "little")
            raw_data.seek(12, 1)
            child_node = self.add_node(x)
            if parent_id in self._nodes:
                parent = self.get_node(parent_id)
                child = child_node
                if parent is not None:
                    self.add_child(parent, child)
