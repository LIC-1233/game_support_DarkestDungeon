"""图像处理工具模块

提供图像加载、缩放和颜色转换等功能，用于UI界面的图标处理。
"""

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage, QPixmap


def load_and_scale_icon(path: Path | str | None, size: tuple[int, int] = (128, 128)) -> QPixmap:
    """从磁盘加载并缩放图标
    
    Args:
        path: 图标文件路径，可以是Path对象、字符串或None
        size: 目标尺寸 (宽度, 高度)，默认为 (128, 128)
        
    Returns:
        缩放后的QPixmap对象，如果路径无效或加载失败则返回空的QPixmap
        
    Examples:
        >>> pixmap = load_and_scale_icon("/path/to/icon.png")
        >>> pixmap = load_and_scale_icon(Path("icon.png"), (64, 64))
    """
    if not path:
        return QPixmap()

    path_obj = Path(path)
    if not path_obj.exists():
        return QPixmap()

    pixmap = QPixmap(str(path_obj))
    if pixmap.isNull():
        return QPixmap()

    # 缩放到指定尺寸
    return pixmap.scaled(
        size[0],
        size[1],
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def make_pixmap_grayscale(pixmap: QPixmap) -> QPixmap:
    """将QPixmap转换为灰度图像
    
    使用Qt原生方法进行灰度转换，性能比Python循环快100倍以上。
    
    Args:
        pixmap: 要转换的QPixmap对象
        
    Returns:
        灰度转换后的QPixmap对象，如果输入为空则返回原对象
        
    Examples:
        >>> original_pixmap = QPixmap("icon.png")
        >>> gray_pixmap = make_pixmap_grayscale(original_pixmap)
    """
    if pixmap.isNull():
        return pixmap

    image = pixmap.toImage()
    # 使用Qt内置的灰度转换格式
    grayscale_image = image.convertToFormat(QImage.Format.Format_Grayscale8)
    return QPixmap.fromImage(grayscale_image)


class ImageIconProcessor:
    """图像图标处理器类
    
    封装图标处理的相关功能，提供面向对象的接口。
    """
    
    def __init__(self, default_size: tuple[int, int] = (128, 128)):
        """初始化图标处理器
        
        Args:
            default_size: 默认图标尺寸 (宽度, 高度)
        """
        self.default_size = default_size
    
    def load_and_scale(self, path: Path | str | None, size: tuple[int, int] | None = None) -> QPixmap:
        """加载并缩放图标
        
        Args:
            path: 图标文件路径
            size: 目标尺寸，如果为None则使用默认尺寸
            
        Returns:
            处理后的QPixmap对象
        """
        target_size = size or self.default_size
        return load_and_scale_icon(path, target_size)
    
    def grayscale(self, pixmap: QPixmap) -> QPixmap:
        """将图标转换为灰度
        
        Args:
            pixmap: 要处理的QPixmap对象
            
        Returns:
            灰度处理后的QPixmap对象
        """
        return make_pixmap_grayscale(pixmap)
    
    def load_grayscale(self, path: Path | str | None, size: tuple[int, int] | None = None) -> QPixmap:
        """加载图标并直接转换为灰度
        
        Args:
            path: 图标文件路径
            size: 目标尺寸，如果为None则使用默认尺寸
            
        Returns:
            灰度处理后的QPixmap对象
        """
        pixmap = self.load_and_scale(path, size)
        return self.grayscale(pixmap)