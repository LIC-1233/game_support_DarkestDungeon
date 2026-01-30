from typing import Any, TypeVar

T = TypeVar("T")


class Registry:
    # 存储 类: 实例 的映射
    _instances: dict[type[Any], Any] = {}

    @classmethod
    def register(cls, instance: Any):
        """将实例根据其类型注册"""
        cls._instances[type(instance)] = instance

    @classmethod
    def get(cls, class_type: type[T]) -> T:
        """根据类名获取实例，并提供精准的类型提示"""
        instance = cls._instances.get(class_type)
        if not instance:
            raise RuntimeError(f"实例 {class_type.__name__} 尚未注册！")
        return instance


def managed(cls):
    """自动注册装饰器"""
    original_init = cls.__init__

    def new_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        Registry.register(self)

    cls.__init__ = new_init
    return cls
