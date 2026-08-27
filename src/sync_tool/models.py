"""同步工具数据模型"""

from typing import Any

from PyQt6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    QThreadPool,
)
from PyQt6.QtGui import QColor, QImage, QPixmap

from ..utils.image_utils import make_pixmap_grayscale
from .data import ModSyncInfo2, SyncStatus
from .ui_config import COLUMNS, ColumnType
from .workers import IconLoaderRunnable, IconLoaderSignals

STATUS_LABELS = {
    SyncStatus.SYNCABLE: "待同步",
    SyncStatus.UPDATEABLE: "有更新",
    SyncStatus.OUTDATED: "旧版本",
    SyncStatus.SYNCED: "已就绪",
    SyncStatus.SYNCFAILED: "失败",
}

STATUS_SORT_PRIORITY = {
    SyncStatus.SYNCABLE: 0,
    SyncStatus.UPDATEABLE: 1,
    SyncStatus.OUTDATED: 2,
    SyncStatus.SYNCFAILED: 3,
    SyncStatus.SYNCED: 4,
}


class SyncTableModel(QAbstractTableModel):
    # 定义字段映射和表头标签,包括宽度设置
    _ID_TO_CONFIG = {c.field: c for c in COLUMNS}
    _INDEX_TO_ID = {i: c.field for i, c in enumerate(COLUMNS)}
    _ID_TO_INDEX = {c.field: i for i, c in enumerate(COLUMNS)}

    def __init__(self, data: list[ModSyncInfo2], parent=None):
        super().__init__(parent)
        self._data = data
        self._headers = [col.header for col in COLUMNS]
        self._filter_text_cache: list[str | None] = [None] * len(data)

        # 图标异步加载相关
        # 自建线程池:不与 MO2 的全局线程池共享(手册 §4 禁止清单)
        self._thread_pool = QThreadPool(self)
        self._icon_signals = IconLoaderSignals()
        self._icon_signals.finished.connect(self._on_icon_loaded)
        self._loading_icons: set[tuple[int, bool]] = set()  # 跟踪正在加载的图标

    def rowCount(self, parent=QModelIndex()):
        return len(self._data)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    # ------------------------------------------------------------------
    # 公开数据访问(UI 层禁止直捅 _data)
    # ------------------------------------------------------------------

    def item_at(self, row: int) -> ModSyncInfo2 | None:
        if 0 <= row < len(self._data):
            return self._data[row]
        return None

    def row_of(self, item: ModSyncInfo2) -> int | None:
        """按对象身份(而非 dataclass 相等)查找行。"""
        for row, candidate in enumerate(self._data):
            if candidate is item:
                return row
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None

        row, col = index.row(), index.column()
        item = self._data[row]
        column = COLUMNS[col]
        is_target_side = "2" in column.field  # 判断是否属于目标列 (MO2 侧)

        if role == Qt.ItemDataRole.UserRole:
            return item

        # 特殊处理 Action 列
        if column.col_type == ColumnType.ACTION:
            return None  # 按钮通过 setIndexWidget 添加,此处不需要返回数据

        if column.field == "status" and role == Qt.ItemDataRole.DisplayRole:
            return None

        # --- 1. 处理字体颜色 (ForegroundRole) ---
        if role == Qt.ItemDataRole.ForegroundRole and is_target_side:
            if item.mo_info.sync_status == SyncStatus.SYNCABLE:
                return QColor(128, 128, 128)  # 灰色
            elif item.mo_info.sync_status == SyncStatus.UPDATEABLE:
                return QColor(46, 204, 113)  # 绿色 (Modern Emerald)
            elif item.mo_info.sync_status == SyncStatus.OUTDATED:
                return QColor(243, 156, 18)  # 橙色
            return None

        # --- 2. 处理文字/显示内容 ---
        if role == Qt.ItemDataRole.DisplayRole:
            if column.col_type == ColumnType.ICON:
                return ""
            value = column.value_getter(item)
            if value is None:
                # 如果是同步状态,目标侧显示占位符
                if is_target_side and item.mo_info.sync_status == SyncStatus.SYNCABLE:
                    return "(等待同步...)"
                return ""
            return str(value)

        # --- 3. 处理图标 (异步加载) ---
        elif (
            role == Qt.ItemDataRole.DecorationRole
            and column.col_type == ColumnType.ICON
        ):
            # 目标列 (右侧)
            if is_target_side:
                if item.cached_pixmap2:
                    return item.cached_pixmap2

                # 缓存未命中,提交异步加载任务
                icon_val = column.value_getter(item)
                icon_path = icon_val if not isinstance(icon_val, SyncStatus) else None
                self._submit_icon_load(row, icon_path, is_target_side=True)
                return QPixmap()  # 返回空图标作为占位符

            # 源列 (左侧)
            else:
                if item.cached_pixmap1:
                    return item.cached_pixmap1

                if not item.source_info:
                    return QPixmap()
                self._submit_icon_load(row, item.source_info.icon, is_target_side=False)
                return QPixmap()  # 返回空图标作为占位符

        return None

    def display_text(self, row: int, column_index: int) -> str:
        """返回用于显示、搜索和排序的稳定文本。"""
        if row < 0 or row >= len(self._data):
            return ""

        item = self._data[row]
        column = COLUMNS[column_index]
        is_target_side = "2" in column.field

        if column.field == "status":
            return STATUS_LABELS.get(
                item.mo_info.sync_status, item.mo_info.sync_status.name
            )

        if column.col_type in [ColumnType.ACTION, ColumnType.ICON]:
            return ""

        value = column.value_getter(item)
        if value is None:
            if is_target_side and item.mo_info.sync_status == SyncStatus.SYNCABLE:
                return "(等待同步...)"
            return ""
        return str(value)

    def filter_text_values(self, row: int) -> list[str]:
        """返回全局搜索需要匹配的文字列。"""
        fields = {"id", "status", "name1", "path1", "name2", "path2"}
        return [
            self.display_text(row, column_index)
            for column_index, column in enumerate(COLUMNS)
            if column.field in fields
        ]

    def filter_text(self, row: int) -> str:
        """返回已经 casefold 的搜索文本,避免过滤时重复拼接路径字符串。"""
        if row < 0 or row >= len(self._data):
            return ""

        cached = self._filter_text_cache[row]
        if cached is not None:
            return cached

        cached = "\n".join(self.filter_text_values(row)).casefold()
        self._filter_text_cache[row] = cached
        return cached

    def invalidate_filter_cache(self, row: int | None = None):
        if row is None:
            self._filter_text_cache = [None] * len(self._data)
            return

        if 0 <= row < len(self._filter_text_cache):
            self._filter_text_cache[row] = None

    def sort_value(self, row: int, column_index: int) -> Any:
        """返回某列的可排序值。

        同一列内所有行返回同型值:id 列为 (组别, 数字) 元组、
        status 列为 int、文本列为 str,由 proxy 的 lessThan 统一比较。
        """
        if row < 0 or row >= len(self._data):
            return ""

        column = COLUMNS[column_index]
        item = self._data[row]
        if column.field == "id":
            raw_id = item.id
            id_text = "" if raw_id is None else str(raw_id).strip()
            if not id_text or not id_text.isdigit():
                return (1, 0)
            return (0, int(id_text))
        if column.field == "status":
            return STATUS_SORT_PRIORITY.get(item.mo_info.sync_status, 999)
        return self.display_text(row, column_index).casefold()

    def _submit_icon_load(self, row: int, icon_path, is_target_side: bool):
        """提交异步图标加载任务"""
        key = (row, is_target_side)
        if key in self._loading_icons:
            return  # 已在加载中,不重复提交

        self._loading_icons.add(key)
        runnable = IconLoaderRunnable(
            row=row,
            icon_path=icon_path,
            is_target_side=is_target_side,
            signals=self._icon_signals,
        )
        self._thread_pool.start(runnable)

    def _on_icon_loaded(self, row: int, is_target_side: bool, image: QImage):
        """图标加载完成回调 (在UI线程中执行)"""
        key = (row, is_target_side)
        self._loading_icons.discard(key)

        if row >= len(self._data):
            return  # 行已不存在

        item = self._data[row]
        pixmap = QPixmap.fromImage(image) if not image.isNull() else QPixmap()

        if is_target_side:
            # 如果需要置灰
            if item.mo_info.sync_status == SyncStatus.SYNCABLE:
                pixmap = make_pixmap_grayscale(pixmap)
            item.cached_pixmap2 = pixmap
        else:
            item.cached_pixmap1 = pixmap

        # 通知视图更新该单元格
        # 找到图标列的索引
        icon_col = None
        for i, col in enumerate(COLUMNS):
            if col.col_type == ColumnType.ICON:
                if is_target_side and "2" in col.field:
                    icon_col = i
                    break
                elif not is_target_side and "2" not in col.field:
                    icon_col = i
                    break

        if icon_col is not None:
            idx = self.index(row, icon_col)
            self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])

    def refresh_row(self, row: int):
        """清除缓存并通知视图更新"""
        item = self._data[row]
        item.cached_pixmap1 = None
        item.cached_pixmap2 = None
        self.invalidate_filter_cache(row)

        # 发送 dataChanged 信号,通知 View 重新请求该行数据
        top_left = self.index(row, 0)
        bottom_right = self.index(row, self.columnCount() - 1)
        self.dataChanged.emit(
            top_left,
            bottom_right,
            [Qt.ItemDataRole.DecorationRole, Qt.ItemDataRole.DisplayRole],
        )

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
        ):
            return self._headers[section]
        return None

    def flags(self, index):
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable


class SyncFilterProxyModel(QSortFilterProxyModel):
    """同步工具表格的排序和全局搜索代理模型。"""

    FILTERABLE_FIELDS = {"id", "status", "name1", "path1", "name2", "path2"}
    SORTABLE_FIELDS = {"id", "status", "name1", "path1", "name2", "path2"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._filter_text = ""
        self.setDynamicSortFilter(True)
        self.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

    def set_filter_text(self, text: str):
        normalized = text.strip().casefold()
        if self._filter_text == normalized:
            return
        self._filter_text = normalized
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        if not self._filter_text:
            return True

        model = self.sourceModel()
        if not isinstance(model, SyncTableModel):
            return True

        return self._filter_text in model.filter_text(source_row)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        column = left.column()
        if column < 0 or column >= len(COLUMNS):
            return False

        if COLUMNS[column].field not in self.SORTABLE_FIELDS:
            return False

        model = self.sourceModel()
        if not isinstance(model, SyncTableModel):
            return super().lessThan(left, right)

        # sort_value 保证同列同型(id: 元组 / status: int / 文本: str),可直接比较
        return model.sort_value(left.row(), column) < model.sort_value(
            right.row(), column
        )
