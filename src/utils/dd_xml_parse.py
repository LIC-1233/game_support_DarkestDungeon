import xml.etree.ElementTree as ET
from pathlib import Path

from utils.logger import logger

from ..sync_tool.data_types import ModXmlData


def parse_project_xml(xml_path: Path) -> ModXmlData:
    if not xml_path.exists():
        return ModXmlData()
    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
        name = root.findtext("Title", default="无名称")
        desc = root.findtext("ItemDescription", default="无描述")

        # Version
        try:
            v_major = int(root.findtext("VersionMajor", default="0"))
            v_minor = int(root.findtext("VersionMinor", default="0"))
            v_patch = int(root.findtext("TargetBuild", default="0"))
        except (ValueError, TypeError):
            v_major, v_minor, v_patch = 0, 0, 0
        versions = (v_major, v_minor, v_patch)

        # Tags
        tags = []
        tags_elem = root.find("Tags")
        if tags_elem is not None:
            for child in tags_elem:
                if child.text:
                    tags.append(child.text)

        # PublishedFileId
        published_file_id = root.findtext("PublishedFileId", default="0")

        return ModXmlData(
            title=name,
            description=desc,
            versions=versions,
            tags=tags,
            published_file_id=published_file_id,
        )
    except (ET.ParseError, OSError) as e:
        logger.error(f"解析XML文件失败 {xml_path}: {e}", exc_info=True)
        return ModXmlData()
