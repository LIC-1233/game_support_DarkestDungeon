"""同步工具列表模型(主从布局的左侧列表)。"""

from typing import Any

from PyQt6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
)

from .data import ModSyncInfo2, SyncStatus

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


class SyncListModel(QAbstractListModel):
    """左侧列表的数据模型:每行一个 ModSyncInfo2。"""

    def __init__(self, data: list[ModSyncInfo2], parent=None):
        super().__init__(parent)
        self._data = data
        self._filter_text_cache: list[str | None] = [None] * len(data)

    def rowCount(self, parent=QModelIndex()):
        return len(self._data)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.UserRole:
            return self._data[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return self._data[index.row()].mo_info.name
        return None

    # ------------------------------------------------------------------
    # 公开数据访问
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

    # ------------------------------------------------------------------
    # 过滤/排序支持
    # ------------------------------------------------------------------

    def filter_text(self, row: int) -> str:
        """返回 casefold 的搜索文本(ID/状态/名称/路径)。"""
        if row < 0 or row >= len(self._data):
            return ""

        cached = self._filter_text_cache[row]
        if cached is not None:
            return cached

        item = self._data[row]
        parts = [item.id, STATUS_LABELS.get(item.mo_info.sync_status, "")]
        if item.source_info:
            parts += [item.source_info.name or "", str(item.source_info.path)]
        parts += [item.mo_info.name, str(item.mo_info.path)]
        cached = "\n".join(p for p in parts if p).casefold()
        self._filter_text_cache[row] = cached
        return cached

    def invalidate_filter_cache(self, row: int | None = None):
        if row is None:
            self._filter_text_cache = [None] * len(self._data)
            return
        if 0 <= row < len(self._filter_text_cache):
            self._filter_text_cache[row] = None

    def sort_value(self, row: int) -> Any:
        """(状态优先级, 名称) —— 待办永远置顶。"""
        if row < 0 or row >= len(self._data):
            return (99, "")
        item = self._data[row]
        return (
            STATUS_SORT_PRIORITY.get(item.mo_info.sync_status, 99),
            item.mo_info.name.casefold(),
        )

    # ------------------------------------------------------------------

    def refresh_row(self, row: int):
        """清除缓存并通知视图更新该行。"""
        self.invalidate_filter_cache(row)
        top_left = self.index(row, 0)
        self.dataChanged.emit(top_left, top_left)


class SyncListProxyModel(QSortFilterProxyModel):
    """左侧列表的过滤代理:搜索文本 + 状态 chip 双条件。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._filter_text = ""
        self._status_filter: SyncStatus | None = None
        self.setDynamicSortFilter(True)

    def set_filter_text(self, text: str):
        normalized = text.strip().casefold()
        if self._filter_text == normalized:
            return
        self._filter_text = normalized
        self.invalidateFilter()

    def set_status_filter(self, status: SyncStatus | None):
        if self._status_filter == status:
            return
        self._status_filter = status
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, SyncListModel):
            return True

        if self._status_filter is not None:
            item = model.item_at(source_row)
            if item is None or item.mo_info.sync_status != self._status_filter:
                return False

        if self._filter_text:
            return self._filter_text in model.filter_text(source_row)
        return True

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, SyncListModel):
            return super().lessThan(left, right)
        return model.sort_value(left.row()) < model.sort_value(right.row())
