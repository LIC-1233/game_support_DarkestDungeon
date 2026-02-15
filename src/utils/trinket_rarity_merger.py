import json
from collections import defaultdict
from pathlib import Path

import mobase
from charset_normalizer import from_path

from .logger import logger


def trinket_rarity_merge(files: list[Path], trinkets_path: Path):
    result: list[mobase.Mapping] = []
    base_rarity = {
        "darkest_dungeon",
        "trophy",
        "ancestral_shambler",
        "ancestral",
        "crow",
        "courtier",
        "collector",
        "madman",
        "very_rare",
        "rare",
        "uncommon",
        "common",
        "very_common",
        "kickstarter",
        "arena",
        "comet",
        "mildred",
        "thing",
        "shieldbreaker",
        "crimson_court",
    }
    file_ref_rarity: dict[Path, set[str]] = defaultdict(set)
    file_rarity: dict[Path, set[str]] = defaultdict(set)
    for file in files:
        results = from_path(file).best()
        if not results:
            raise ValueError(f"cant get encoding of {file}")
        for rarity in json.loads(file.read_text(results.encoding, errors="ignore"))[
            "rarities"
        ]:
            if "id" in rarity:
                file_rarity[file].add(rarity["id"])
            if "insert_before" in rarity:
                file_ref_rarity[file].add(rarity["insert_before"])

    all_rarity = base_rarity.union(*file_rarity.values())
    file_ref_files: dict[Path, list[Path]] = defaultdict(list)
    file_unknow_rarity: dict[Path, set[str]] = defaultdict(set)
    for file in files:
        file_unknow_rarity[file] = file_ref_rarity[file] - all_rarity
        if len(file_unknow_rarity[file]) > 0:
            logger.info(f"{file} 缺失前置稀有度 {file_unknow_rarity[file]}")
        ref_rarity = file_ref_rarity[file] - base_rarity - file_rarity[file]
        for ref_file in files:
            if ref_rarity:
                if ref_rarity & file_rarity[ref_file]:
                    file_ref_files[file].append(ref_file)
                    ref_rarity -= file_rarity[ref_file]
            else:
                break

    logger.debug(f"稀有度依赖关系：{file_ref_files}")

    graph: dict[Path, list[Path]] = defaultdict(list[Path])
    in_degree: dict[Path, int] = {file: 0 for file in files}
    for file, ref_files in file_ref_files.items():
        for ref_file in ref_files:
            graph[ref_file].append(file)
            in_degree[file] += 1
    queue = [file for file in files if in_degree[file] == 0]
    sorted_order: list[Path] = []
    while queue:
        file: Path = queue.pop(0)
        sorted_order.append(file)

        for next_file in graph[file]:
            in_degree[next_file] -= 1
            if in_degree[next_file] == 0:
                queue.append(next_file)

    if not len(sorted_order) == len(files):
        # 如果存在循环依赖，则无法完成拓扑排序
        raise ValueError("稀有度存在循环依赖，无法完成拓扑排序")

    for index, file in enumerate(sorted_order):
        result.append(
            mobase.Mapping(
                str(file.absolute()),
                str(trinkets_path / (f"999{index:03d}" + file.name)),
                False,
            )
        )
    return result
