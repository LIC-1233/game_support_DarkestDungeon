"""右侧详情面板:选中 mod 的完整信息与操作。"""

from datetime import datetime

from PyQt6.QtCore import Qt, QThreadPool, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QImage, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..utils.image_utils import make_pixmap_grayscale
from . import theme
from .data import ModSyncInfo2, SyncStatus
from .models import STATUS_LABELS
from .workers import IconLoaderRunnable, IconLoaderSignals


def _time_str(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _friendly_time(ts: int | None) -> str:
    """时间人性化:"3 天前";tooltip 由调用方显示绝对时间。"""
    if not ts:
        return "—"
    delta = datetime.now().timestamp() - ts
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return f"{int(delta // 60)} 分钟前"
    if delta < 86400:
        return f"{int(delta // 3600)} 小时前"
    if delta < 86400 * 30:
        return f"{int(delta // 86400)} 天前"
    return _time_str(ts)


class DetailIconLabel(QLabel):
    """详情面板图标位:异步加载,带请求序号防止快速切换时旧图覆盖新图。"""

    def __init__(self, size: int = 96, parent=None):
        super().__init__(parent)
        self._size = size
        self._seq = 0
        self._grayscale = False
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._pool = QThreadPool(self)
        self._signals = IconLoaderSignals()
        self._signals.finished.connect(self._on_loaded)
        self._show_placeholder()

    def load(self, icon_path, grayscale: bool = False):
        self._grayscale = grayscale
        if not icon_path:
            self._seq += 1  # 使在途请求过期
            self._show_placeholder()
            return
        self._seq += 1
        self._pool.start(
            IconLoaderRunnable(
                self._seq, icon_path, True, self._signals, (self._size, self._size)
            )
        )

    def _show_placeholder(self):
        t = theme.current()
        self.setPixmap(QPixmap())
        self.setText("◇")
        self.setStyleSheet(f"color: {t.text_muted}; font-size: 40px;")

    def _on_loaded(self, seq: int, is_target_side: bool, image: QImage):
        if seq != self._seq:
            return  # 过期请求(用户已切到别的 mod)
        pixmap = QPixmap.fromImage(image) if not image.isNull() else QPixmap()
        if self._grayscale:
            pixmap = make_pixmap_grayscale(pixmap)
        if pixmap.isNull():
            self._show_placeholder()
        else:
            self.setText("")
            self.setStyleSheet("")
            self.setPixmap(pixmap)


class DetailPanel(QWidget):
    """主从布局的"从":展示选中 ModSyncInfo2 的全部已知信息。"""

    sync_clicked = pyqtSignal(object)  # ModSyncInfo2,请求执行同步/更新/升级

    ACTION_LABELS = {
        SyncStatus.SYNCABLE: "同步到 MO2",
        SyncStatus.UPDATEABLE: "更新",
        SyncStatus.OUTDATED: "升级结构",
        SyncStatus.SYNCED: "重新同步",
        SyncStatus.SYNCFAILED: "重试同步",
    }

    META_KEYS = {
        "id": "ID",
        "time_source": "源更新时间",
        "time_local": "本地时间",
        "files": "待同步内容",
        "path_source": "源路径",
        "path_target": "目标路径",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._item: ModSyncInfo2 | None = None
        self._file_count_cache: dict[str, int] = {}
        self._build_ui()

    def _build_ui(self):
        # 结构:滚动内容区(图标/名称/元数据/描述)+ 钉在底部的操作按钮。
        # 内容再长也只在滚动区里滚,不会撑大面板/窗口(修复 wordWrap 标签
        # 把面板最小高度顶到 1843px 的问题),按钮始终可见。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        # 头部:双图标 + 名称
        head = QHBoxLayout()
        head.setSpacing(16)
        self.icon_source = DetailIconLabel(96)
        self.arrow = QLabel("⟶")
        self.arrow.setObjectName("subtitle")
        self.icon_target = DetailIconLabel(96)
        head.addWidget(self.icon_source)
        head.addWidget(self.arrow)
        head.addWidget(self.icon_target)

        title_box = QVBoxLayout()
        title_box.setSpacing(4)
        self.lbl_name = QLabel("未选择 Mod")
        self.lbl_name.setObjectName("serif")
        self.lbl_name.setWordWrap(True)
        self.lbl_source_name = QLabel("")
        self.lbl_source_name.setObjectName("secondary")
        self.lbl_source_name.setWordWrap(True)
        title_box.addWidget(self.lbl_name)
        title_box.addWidget(self.lbl_source_name)
        head.addLayout(title_box, 1)
        layout.addLayout(head)

        # 状态药丸
        self.lbl_pill = QLabel("—")
        self.lbl_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_pill, 0, Qt.AlignmentFlag.AlignLeft)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(line)

        # 信息网格
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        self._rows: dict[str, QLabel] = {}
        for i, (key, label) in enumerate(self.META_KEYS.items()):
            k = QLabel(label)
            k.setObjectName("muted")
            v = QLabel("—")
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(k, i, 0)
            grid.addWidget(v, i, 1)
            self._rows[key] = v
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        # 描述
        self.lbl_desc_title = QLabel("描述")
        self.lbl_desc_title.setObjectName("muted")
        self.lbl_desc = QLabel("")
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.lbl_desc_title)
        layout.addWidget(self.lbl_desc)
        layout.addStretch(1)  # 内容不足时把留白压到底部

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        # 操作按钮:钉在滚动区外,不随内容滚动
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(16, 0, 16, 12)
        btn_row.addStretch()
        self.btn_workshop = QPushButton("打开工坊页面")
        self.btn_workshop.clicked.connect(self._on_open_workshop)
        self.btn_action = QPushButton("同步")
        self.btn_action.setObjectName("primary")
        self.btn_action.setFixedHeight(34)
        self.btn_action.clicked.connect(self._on_action)
        btn_row.addWidget(self.btn_workshop)
        btn_row.addWidget(self.btn_action)
        outer.addLayout(btn_row)

        self.setMinimumWidth(340)  # 容纳双图标 + 名称列

    # ------------------------------------------------------------------
    def show_item(self, item: ModSyncInfo2 | None):
        self._item = item

        if item is None:
            self.lbl_name.setText("未选择 Mod")
            self.lbl_source_name.setText("")
            self._set_pill(None)
            for v in self._rows.values():
                v.setText("—")
                v.setToolTip("")
            self.lbl_desc.setText("")
            self.lbl_desc_title.hide()
            self.lbl_desc.hide()
            self.icon_source.load(None)
            self.icon_target.load(None)
            self.btn_action.setEnabled(False)
            self.btn_workshop.hide()
            return

        mo = item.mo_info
        src = item.source_info
        status = mo.sync_status

        self.lbl_name.setText(mo.name)
        self.lbl_source_name.setText(src.name if src else "")
        self._set_pill(status)

        self._rows["id"].setText(item.id)
        self._set_time_row("time_source", src.timeupdated if src else None)
        self._set_time_row("time_local", mo.timeupdated)
        self._set_pending_files_row(item, status)
        self._rows["path_source"].setText(str(src.path) if src else "—")
        self._rows["path_target"].setText(str(mo.path))

        desc = (src.description if src else None) or mo.description or ""
        self.lbl_desc.setText(desc)
        self.lbl_desc_title.setVisible(bool(desc))
        self.lbl_desc.setVisible(bool(desc))

        self.icon_source.load(src.icon if src else None)
        self.icon_target.load(mo.icon, grayscale=status == SyncStatus.SYNCABLE)

        self.btn_action.setText(self.ACTION_LABELS.get(status, "同步"))
        self.btn_action.setEnabled(True)

        # 工坊链接:仅数字工坊 ID(mod 的 item.id 对工坊 mod 即工坊 ID)
        workshop_id = item.id if item.id and item.id.isdigit() else None
        self.btn_workshop.setVisible(workshop_id is not None)

    def _set_time_row(self, key: str, ts: int | None):
        label = self._rows[key]
        label.setText(_friendly_time(ts))
        label.setToolTip(_time_str(ts) if ts else "")

    def _set_pending_files_row(self, item: ModSyncInfo2, status: SyncStatus):
        """同步量预告:待同步/有更新时统计源目录文件数(带缓存)。

        就绪/失败态不统计,避免每次选中都扫盘。
        """
        label = self._rows["files"]
        if status in (SyncStatus.SYNCED, SyncStatus.SYNCFAILED) or not item.source_info:
            label.setText("—")
            return
        src = item.source_info.path
        cached = self._file_count_cache.get(str(src))
        if cached is None:
            try:
                cached = sum(1 for f in src.rglob("*") if f.is_file())
                self._file_count_cache[str(src)] = cached
            except OSError:
                cached = 0
        label.setText(f"{cached} 个文件")

    def _set_pill(self, status: SyncStatus | None):
        if status is None:
            self.lbl_pill.setText("—")
            self.lbl_pill.setStyleSheet("")
            return
        t = theme.current()
        color = t.status.get(status)
        text = STATUS_LABELS.get(status, status.name)
        if color is None:
            self.lbl_pill.setText(text)
            return
        self.lbl_pill.setText(f"  {text}  ")
        self.lbl_pill.setStyleSheet(
            f"color: {color.fg}; background-color: {color.bg};"
            f"border: 1px solid {color.fg}; border-radius: 13px;"
            "font-weight: bold; padding: 2px 8px;"
        )

    # ------------------------------------------------------------------
    def _on_action(self):
        if self._item is not None:
            self.sync_clicked.emit(self._item)

    def _on_open_workshop(self):
        if self._item is None or not self._item.id:
            return
        QDesktopServices.openUrl(
            QUrl(
                "https://steamcommunity.com/sharedfiles/filedetails/"
                f"?id={self._item.id}"
            )
        )

    def refresh_theme(self):
        """主题切换后重刷(配色是动态生成的)。"""
        if self._item is not None:
            self.show_item(self._item)
        else:
            # 空态占位符颜色也来自主题
            self.icon_source.load(None)
            self.icon_target.load(None)
