import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from charset_normalizer import from_path

from .logger import logger


@dataclass
class mergeFile_regex_data:
    regex: str
    identifier: Set[str]


class JsonMerger:
    """
    JSON文件合并工具类

    该类提供了将多个JSON文件按照指定标识符进行合并的功能，
    支持不同的合并策略和冲突解决机制。
    """

    # 定义合并策略类型
    MergeStrategy = Callable[[Any, Any], Any]

    @staticmethod
    def _default_merge_strategy(old_value: Any, new_value: Any) -> Any:
        """
        默认合并策略：新值覆盖旧值

        Args:
            old_value: 原有值
            new_value: 新值

        Returns:
            返回新值（覆盖原有值）
        """
        return new_value

    @staticmethod
    def _concatenate_lists_strategy(old_value: Any, new_value: Any) -> Any:
        """
        列表连接合并策略：如果是列表则连接，否则使用默认策略

        Args:
            old_value: 原有值
            new_value: 新值

        Returns:
            如果都是列表则连接，否则返回新值
        """
        if isinstance(old_value, list) and isinstance(new_value, list):
            return old_value + new_value
        return JsonMerger._default_merge_strategy(old_value, new_value)

    @staticmethod
    def smerge_jsons(
        paths: List[Path],
        identifier: Set[str],
        merge_strategy: Optional[MergeStrategy] = None,
    ) -> Dict[str, List[Union[Dict[str, Any], List[str]]]]:
        """
        将多个JSON文件按指定标识符合并

        此方法会读取所有指定路径的JSON文件，并根据给定的标识符集合对数据进行分类合并。
        具有相同标识符的数据会被合并，其他数据则作为"other"类别处理。

        Args:
            paths: JSON文件路径列表
            identifier: 用于识别和合并对象的键集合
            merge_strategy: 合并策略函数，默认为新值覆盖旧值

        Returns:
            合并后的字典，键为原始JSON的主键，值为合并后的对象列表

        Example:
            >>> paths = [Path("file1.json"), Path("file2.json")]
            >>> identifier = {"id", "name"}
            >>> result = JsonMerger.smerge_jsons(paths, identifier)
        """
        if merge_strategy is None:
            merge_strategy = JsonMerger._default_merge_strategy

        # 缓存 identifier 集合用于后续匹配
        id_keys_set = identifier
        result: Dict[str, Dict[Tuple[str, ...], Any]] = defaultdict(dict)

        for path in paths:
            result_temp: Dict[str, Dict[Tuple[str, ...], Any]] = defaultdict(dict)
            try:
                results = from_path(path).best()
                if not results:
                    raise ValueError(f"cant get encoding of {path}")
                content = path.read_text(results.encoding)
                parsed_data: Dict[str, Union[List[Any], Dict[str, str]]] = json.loads(
                    content
                )

                for primary_key, items_list in parsed_data.items():
                    if not isinstance(items_list, list):
                        logger.warning(
                            f"Unexpected data type in {path} for {primary_key}: {type(items_list)}. "
                            f"Expected list, skipping this entry."
                        )
                        continue

                    categorized_items: Dict[Tuple[str, ...], Any] = {}
                    other_items: List[Any] = []

                    for item in items_list:
                        if isinstance(item, dict):
                            # 查找匹配的标识符字段
                            matched_id_fields = id_keys_set & item.keys()
                            if matched_id_fields:
                                # 创建基于标识符的键元组
                                key_tuple = tuple(
                                    str(item[key]) for key in sorted(matched_id_fields)
                                )
                                categorized_items[key_tuple] = item
                            else:
                                other_items.append(item)
                        else:
                            other_items.append(item)

                    # 更新分类项目
                    for key_tuple, item in categorized_items.items():
                        if key_tuple in result_temp[primary_key]:
                            # 应用合并策略处理重复项
                            result_temp[primary_key][key_tuple] = merge_strategy(
                                result_temp[primary_key][key_tuple], item
                            )
                        else:
                            result_temp[primary_key][key_tuple] = item

                    # 添加未分类项目
                    result_temp[primary_key].update({
                        (f"other_{index}",): value
                        for index, value in enumerate(other_items)
                    })

            except json.JSONDecodeError as je:
                logger.error(f"JSON decode error in file {path}: {je}")
                continue
            except FileNotFoundError as fnfe:
                logger.error(f"File not found: {path}, Error: {fnfe}")
                continue
            except Exception as e:
                logger.error(f"Unexpected error processing {path}: {e}")
                continue

            # 合并当前文件的结果到总结果中
            for key, value_dict in result_temp.items():
                for sub_key, value in value_dict.items():
                    if sub_key in result[key]:
                        # 对于顶层键也应用合并策略
                        result[key][sub_key] = merge_strategy(
                            result[key][sub_key], value
                        )
                    else:
                        result[key][sub_key] = value

        # 转换最终格式返回
        final_output: Dict[str, List[Union[Dict[str, Any], List[str]]]] = {
            key: list(values.values()) for key, values in result.items()
        }

        return final_output

    @staticmethod
    def advanced_merge(
        paths: List[Path],
        identifier: Set[str],
        conflict_resolver: Optional[Callable[[str, Any, Any], Any]] = None,
    ) -> Dict[str, List[Union[Dict[str, Any], List[str]]]]:
        """
        高级合并方法，支持自定义冲突解决

        Args:
            paths: JSON文件路径列表
            identifier: 用于识别和合并对象的键集合
            conflict_resolver: 冲突解决函数，接收(键名, 旧值, 新值)参数

        Returns:
            合并后的字典
        """

        def custom_merge_strategy(old_value: Any, new_value: Any) -> Any:
            if conflict_resolver:
                # 这里简化处理，实际可以根据具体需求调整
                return conflict_resolver("unknown_key", old_value, new_value)
            return JsonMerger._default_merge_strategy(old_value, new_value)

        return JsonMerger.smerge_jsons(paths, identifier, custom_merge_strategy)
