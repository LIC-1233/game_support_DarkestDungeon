import json
import os
import shutil
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mobase
import psutil
from charset_normalizer import from_path
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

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
from .utils.instance_manager import managed
from .utils.json_merger import JsonMerger
from .utils.logger import LogTimer, logger
from .utils.trinket_rarity_merger import trinket_rarity_merge


class ModFileEventHandler(FileSystemEventHandler):
    """
    监听文件变化并更新缓存
    """

    def __init__(
        self, game_instance: "DarkestDungeonGame", base_path: Path, is_overwrite=False
    ):
        self.game = game_instance
        self.base_path = base_path
        self.base_path_str = str(base_path)  # 预存字符串用于加速处理
        self.is_overwrite = is_overwrite

    def _get_mod_and_relpath(self, file_path_str: str):
        """
        辅助函数：解析绝对路径字符串，返回 (mod_name, relative_path_object)
        """
        # 快速检查路径前缀
        if not file_path_str.startswith(self.base_path_str):
            return None, None

        # 获取相对于 base_path 的路径字符串
        # +1 是为了去掉路径分隔符 (例如 / 或 \)
        rel_str = file_path_str[len(self.base_path_str) :].lstrip(os.sep)

        if self.is_overwrite:
            return "_overwrite", Path(rel_str)
        else:
            # 拆分第一级目录作为 mod_name
            parts = rel_str.split(os.sep, 1)
            if len(parts) < 2:
                return None, None  # 只是 Mod 根目录下的文件或目录，忽略

            mod_name = parts[0]
            rel_path = Path(parts[1])

            return mod_name, rel_path

    def _process_event(self, event_type, src_path, dest_path=None):
        if os.path.isdir(src_path):
            return

        with self.game.manifest_lock:
            # 1. 处理删除 (Deleted 或 Moved_from)
            if event_type in ["deleted", "moved"]:
                mod_name, rel_path = self._get_mod_and_relpath(src_path)
                if (
                    mod_name
                    and mod_name in self.game.manifest_cache
                    and rel_path in self.game.manifest_cache[mod_name]
                ):
                    # 使用 pop 安全删除，防止并发导致的 key error
                    self.game.manifest_cache[mod_name].pop(rel_path)
                    logger.debug(f"[Watchdog] Removed: {mod_name} -> {rel_path}")

            # 2. 处理新增 (Created, Modified 或 Moved_to)
            target_path_str = dest_path if dest_path else src_path

            # 如果是 moved，且目标是目录，也不处理（通常 watchdog 的 is_directory 属性在 moved 事件中指的是 src，需再次判断 dest）
            if event_type == "moved" and os.path.isdir(target_path_str):
                return

            if event_type in ["created", "modified", "moved"]:
                # 必须确认文件存在（防止瞬间删除导致的竞争）
                if os.path.exists(target_path_str):
                    mod_name, rel_path = self._get_mod_and_relpath(target_path_str)
                    if (
                        mod_name
                        and rel_path
                        and rel_path.parts[0] not in VALID_DIR_NAMES
                    ):
                        if mod_name not in self.game.manifest_cache:
                            self.game.manifest_cache[mod_name] = {}

                        try:
                            # 获取大小
                            size = os.stat(target_path_str).st_size
                            self.game.manifest_cache[mod_name][rel_path] = size
                            logger.debug(
                                f"[Watchdog] Added/Updated: {mod_name} -> {rel_path}"
                            )
                        except OSError:
                            pass

    def on_created(self, event):
        if not event.is_directory:
            self._process_event("created", event.src_path)

    def on_deleted(self, event):
        if not event.is_directory:
            self._process_event("deleted", event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._process_event("modified", event.src_path)

    def on_moved(self, event):
        # moved 事件包含 src_path 和 dest_path
        if not event.is_directory:
            self._process_event("moved", event.src_path, event.dest_path)


@managed
class DarkestDungeonGame(DarkestDungeonGameBasic, mobase.IPluginFileMapper):
    overwrite_path: Path

    def __init__(self):
        super().__init__()
        mobase.IPluginFileMapper.__init__(self)
        self.manifest_cache: dict[str, dict[Path, int]] = {}
        self.manifest_lock = threading.RLock()
        self.observer = None
        self._scan_complete_event = threading.Event()

    def init(self, organizer: mobase.IOrganizer) -> bool:
        self._organizer = organizer
        self.json_merger = JsonMerger()
        self._register_feature(DarkestDungeonSaveGameInfo(self))
        self._register_feature(DarkestDungeonModDataContent(self._organizer.modsPath()))
        self._register_feature(DarkestDungeonModDataChecker())
        organizer.onAboutToRun(self.prerun_check)
        self.overwrite_path = Path(self._organizer.overwritePath())
        self.mod_path = Path(self._organizer.modsPath())
        self.start_background_services()

        return True

    def start_background_services(self):
        # 1. 启动后台全量扫描
        scan_thread = threading.Thread(
            target=self._background_initial_scan, daemon=True
        )
        scan_thread.start()

    def _start_watchdog(self):
        # 2. 启动 Watchdog
        self.observer = Observer()
        # 监听 mods 目录
        mod_handler = ModFileEventHandler(self, self.mod_path, is_overwrite=False)
        self.observer.schedule(mod_handler, str(self.mod_path), recursive=True)

        # 监听 overwrite 目录
        overwrite_handler = ModFileEventHandler(
            self, self.overwrite_path, is_overwrite=True
        )
        self.observer.schedule(
            overwrite_handler, str(self.overwrite_path), recursive=True
        )

        self.observer.start()
        logger.info("Watchdog observer started.")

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
        logger.info("Starting background file scan (Grouped Strategy)...")

        # 临时缓存，避免频繁锁竞争，最后一次性 update
        local_cache = defaultdict(dict)

        # 1. 扫描 Overwrite (视为一个名为 "_overwrite" 的特殊 MOD)
        if self.overwrite_path.exists():
            local_cache["_overwrite"] = self._scan_folder(
                self.overwrite_path, self.overwrite_path
            )

        # 2. 扫描 Mods 文件夹
        # 为了效率，先列出所有 MOD 文件夹，再单独扫描每个文件夹
        # 这样避免了对每个文件做 relative_to(mods_path) 的昂贵操作
        if self.mod_path.exists():
            with os.scandir(self.mod_path) as it:
                mod_entries = [entry for entry in it if entry.is_dir()]

            def scan_single_mod(entry):
                mod_name = entry.name
                mod_root = Path(entry.path)
                mod_files: dict[Path, int] = self._scan_folder(mod_root, mod_root)
                return mod_name, mod_files

            # 并发扫描每个 MOD
            with ThreadPoolExecutor() as executor:
                futures = [
                    executor.submit(scan_single_mod, entry) for entry in mod_entries
                ]
                for future in futures:
                    m_name, m_data = future.result()
                    if m_data:
                        local_cache[m_name] = m_data

        # 更新全局缓存
        with self.manifest_lock:
            self.manifest_cache.update(local_cache)

        self._scan_complete_event.set()
        total_files = sum(len(v) for v in self.manifest_cache.values())
        logger.info(f"Background scan completed. Total files: {total_files}")

        self._start_watchdog()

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
        if not self._scan_complete_event.is_set():
            logger.info("Waiting for initial file scan to complete...")
            self._scan_complete_event.wait(timeout=30)  # 最多等30秒
        mapper = Mapper(self)
        return mapper.mapping()

    def __del__(self):
        if self.observer:
            self.observer.stop()
            self.observer.join()


DarkestDungeonGame.setup()


class Mapper:
    def __init__(self, game: DarkestDungeonGame):
        self.game = game
        self.json_merger = game.json_merger
        self.mod_names = game.get_ordered_activated_mod_names()
        self.gamePath = game._gamePath
        self.overwrite_path = game.overwrite_path
        self.mod_path = game.mod_path
        self.data_path = Path(game.dataDirectory().absolutePath())
        self.excluded_manifest_files: set[Path] = set()
        return

    @LogTimer("Generating modfiles.txt from cache")
    def build_manifest_from_layered_cache(self) -> dict[Path, int]:
        final_manifest = {}

        # 1. 按照优先级顺序，合并 Active Mods
        # self.mod_names 已经是按优先级排序好的 (MO2 list priority)
        # 注意：Python 字典 update 是后来的覆盖前面的，符合 MO2 覆盖逻辑

        with self.game.manifest_lock:
            # 遍历活跃 MOD 列表
            for mod_name in self.mod_names:
                # 直接从缓存字典取，无需任何路径计算
                mod_files = self.game.manifest_cache.get(mod_name)
                if mod_files:
                    final_manifest.update(mod_files)

            # 2. 最后合并 Overwrite (最高优先级)
            overwrite_files = self.game.manifest_cache.get("_overwrite")
            if overwrite_files:
                final_manifest.update(overwrite_files)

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
