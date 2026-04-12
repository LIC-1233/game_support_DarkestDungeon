import json
import os
import shutil
from collections import defaultdict
from pathlib import Path

import mobase
from charset_normalizer import from_path

from .config import (
    ASSETS_PATH,
    REORDER_FILES,
    SAME_TO_MERGE_DARKEST,
    SAME_TO_MERGE_JSON,
    STATIC_RESOURCE_FOLDER,
)
from .game import DarkestDungeonGame
from .utils.logger import LogTimer, logger
from .utils.trinket_rarity_merger import trinket_rarity_merge


class Mapper:
    def __init__(self, game: DarkestDungeonGame):
        self.game = game
        self.scanner = game.scanner
        self.json_merger = game.json_merger
        self.mod_names = game.get_ordered_activated_mod_names()
        self.gamePath = game._gamePath
        self.overwrite_path = Path(game._organizer.overwritePath())
        self.mod_path = Path(game._organizer.modsPath())
        self.data_path = Path(game.dataDirectory().absolutePath())
        self.excluded_manifest_files: set[str] = set()
        return

    @LogTimer("mapping")
    def mapping(self):
        mappings: list[mobase.Mapping] = []
        xml_path = self.overwrite_path / "project.xml"
        shutil.copyfile(ASSETS_PATH / "default_project.xml", xml_path)

        self.merge_same_file_json()

        self.merge_same_file_darkest()

        mappings += self.preload_static_resource()

        # 扫描所有 MOD 文件,任何要生成的文件需要在扫描之前生成,修改modfiles.txt的需要在扫描之后修改
        self.game.scanner.scan_overwrite_os()
        self.manifest: dict[str, int] = self.build_manifest_from_layered_cache()

        mappings += self.reorder_files()

        mappings += self.reorder_trinkets_rarity_files()

        manifest = {
            k: v
            for k, v in self.manifest.items()
            if k not in self.excluded_manifest_files
        }
        self.to_modfiles(manifest)
        return mappings

    @LogTimer("merging same file json")
    def merge_same_file_json(self) -> None:
        for source in SAME_TO_MERGE_JSON:
            for file in self.overwrite_path.glob(source.regex):
                file.unlink()

        for source in SAME_TO_MERGE_JSON:
            with LogTimer(f"merging same file json: {source.regex}"):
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
                logger.info(f"merged same file json: {same_file_count}")

    @LogTimer("merging same file darkest")
    def merge_same_file_darkest(self) -> None:
        for source in SAME_TO_MERGE_DARKEST:
            for file in self.overwrite_path.glob(source):
                file.unlink()
        for source in SAME_TO_MERGE_DARKEST:
            same_file_count = 0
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

    @LogTimer("Generating modfiles.txt from cache")
    def build_manifest_from_layered_cache(self) -> dict[str, int]:
        final_manifest = {}

        # 1. 按照优先级顺序，合并 Active Mods
        # self.mod_names 已经是按优先级排序好的 (MO2 list priority)
        # 注意：Python 字典 update 是后来的覆盖前面的，符合 MO2 覆盖逻辑

        with self.scanner.manifest_lock:
            # 遍历活跃 MOD 列表
            for mod_name in self.mod_names:
                # 直接从缓存字典取，无需任何路径计算
                mod_files = self.scanner.manifest_cache.get(mod_name)
                if mod_files:
                    logger.debug(
                        f"Adding files from mod '{mod_name}' to manifest: {len(mod_files)} files"
                    )
                    final_manifest.update(mod_files)

            # 2. 最后合并 Overwrite (最高优先级)
            overwrite_files = self.scanner.manifest_cache.get("_overwrite")
            if overwrite_files:
                logger.debug(
                    f"Adding files from Overwrite to manifest: {len(overwrite_files)} files"
                )
                final_manifest.update(overwrite_files)

        return final_manifest

    @LogTimer("reordering files")
    def reorder_files(self):
        reorder_files_mapping: list[mobase.Mapping] = []
        paths = [self.mod_path / name for name in self.mod_names] + [
            self.overwrite_path
        ]
        for reoder_file in REORDER_FILES:
            regex = reoder_file.regex
            is_reorder_all = reoder_file.is_reorder_all
            relative_path_real_path: dict[str, list[Path]] = defaultdict(list)
            relative_path_mapping: dict[str, list[mobase.Mapping]] = defaultdict(list)
            relative_path_manifest: dict[str, list[dict[str, int]]] = defaultdict(list)
            for index, mod_path in enumerate(paths):
                regex_files = list(mod_path.glob(regex))
                for file in regex_files:
                    relative_path = str(file.relative_to(mod_path))
                    relative_path_real_path[relative_path].append(file)
                    mapping_file = self.data_path / relative_path
                    new_mapping_file = mapping_file.parent / (
                        f"999{index:03d}" + file.name
                    )
                    relative_path_mapping[relative_path].append(
                        mobase.Mapping(str(file), str(new_mapping_file), False)
                    )
                    new_relative_path = new_mapping_file.relative_to(self.data_path)
                    new_relative_path_str = str(new_relative_path)
                    relative_path_manifest[relative_path].append({
                        new_relative_path_str: os.path.getsize(file)
                    })
                    self.manifest[new_relative_path_str] = os.path.getsize(file)

            if is_reorder_all:
                for mappings in relative_path_mapping.values():
                    reorder_files_mapping += mappings
                for manifests in relative_path_manifest.values():
                    for manifest in manifests:
                        self.manifest.update(manifest)
            else:
                for mappings in relative_path_mapping.values():
                    reorder_files_mapping.append(mappings[-1])
                for manifests in relative_path_manifest.values():
                    self.manifest.update(manifests[-1])
            self.excluded_manifest_files.update(relative_path_real_path.keys())
        logger.info(f"reordered files: {len(reorder_files_mapping)}")
        return reorder_files_mapping

    @LogTimer("reordering trinkets rarity files")
    def reorder_trinkets_rarity_files(self):
        trinket_pattern = "trinkets/*rarities.trinkets.json"
        trinkets_path = self.data_path / "trinkets"
        rarity_files: list[Path] = []

        for mod_name in self.mod_names:
            rarity_files += list((self.mod_path / mod_name).glob(trinket_pattern))
        sorted_order = trinket_rarity_merge(rarity_files, trinkets_path)
        result: list[mobase.Mapping] = []
        for index, file in enumerate(sorted_order):
            new_mapping_file = trinkets_path / (f"999{index:03d}" + file.name)
            result.append(
                mobase.Mapping(
                    str(file.absolute()),
                    str(new_mapping_file),
                    False,
                )
            )
            relative_path = f"trinkets/{file.name}"
            new_relative_path = f"trinkets/999{index:03d}{file.name}"
            self.excluded_manifest_files.add(str(relative_path))
            self.manifest[new_relative_path] = os.path.getsize(file)
            logger.debug(f"reorder trinket rarity file: {file} -> {new_mapping_file}")
        return result

    def to_modfiles(self, manifest: dict[str, int]):
        with open(self.overwrite_path / "modfiles.txt", "w+", encoding="utf-8") as f:
            for relative_path, size in manifest.items():
                relative_path = relative_path.replace("\\", "/")
                if not relative_path.isascii():
                    continue
                f.write(f"{relative_path} {size}\n")
