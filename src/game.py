import json
import os
import shutil
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mobase
import psutil
from charset_normalizer import from_path

from .config import (
    ASSETS_PATH,
    REORDER_FILES,
    SAME_TO_MERGE_DARKEST,
    SAME_TO_MERGE_JSON,
    STATIC_RESOURCE_FOLDER,
)
from .game_basic import DarkestDungeonGameBasic
from .mod_data_checker import DarkestDungeonModDataChecker
from .mod_data_content import DarkestDungeonModDataContent
from .save import DarkestDungeonSaveGameInfo
from .utils.instance_manager import managed
from .utils.json_merger import JsonMerger
from .utils.logger import LogTimer, logger
from .utils.trinket_rarity_merger import trinket_rarity_merge


@managed
class DarkestDungeonGame(DarkestDungeonGameBasic, mobase.IPluginFileMapper):
    overwrite_path: Path

    def __init__(self):
        super().__init__()
        mobase.IPluginFileMapper.__init__(self)

    def init(self, organizer: mobase.IOrganizer) -> bool:
        self._organizer = organizer
        self.json_merger = JsonMerger()
        self._register_feature(DarkestDungeonSaveGameInfo(self))
        self._register_feature(DarkestDungeonModDataContent(self._organizer.modsPath()))
        self._register_feature(DarkestDungeonModDataChecker())
        organizer.onAboutToRun(self.prerun_check)
        self.overwrite_path = Path(self._organizer.overwritePath())
        self.mod_path = Path(self._organizer.modsPath())
        return True

    def get_ordered_activated_mod_names(self) -> list[str]:
        mod_names = []
        for i in self._organizer.modList().allModsByProfilePriority():
            if self._organizer.modList().state(i) & mobase.ModState.ACTIVE:
                mod_names.append(i)
        return mod_names

    def prerun_check(self, file: str, location, arguments: str) -> bool:
        def is_steam_runing() -> bool:
            for pid in psutil.pids():
                try:
                    if psutil.Process(pid).name() == "steam.exe":
                        return True
                except Exception:
                    pass
            return False

        if (
            Path(file).name == "darkest.exe"
            and Path(file).parent.parent.name == "_windows"
        ):
            if not is_steam_runing():
                raise OSError(
                    "Steam 没有运行！ 先运行Steam！\nSteam is not running! RUN STEAM FIRST!"
                )
            if "-skipvalidation" not in arguments.split(" "):
                raise OSError(
                    "启动参数缺少 -skipvalidation 参数！\nMissing -skipvalidation parameter in launch parameters!"
                )
        return True

    def mappings(self) -> list[mobase.Mapping]:
        mapper = Mapper(self)
        return mapper.mapping()


DarkestDungeonGame.setup()


class Mapper:
    def __init__(self, game: DarkestDungeonGame):
        self.json_merger = game.json_merger
        self.mod_names = game.get_ordered_activated_mod_names()
        self.gamePath = game._gamePath
        self.overwrite_path = game.overwrite_path
        self.mod_path = game.mod_path
        self.data_path = Path(game.dataDirectory().absolutePath())
        self.excluded_manifest_files: set[Path] = set()
        return

    @LogTimer("Generating modfiles.txt by scanning all mods")
    def fast_scan_all_mods(self) -> dict[Path, int]:
        def scan_mod_folder(current_path, base_path) -> dict[Path, int]:
            mod_data = {}
            # 使用 scandir 获取 entry，一次性拿到所有元数据
            with os.scandir(current_path) as it:
                for entry in it:
                    if entry.is_file():
                        stat = entry.stat()
                        relative_path = Path(entry.path).relative_to(base_path)
                        mod_data[relative_path] = stat.st_size
                    elif entry.is_dir():
                        # 递归
                        mod_data.update(scan_mod_folder(entry.path, base_path))
            return mod_data

        mod_folders = [self.mod_path / mod_name for mod_name in self.mod_names]
        mod_folders.append(self.overwrite_path)
        start = time.time()
        with ThreadPoolExecutor() as executor:
            # 并发扫描各个 MOD 文件夹
            future_to_mod = [
                executor.submit(scan_mod_folder, mod_folder, mod_folder)
                for mod_folder in mod_folders
            ]

        # 合并结果
        final_manifest: dict[Path, int] = {}
        for future in future_to_mod:
            results = future.result()
            final_manifest.update(results)
        end = time.time()
        logger.debug(f"scan all mods time: {end - start}")

        return final_manifest

    def to_modfiles(self, manifest: dict[Path, int]):
        with open(self.overwrite_path / "modfiles.txt", "w+", encoding="utf-8") as f:
            for relative_path, size in manifest.items():
                f.write(f"{relative_path} {size}\n")

    @LogTimer("preloading static resource")
    def preload_static_resource(self):
        static_resource_mapping: list[mobase.Mapping] = []
        relative_path_file: dict[Path, Path] = {}
        for mod_name in self.mod_names:
            for folder in STATIC_RESOURCE_FOLDER:
                if (self.mod_path / mod_name / folder).exists():
                    for file in (self.mod_path / mod_name / folder).glob("*"):
                        relative_path = file.relative_to(self.mod_path / mod_name)
                        relative_path_file[relative_path] = file
        for relative_path, file in relative_path_file.items():
            game_file = self.gamePath / relative_path
            static_resource_mapping.append(
                mobase.Mapping(str(file), str(game_file), False)
            )
        logger.info(f"preload static resource: {len(static_resource_mapping)}")
        return static_resource_mapping

    @LogTimer("merging same file json")
    def merge_same_file_json(self) -> None:
        for source in SAME_TO_MERGE_JSON:
            for file in self.overwrite_path.glob(source.regex):
                file.unlink()

        for source in SAME_TO_MERGE_JSON:
            same_file_count = 0
            relative_path_file: dict[Path, list[Path]] = defaultdict(list)

            # 收集所有 MOD 中相同路径的文件
            for mod_name in self.mod_names:
                for file in (self.mod_path / mod_name).glob(source.regex):
                    relative_path_file[
                        file.relative_to(self.mod_path / mod_name)
                    ].append(file)

            # 对于每个相同路径的文件，进行合并
            for relative_path, files in relative_path_file.items():
                if len(files) > 1:
                    same_file_count += 1
                    result = self.json_merger.smerge_jsons(files, source.identifier)
                    merged_file = self.overwrite_path / relative_path
                    merged_file.parent.mkdir(parents=True, exist_ok=True)
                    with open(merged_file, "w+", encoding="utf-8") as f:
                        f.write(json.dumps(result, ensure_ascii=False))

            logger.debug(f"merged same file json: {source}: {same_file_count}")

    @LogTimer("merging same file darkest")
    def merge_same_file_darkest(self) -> None:
        same_file_count = 0
        for source in SAME_TO_MERGE_DARKEST:
            for file in self.overwrite_path.glob(source):
                file.unlink()
        for source in SAME_TO_MERGE_DARKEST:
            relative_path_file: dict[Path, list[Path]] = defaultdict(list)
            for mod_name in self.mod_names:
                for file in (self.mod_path / mod_name).glob(source):
                    relative_path_file[
                        file.relative_to(self.mod_path / mod_name)
                    ].append(file)

                for relative_path, files in relative_path_file.items():
                    if len(files) > 1:
                        same_file_count += 1
                        logger.debug(f"merging {relative_path}")
                        merged_file = self.overwrite_path / relative_path
                        merged_file.parent.mkdir(parents=True, exist_ok=True)
                        with open(merged_file, "w+", encoding="utf-8") as f:
                            for file in files:
                                results = from_path(file).best()
                                if not results:
                                    raise ValueError(f"cant get encoding of {file}")
                                content = file.read_text(encoding=results.encoding)
                                f.write(content + "\n")

        logger.info(f"merged same file darkest: {same_file_count}")

    @LogTimer("reordering files")
    def reorder_files(self):
        reorder_files_mapping: list[mobase.Mapping] = []
        excluded_manifest_files: set[Path] = set()
        for regex in REORDER_FILES:
            for index, mod_name in enumerate(self.mod_names):
                regex_files = list((self.mod_path / mod_name).glob(regex))
                for file in regex_files:
                    relative_path = file.relative_to(self.mod_path / mod_name)
                    excluded_manifest_files.add(relative_path)
                    mapping_file = self.data_path / relative_path
                    new_mapping_file = mapping_file.parent / (
                        f"999{index:03d}" + file.name
                    )
                    reorder_files_mapping.append(
                        mobase.Mapping(str(file), str(new_mapping_file), False)
                    )
                    logger.debug(f"reordering '{file}' to '{new_mapping_file}'")
        self.excluded_manifest_files.update(excluded_manifest_files)
        logger.info(f"reordered files: {len(reorder_files_mapping)}")
        return reorder_files_mapping

    @LogTimer("reordering trinkets rarity files")
    def reorder_trinkets_rarity_files(self):
        trinket_pattern = "trinkets/*rarities.trinkets.json"
        rarity_files: list[Path] = []

        for mod_name in self.mod_names:
            rarity_files += list((self.mod_path / mod_name).glob(trinket_pattern))
        return trinket_rarity_merge(rarity_files, self.data_path / "trinkets")

    @LogTimer("mapping")
    def mapping(self):
        self.manifest = {}
        mappings: list[mobase.Mapping] = []
        xml_path = self.overwrite_path / "project.xml"
        shutil.copyfile(ASSETS_PATH / "default_project.xml", xml_path)

        self.merge_same_file_json()

        mappings += self.preload_static_resource()

        # 扫描所有 MOD 文件,任何要生成的文件需要在扫描之前生成,修改modfiles.txt的需要在扫描之后修改
        manifest = self.fast_scan_all_mods()

        mappings += self.reorder_files()

        mappings += self.reorder_trinkets_rarity_files()

        manifest = {
            k: v for k, v in manifest.items() if k not in self.excluded_manifest_files
        }
        self.to_modfiles(manifest)
        return mappings
