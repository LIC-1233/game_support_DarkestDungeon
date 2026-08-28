"""主题系统:design tokens + QSS 生成 + DWM 暗色标题栏。

两套主题:
- DARK(默认):Darkest Dungeon 哥特暗色 —— 近黑暖褐底、羊皮纸文字、
  血红主色、黄铜点缀、烛光橙 hover。
- LIGHT(备用):现代浅色,同一套 tokens 骨架。

约定:
- 所有颜色/字体/圆角只从这里取,禁止在控件代码里写死十六进制色值;
- 状态色永远"颜色 + 形状"双编码(药丸加图标、列表行加色条),色盲安全。
"""

import sys
from dataclasses import dataclass, field

from .data import SyncStatus


@dataclass(frozen=True)
class StatusColor:
    """状态的三件套配色:药丸前景/药丸底色/行级色条(色条同前景)。"""

    fg: str
    bg: str


@dataclass(frozen=True)
class Theme:
    # --- 基底 ---
    window_bg: str  # 窗口背景
    panel_bg: str  # 面板/输入框/列表背景
    panel_hover: str  # 悬停
    panel_selected: str  # 选中
    border: str  # 普通描边
    border_strong: str  # 强调描边(暗金/品牌)

    # --- 文字 ---
    text_primary: str
    text_secondary: str
    text_muted: str

    # --- 品牌 ---
    accent: str  # 主色(主按钮)
    accent_hover: str
    accent_text: str  # 主按钮上的文字
    gold: str  # 点缀(焦点、hover 描边)

    # --- 字体 ---
    font_family: str = ""  # 正文
    title_font_family: str = ""  # 标题(衬线)

    # --- 状态 ---
    status: dict = field(default_factory=dict)  # SyncStatus -> StatusColor
    is_dark: bool = True  # 决定 DWM 标题栏是否用暗色

    # ------------------------------------------------------------------

    def pill_style(self, status: SyncStatus) -> str:
        """状态药丸的内联 QSS(详情面板等动态控件用)。"""
        c = self.status.get(status, StatusColor(self.text_secondary, self.panel_bg))
        return (
            f"color: {c.fg}; background-color: {c.bg};"
            f"border: 1px solid {c.fg};"
            "border-radius: 11px; font-weight: bold;"
        )

    def qss(self) -> str:
        """整套应用级 QSS(SyncUI 与各对话框共用)。"""
        return f"""
        * {{
            font-family: '{self.font_family}';
        }}
        QWidget {{ background-color: {self.window_bg}; }}
        QLabel {{ background-color: transparent; color: {self.text_primary}; }}
        QLabel[role="title"] {{
            font-family: '{self.title_font_family}';
            font-size: 24px; font-weight: bold; letter-spacing: 2px;
        }}
        QLabel[role="subtitle"] {{
            color: {self.text_secondary};
            font-size: 12px; letter-spacing: 4px;
        }}
        QLabel[role="muted"] {{ color: {self.text_muted}; }}
        QLabel[role="secondary"] {{ color: {self.text_secondary}; }}
        QLabel[role="serif"] {{
            font-family: '{self.title_font_family}';
            font-size: 17px; font-weight: bold;
        }}

        QPushButton {{
            background-color: {self.panel_bg};
            color: {self.text_primary};
            border: 1px solid {self.border};
            border-radius: 4px;
            padding: 6px 14px;
        }}
        QPushButton:hover {{
            background-color: {self.panel_hover};
            border-color: {self.gold};
        }}
        QPushButton:pressed {{ background-color: {self.panel_selected}; }}
        QPushButton:disabled {{
            color: {self.text_muted}; border-color: {self.border}; }}

        QPushButton#primary {{
            background-color: {self.accent};
            color: {self.accent_text};
            border: 1px solid {self.accent};
            font-weight: bold;
        }}
        QPushButton#primary:hover {{
            background-color: {self.accent_hover};
            border-color: {self.accent_hover};
        }}
        QPushButton#primary:disabled {{
            background-color: {self.panel_bg};
            color: {self.text_muted}; }}

        /* 状态过滤 chip */
        QPushButton#chip {{
            background-color: transparent;
            color: {self.text_secondary};
            border: 1px solid {self.border};
            border-radius: 11px;
            padding: 2px 10px;
            font-size: 12px;
        }}
        QPushButton#chip:hover {{
            border-color: {self.gold}; color: {self.text_primary}; }}
        QPushButton#chip:checked {{
            background-color: {self.panel_selected};
            color: {self.text_primary};
            border-color: {self.gold};
            font-weight: bold;
        }}

        QLineEdit {{
            background-color: {self.panel_bg};
            color: {self.text_primary};
            border: 1px solid {self.border};
            border-radius: 4px;
            padding: 5px 10px;
            selection-background-color: {self.accent};
        }}
        QLineEdit:focus {{ border-color: {self.gold}; }}

        QListView {{
            background-color: {self.panel_bg};
            border: 1px solid {self.border};
            border-radius: 6px;
            outline: 0;
        }}
        QListView::item {{ border-radius: 4px; }}

        QProgressBar {{
            background-color: {self.panel_bg};
            border: 1px solid {self.border};
            border-radius: 4px;
            text-align: center;
            color: {self.text_primary};
        }}
        QProgressBar::chunk {{
            background-color: {self.accent};
            border-radius: 3px;
        }}

        QScrollBar:vertical {{
            background: transparent; border: none; width: 10px; margin: 0;
        }}
        QScrollBar::handle:vertical {{
            background: {self.border_strong};
            min-height: 24px; border-radius: 5px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical:hover {{ background: {self.gold}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar:horizontal {{
            background: transparent; border: none; height: 10px; margin: 0;
        }}
        QScrollBar::handle:horizontal {{
            background: {self.border_strong};
            min-width: 24px; border-radius: 5px;
            margin: 2px;
        }}
        QScrollBar::handle:horizontal:hover {{ background: {self.gold}; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

        QMenu {{
            background-color: {self.panel_bg};
            border: 1px solid {self.border_strong};
            padding: 4px;
        }}
        QMenu::item {{
            padding: 6px 24px; border-radius: 4px;
            color: {self.text_primary}; }}
        QMenu::item:selected {{ background-color: {self.panel_selected}; }}
        QMenu::separator {{ height: 1px; background: {self.border}; margin: 4px 8px; }}

        QToolTip {{
            background-color: {self.panel_hover};
            color: {self.text_primary};
            border: 1px solid {self.border_strong};
            padding: 4px 8px;
        }}

        QSplitter::handle {{ background-color: {self.border}; }}
        QSplitter::handle:horizontal {{ width: 2px; }}

        QScrollArea {{ background: transparent; border: none; }}
        QFrame[frameShape="4"] {{ color: {self.border}; }}  /* HLine 分隔线 */

        QMessageBox {{ background-color: {self.window_bg}; }}
        QDialog {{ background-color: {self.window_bg}; }}

        /* Toast */
        QLabel#toast {{
            background-color: {self.panel_hover};
            color: {self.text_primary};
            border: 1px solid {self.border_strong};
            border-radius: 6px;
            padding: 8px 16px;
            font-size: 13px;
        }}
        """


# ---------------------------------------------------------------------------
# DD 哥特暗色(默认)
# ---------------------------------------------------------------------------

DARK = Theme(
    window_bg="#131110",
    panel_bg="#1E1813",
    panel_hover="#28211A",
    panel_selected="#322A20",
    border="#3D3226",
    border_strong="#4A3B2A",
    text_primary="#E8DCC0",
    text_secondary="#A89878",
    text_muted="#6E6250",
    accent="#A63737",
    accent_hover="#C0392B",
    accent_text="#F5EBD8",
    gold="#C9A253",
    status={
        SyncStatus.SYNCABLE: StatusColor("#E09B2D", "#3A2C14"),  # 烛光橙:待办
        SyncStatus.UPDATEABLE: StatusColor("#C9A253", "#332913"),  # 黄铜:有奖励
        SyncStatus.OUTDATED: StatusColor("#B0722D", "#2E2211"),  # 陈铜:旧版
        SyncStatus.SYNCED: StatusColor("#8A7B62", "#26211B"),  # 骨灰:平静
        SyncStatus.SYNCFAILED: StatusColor("#D4574E", "#3A1815"),  # 血红:失败
    },
    font_family="Microsoft YaHei UI",
    title_font_family="Noto Serif SC, Source Han Serif SC, SimSun, serif",
    is_dark=True,
)

# ---------------------------------------------------------------------------
# 现代浅色(备用)
# ---------------------------------------------------------------------------

LIGHT = Theme(
    window_bg="#F5F3EF",
    panel_bg="#FFFFFF",
    panel_hover="#EFEAE0",
    panel_selected="#E8E1D2",
    border="#DDD5C5",
    border_strong="#C4B899",
    text_primary="#2A2520",
    text_secondary="#6B6155",
    text_muted="#A39A8C",
    accent="#8C2B2B",
    accent_hover="#A63737",
    accent_text="#FFFFFF",
    gold="#9A7B3F",
    status={
        SyncStatus.SYNCABLE: StatusColor("#B45309", "#FDF3E3"),
        SyncStatus.UPDATEABLE: StatusColor("#8A6D1A", "#F8F1DC"),
        SyncStatus.OUTDATED: StatusColor("#92600A", "#FAF0E0"),
        SyncStatus.SYNCED: StatusColor("#6B7280", "#F1F1F0"),
        SyncStatus.SYNCFAILED: StatusColor("#DC2626", "#FDECEC"),
    },
    font_family="Microsoft YaHei UI",
    title_font_family="Noto Serif SC, Source Han Serif SC, SimSun, serif",
    is_dark=False,
)

THEMES = {"dark": DARK, "light": LIGHT}

_current: Theme = DARK


def current() -> Theme:
    return _current


def set_theme(name: str) -> None:
    global _current
    _current = THEMES.get(name, DARK)


def apply_dark_title_bar(widget) -> None:
    """Windows 10 1809+ 把原生标题栏切到暗色,与暗主题窗口配套。"""
    if sys.platform != "win32":
        return
    import ctypes

    hwnd = int(widget.winId())
    # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (旧系统为 19,两者都试)
    for attr in (20, 19):
        value = ctypes.c_int(1 if current().is_dark else 0)
        if (
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
            )
            == 0
        ):
            break
