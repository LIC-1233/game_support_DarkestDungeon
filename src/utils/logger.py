import logging
import os
import threading
import time
from functools import wraps

# 使用线程本地变量，防止多线程下缩进错乱
_local_data = threading.local()


def get_depth():
    return getattr(_local_data, "depth", 0)


def change_depth(delta):
    _local_data.depth = max(0, get_depth() + delta)


def get_task_stack():
    """获取当前线程的任务栈"""
    if not hasattr(_local_data, "task_stack"):
        _local_data.task_stack = []
    return _local_data.task_stack


class IndentFilter(logging.Filter):
    """负责在每条日志前插入对应深度的空格"""

    def filter(self, record):
        indent = "    " * get_depth()
        # 为 record 对象动态注入一个 indent 属性，供 Formatter 使用
        record.indent = indent
        return True


# --- 配置日志系统 ---
def setup_logger(name: str, log_file: str, level=logging.INFO) -> logging.Logger:
    """创建并配置 logger 的工厂函数"""
    # 确保日志目录存在
    os.makedirs(os.path.dirname(log_file), exist_ok=True)

    # 创建 handler（formatter 可复用）
    handler = logging.FileHandler(log_file, mode="w", encoding="utf-8")
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)1.1s]: %(indent)s%(message)s"
    )
    handler.setFormatter(formatter)

    # 配置 logger
    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.addFilter(IndentFilter())  # 确保 IndentFilter 已定义
    logger.addHandler(handler)

    # 避免日志传播到 root logger（可选，根据需求）
    logger.propagate = False

    return logger


logger = setup_logger(
    "darkestdungeon",
    "logs/darkestdungeon.log",
)
logger_watchdog = setup_logger(
    "darkestdungeon_watchdog",
    "logs/darkestdungeon_watchdog.log",
)
logger_worker = setup_logger(
    "darkestdungeon_worker",
    "logs/darkestdungeon_worker.log",
)


def set_debug_level(debug_enabled: bool):
    """根据配置设置日志级别"""
    level = logging.DEBUG if debug_enabled else logging.INFO
    for log in [logger, logger_watchdog, logger_worker]:
        log.setLevel(level)
        for handler in log.handlers:
            handler.setLevel(level)


class LogTimer:
    """LogTimer 只负责递增/递减深度计数"""

    def __init__(self, name, log_level=logging.INFO, logger_obj=logger):
        self.name = name
        self.log_level = log_level
        self.logger = logger_obj
        self.subtasks = []

    def __enter__(self):
        self.subtasks = []
        self.start = time.perf_counter()
        # 先记录，再增加深度（或者反过来，取决于你希望开始标志是否缩进）
        self.logger.log(self.log_level, f"🚀 [开始] {self.name}")
        get_task_stack().append(self)
        change_depth(1)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        change_depth(-1)
        duration = time.perf_counter() - self.start
        stack = get_task_stack()
        stack.pop()
        status = "✅ [完成]" if exc_type is None else "❌ [异常]"
        self.logger.log(self.log_level, f"{status} {self.name} | 耗时: {duration:.4f}s")

        if self.subtasks:
            self._print_summary_table()

        # 如果有父任务，把自己汇报给父任务
        if stack:
            parent = stack[-1]
            parent.subtasks.append((self.name, duration))

    def _print_summary_table(self):
        """打印子任务耗时汇总表"""
        self.logger.log(self.log_level, f"📊 [{self.name}] 子任务耗时汇总:")
        header = f"{'子任务名称':<60} | {'耗时 (s)':<10} | {'占比':<6}"
        divider = "-" * len(header)
        self.logger.log(self.log_level, divider)

        total_self_duration = time.perf_counter() - self.start
        for sub_name, sub_dur in self.subtasks:
            percent = (sub_dur / total_self_duration) * 100
            self.logger.log(
                self.log_level, f"{sub_name:<60} | {sub_dur:>10.4f}s | {percent:>5.1f}%"
            )
        self.logger.log(self.log_level, divider)

    def __call__(self, func):
        """让类支持作为装饰器使用"""

        @wraps(func)
        def wrapper(*args, **kwargs):
            # 如果初始化时没给名字，自动使用函数名
            if self.name is None:
                self.name = func.__name__
            with self:
                return func(*args, **kwargs)

        return wrapper
