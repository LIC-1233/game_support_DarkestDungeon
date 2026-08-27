# Placeholder tokens
TOKEN_WORKSHOP = "%WORKSHOP%"
TOKEN_LOCAL = "%LOCAL%"

# Legacy patterns
LEGACY_XML_PATTERN = "project_file/*.xml"
LEGACY_MANIFEST_PATTERN = "project_file/*.manifest"
LEGACY_ICON_PATTERN = "preview_file/*.png"

# Default values
DEFAULT_MOD_NAME = "Unnamed_Mod"

# 插件名
PLUGIN_NAME = "Darkest Dungeon Mod Sync Tool"

# per-mod 持久化键(MO2 plugin settings → meta.ini)
KEY_ID = "id"  # 工坊 mod 的创意工坊 ID
KEY_LOCAL_ID = "local_id"  # 本地 mod 的稳定数字 ID(持久化,避免每次扫描重排)
KEY_SOURCE_PATH = "source_path"
KEY_TIMEUPDATED = "timeupdated"
KEY_ISWORKSHOP = "isworkshop"
KEY_SYNC_STATUS = "sync_status"
