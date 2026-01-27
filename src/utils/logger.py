import logging

handler = logging.FileHandler("logs/darkestdungeon.log", "w", "utf-8")
handler.setFormatter(
    logging.Formatter(
        "%(asctime)s [%(levelname)s] %(module)s.%(funcName)s: %(message)s"
    )
)
logger = logging.getLogger("darkestdungeon")
logger.setLevel(logging.INFO)
logger.addHandler(handler)


def set_debug_level(debug_enabled: bool):
    """根据配置设置日志级别"""
    level = logging.DEBUG if debug_enabled else logging.INFO
    logger.setLevel(level)
    for handler in logger.handlers:
        handler.setLevel(level)
