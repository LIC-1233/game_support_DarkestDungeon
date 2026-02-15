import json
import os
import shutil
import threading
from collections import defaultdict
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
    VALID_DIR_NAMES,
)
from .game_basic import DarkestDungeonGameBasic
from .mod_data_checker import DarkestDungeonModDataChecker
from .mod_data_content import DarkestDungeonModDataContent
from .save import DarkestDungeonSaveGameInfo
from .scanner.scanner import ModFileScanner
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
        self.scanner = ModFileScanner(self.mod_path, self.overwrite_path)
        self.start_background_services()

        return True

    def start_background_services(self):
        # 1. 启动后台全量扫描
        scan_thread = threading.Thread(
            target=self._background_initial_scan, daemon=True
        )
        scan_thread.start()

    def _scan_folder(self, folder_path, base_path):
        """
        :param folder_path: 当前扫描的根目录
        :param base_path: 用于计算相对路径的基准
        """
        valid_first_level_dirs = VALID_DIR_NAMES
        local_data: dict[Path, int] = {}
        base_p = Path(base_path)

        # stack 存储元组: (当前路径字符串, 当前深度)
        # 初始深度为 0 (代表 folder_path 本身)
        stack = [(str(folder_path), 0)]

        while stack:
            current_path, depth = stack.pop()
            try:
                with os.scandir(current_path) as it:
                    for entry in it:
                        # --- 核心过滤逻辑开始 ---
                        if depth == 0:
                            # 当前在根目录下，处理一级内容
                            logger.debug(f"Scanning root level: {entry.name}")
                            if (
                                entry.is_dir(follow_symlinks=False)
                                and entry.name in valid_first_level_dirs
                            ):
                                # 只有在有效集合内的一级子文件夹才加入 stack，深度设为 1
                                stack.append((entry.path, 1))

                            # 如果是 entry.is_file()，根据需求直接不记录，不做处理
                            continue
                        # --- 核心过滤逻辑结束 ---

                        # 深度 > 0 的处理逻辑（已进入有效的一级子文件夹内部）
                        if entry.is_file():
                            rel_path = Path(entry.path).relative_to(base_p)
                            local_data[rel_path] = entry.stat().st_size
                        elif entry.is_dir(follow_symlinks=False):
                            # 继续向下层扫描，深度不再需要精确计算，维持 > 0 即可
                            stack.append((entry.path, depth + 1))

            except PermissionError:
                continue

        return local_data

    @LogTimer("Initial background file scan")
    def _background_initial_scan(self):
        """
        后台扫描：直接按 MOD 文件夹分组存储
        """
        if self.scanner.scan_tsk():
            pass
        else:
            self.scanner.scan_os()
        self.scanner._start_watchdog()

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
        # 确保初始扫描已完成
        if not self.scanner._scan_complete_event.is_set():
            logger.info("Waiting for initial file scan to complete...")
            self.scanner._scan_complete_event.wait(timeout=30)  # 最多等30秒
        mapper = Mapper(self)
        return mapper.mapping()

    def __del__(self):
        if self.scanner.observer:
            self.scanner.observer.stop()
            self.scanner.observer.join()


DarkestDungeonGame.setup()


class Mapper:
    def __init__(self, game: DarkestDungeonGame):
        self.game = game
        self.scanner = game.scanner
        self.json_merger = game.json_merger
        self.mod_names = game.get_ordered_activated_mod_names()
        self.gamePath = game._gamePath
        self.overwrite_path = game.overwrite_path
        self.mod_path = game.mod_path
        self.data_path = Path(game.dataDirectory().absolutePath())
        self.excluded_manifest_files: set[str] = set()
        return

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
                    final_manifest.update(mod_files)

            # 2. 最后合并 Overwrite (最高优先级)
            overwrite_files = self.scanner.manifest_cache.get("_overwrite")
            if overwrite_files:
                final_manifest.update(overwrite_files)

        return final_manifest

    def to_modfiles(self, manifest: dict[str, int]):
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
        excluded_manifest_files: set[str] = set()
        for regex in REORDER_FILES:
            for index, mod_name in enumerate(self.mod_names):
                regex_files = list((self.mod_path / mod_name).glob(regex))
                for file in regex_files:
                    relative_path = file.relative_to(self.mod_path / mod_name)
                    excluded_manifest_files.add(str(relative_path))
                    mapping_file = self.data_path / relative_path
                    new_mapping_file = mapping_file.parent / (
                        f"999{index:03d}" + file.name
                    )
                    reorder_files_mapping.append(
                        mobase.Mapping(str(file), str(new_mapping_file), False)
                    )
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
        manifest = self.build_manifest_from_layered_cache()

        mappings += self.reorder_files()

        mappings += self.reorder_trinkets_rarity_files()

        manifest = {
            k: v for k, v in manifest.items() if k not in self.excluded_manifest_files
        }
        self.to_modfiles(manifest)
        return mappings
