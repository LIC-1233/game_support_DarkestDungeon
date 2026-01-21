import logging

logger = logging.getLogger("darkestdungeon")

logger.setLevel(logging.INFO)


def set_debug_level(debug_enabled: bool):
    """根据配置设置日志级别"""
    level = logging.DEBUG if debug_enabled else logging.INFO
    logger.setLevel(level)
    for handler in logger.handlers:
        handler.setLevel(level)
