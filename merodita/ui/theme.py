"""界面配色与样式表。"""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QFont, QPalette

DEFAULT_FONT_FAMILY = "Microsoft YaHei UI"
DEFAULT_FONT_SIZE = 13
MIN_FONT_SIZE = 9
MAX_FONT_SIZE = 16

DEFAULT_THEME = "mist_blue"
DEFAULT_STYLE = "modern"
STYLE_OPTIONS = [("modern", "现代"), ("classic", "经典")]
THEME_OPTIONS = [
    ("mist_blue", "雾蓝（默认）"),
    ("mist_rose", "柔霞"),
    ("mist_navy", "暗蓝"),
    ("mist_violet", "暗紫"),
    ("blue", "海蓝"),
    ("red", "酒红"),
    ("orange", "暖橙"),
    ("yellow", "奶油黄"),
    ("green", "鼠尾草绿"),
    ("cyan", "墨青"),
    ("indigo", "午夜靛"),
    ("purple", "香芋紫"),
    ("gray", "炭灰"),
]

_BLUE_PALETTE = {
    "ink": "#0B1B2B",
    "topbar": "#0F2236",
    "sidebar": "#1A3550",
    "sidebar_alt": "#2D5A7C",
    "footer": "#0F2236",
    "paper": "#1A3550",
    "paper_light": "#F4F8FC",
    "card": "#FFFFFF",
    "text": "#F4F8FC",
    "text_muted": "#A9C0DA",
    "text_dark": "#10263A",
    "text_dark_muted": "#3F5E7D",
    "border": "#2D5A7C",
    "border_light": "#3A6BAA",
    "accent": "#7C9CC0",
    "accent_hover": "#93B0D0",
    "accent_text": "#0F2236",
    "teal": "#7C9CC0",
    "danger": "#D08B9A",
    "wave": "#6E92B5",
    "panel": "#142B43",
    "light_accent": "#DCE8F5",
    "text_strong": "#EAF2FA",
    "disabled_text": "#5D7790",
    "disabled_bg": "#132A40",
    "disabled_border": "#1F4160",
    "danger_bg": "#33202D",
    "danger_border": "#8A5365",
    "danger_hover_border": "#B06F82",
    "danger_text": "#E6B4C1",
    "close_hover": "#B24E60",
    "warning": "#E0B36B",
    "menu_separator": "#C6D7E8",
    "menu_disabled": "#7088A2",
    "white": "#FFFFFF",
    "row_hover": "#DCE8F5",
    "segment_neutral": "#627D99",
}

_THEME_BASES = {
    "mist_blue": ("#E8F0F8", "#CEE5F7", "#DAD8F4", "#205DBC"),
    "mist_rose": ("#F6EDEA", "#F0CCD5", "#E1D4ED", "#983856"),
    "mist_navy": ("#172235", "#283F59", "#343A55", "#A2CBF4"),
    "mist_violet": ("#262236", "#413651", "#343650", "#D5BAEE"),
    "blue": ("#1A3550", "#2D5A7C", "#3A6BAA", "#7C9CC0"),
    "red": ("#4D161E", "#7D2935", "#A83E4C", "#CF828C"),
    "orange": ("#542412", "#8C4121", "#BD5F33", "#DFA07C"),
    "yellow": ("#5C4308", "#7A5B14", "#B5892E", "#DFC17B"),
    "green": ("#163828", "#2A5E45", "#3E8563", "#84B89E"),
    "cyan": ("#13363B", "#225D66", "#33838F", "#7EB8C0"),
    "indigo": ("#1D214A", "#31397A", "#4A54A6", "#8C94CF"),
    "purple": ("#331B42", "#55316B", "#784A94", "#B091C4"),
    "gray": ("#181A1C", "#3A3E42", "#686E75", "#B2B8BE"),
}


def _mix(first: str, second: str, amount: float) -> str:
    a = QColor(first)
    b = QColor(second)
    amount = max(0.0, min(1.0, amount))
    values = (
        round(a.red() * (1.0 - amount) + b.red() * amount),
        round(a.green() * (1.0 - amount) + b.green() * amount),
        round(a.blue() * (1.0 - amount) + b.blue() * amount),
    )
    return "#%02X%02X%02X" % values


def _mist_palette(name: str) -> dict[str, str]:
    base, glow, shade, accent = _THEME_BASES[name]
    if name in {"mist_navy", "mist_violet"}:
        text = "#E9EFF9" if name == "mist_navy" else "#F3ECF8"
        muted = _mix(text, base, 0.24)
        return dict(
            _BLUE_PALETTE, mist=name, ink=base, topbar=base, sidebar=base, footer=base,
            paper=base, panel=_mix(base, glow, 0.45), card="#EAEDF2F7", sidebar_alt=glow,
            text=text, text_strong=text, text_muted=muted, border=_mix(base, text, 0.18),
            border_light=shade, accent=accent, accent_hover=_mix(accent, text, 0.25),
            accent_text=base, teal=accent, wave="#85CABB" if name == "mist_navy" else "#A6C4EF",
            disabled_text="#A4ABB9", disabled_bg=base, disabled_border=glow,
            light_accent="#EDF1F7", current_track=accent, transport=text,
            effect_on="#365D90", effect_text="#F0F6FF", row_hover=glow,
        )
    text = "#1C2B40" if name == "mist_blue" else "#332739"
    muted = _mix(text, base, 0.245)
    return dict(
        _BLUE_PALETTE, mist=name, ink="#F6F9FC", topbar=base, sidebar=base, footer=base,
        paper=base, panel="#EFF9FDFF", card="#D9FFFFFF", sidebar_alt=glow,
        text=text, text_strong=text, text_muted=muted, text_dark=text,
        text_dark_muted=muted, border=_mix(base, text, 0.13), border_light=shade,
        accent=accent, accent_hover=_mix(accent, text, 0.25), accent_text="#FFFFFF",
        teal=accent, wave="#086B65" if name == "mist_blue" else "#585599",
        disabled_text="#717987", disabled_bg="#EDF1F5", disabled_border="#DFE6EF",
        danger="#A13350", danger_bg="#FBE8ED", danger_border="#E9BDCA",
        danger_text="#942E45", warning="#914600", light_accent="#FBFCFF",
        menu_separator=shade, row_hover=glow, segment_neutral="#718295",
        transport=text, current_track=accent, effect_on="#2765B7", effect_text="#FFFFFF",
    )


def _classic_palette(name: str) -> dict[str, str]:
    if name == "blue":
        return dict(_BLUE_PALETTE)
    dark, mid, strong, accent = _THEME_BASES[name]
    ink = _mix(dark, "#000000", 0.35)
    topbar = _mix(dark, "#000000", 0.28)
    light_accent = _mix(accent, "#FFFFFF", 0.68)
    return {
        "ink": ink,
        "topbar": topbar,
        "sidebar": dark,
        "sidebar_alt": mid,
        "footer": topbar,
        "paper": dark,
        "paper_light": "#F4F8FC",
        "card": "#FFFFFF",
        "text": "#F4F8FC",
        "text_muted": accent,
        "text_dark": _mix(dark, "#000000", 0.55),
        "text_dark_muted": _mix(mid, "#000000", 0.28),
        "border": mid,
        "border_light": strong,
        "accent": accent,
        "accent_hover": _mix(accent, "#FFFFFF", 0.20),
        "accent_text": topbar,
        "teal": accent,
        "danger": "#D08B9A",
        "wave": _mix(strong, accent, 0.45),
        "panel": _mix(dark, "#000000", 0.18),
        "light_accent": light_accent,
        "text_strong": _mix(accent, "#FFFFFF", 0.78),
        "disabled_text": _mix(mid, accent, 0.55),
        "disabled_bg": _mix(dark, "#000000", 0.38),
        "disabled_border": _mix(dark, mid, 0.65),
        "danger_bg": "#33202D",
        "danger_border": "#8A5365",
        "danger_hover_border": "#B06F82",
        "danger_text": "#E6B4C1",
        "close_hover": "#B24E60",
        "warning": "#F0A206" if name == "yellow" else "#E0B36B",
        "menu_separator": _mix(accent, "#FFFFFF", 0.55),
        "menu_disabled": _mix(accent, "#10263A", 0.50),
        "white": "#FFFFFF",
        "row_hover": light_accent,
        "segment_neutral": _mix(mid, "#627D99", 0.50),
    }


def _theme_palette(name: str, style: str = DEFAULT_STYLE) -> dict[str, str]:
    """Keep color choice independent from the layout flag used by custom painters."""
    name = name if name in _THEME_BASES else DEFAULT_THEME
    if name.startswith("mist_"):
        palette = _mist_palette(name)
        if style == "classic":
            palette.pop("mist")
            palette["card"] = "#FFFFFF"
        return palette

    palette = _classic_palette(name)
    if style == "classic":
        return palette

    # Retain the original hue while compressing the contrast of the gradient
    # stops. The muted and accent inks must remain readable over all stops.
    dark, mid, strong, accent = _THEME_BASES[name]
    base = _mix(dark, "#141A25", 0.42)
    glow = _mix(base, mid, 0.52)
    shade = _mix(base, strong, 0.31)
    text = _mix("#F5F7FC", accent, 0.09)
    accent = _mix(accent, "#FFFFFF", 0.39)
    return dict(
        palette, mist=name, ink=base, topbar=base, sidebar=base, footer=base,
        paper=base, panel=_mix(base, glow, 0.40), sidebar_alt=glow,
        border=_mix(base, text, 0.18), border_light=shade,
        text=text, text_strong=text, text_muted=_mix(text, base, 0.21),
        accent=accent, accent_text=base, accent_hover=_mix(accent, text, 0.25),
        current_track=accent, transport=text, effect_on="#365D90", effect_text="#F0F6FF",
        wave=_mix(mid, "#BFE6E2", 0.81), teal=accent, row_hover=glow,
        disabled_text="#A4ABB9", disabled_bg=base, disabled_border=glow,
        warning="#F1C992",
    )


def _segment_colors(name: str) -> list[str]:
    if name.startswith("mist_"):
        return ["#5794EC", "#54BBAD", "#A388E0", "#E39C78", "#DC87A7", "#83A7BC"]
    if name == "blue":
        return [
            "#7C9CC0",
            "#3A6BAA",
            "#5B86BC",
            "#2D5A7C",
            "#9DB9D6",
            "#4D7CB8",
            "#6D93C4",
            "#89A9CD",
        ]
    palette = _classic_palette(name)
    accent = palette["accent"]
    strong = palette["border_light"]
    mid = palette["sidebar_alt"]
    return [
        accent,
        strong,
        _mix(accent, strong, 0.45),
        mid,
        _mix(accent, "#FFFFFF", 0.40),
        _mix(strong, accent, 0.20),
        _mix(accent, mid, 0.35),
        _mix(accent, "#FFFFFF", 0.25),
    ]


def theme_label(name: str) -> str:
    for key, label in THEME_OPTIONS:
        if key == name:
            return label
    return THEME_OPTIONS[0][1]


COLORS = _theme_palette(DEFAULT_THEME)
SEGMENT_COLORS = _segment_colors(DEFAULT_THEME)


def is_light_theme() -> bool:
    return QColor(COLORS["topbar"]).lightnessF() > 0.5

def combo_popup_style() -> str:
    dark = bool(COLORS.get("mist")) and not is_light_theme()
    surface = COLORS["panel"] if dark else COLORS["paper_light"]
    text = COLORS["text"] if dark else COLORS["text_dark"]
    hover = COLORS["sidebar_alt"] if dark else COLORS["light_accent"]
    return f"""
QListView {{
    background-color: {surface};
    color: {text};
    border: 1px solid {COLORS['accent']};
    outline: 0;
    padding: 4px;
}}
QListView::item {{
    color: {text};
    background-color: {surface};
    padding: 7px 9px;
}}
QListView::item:selected {{
    background-color: {COLORS['accent']};
    color: {COLORS['accent_text']};
}}
QListView::item:hover {{
    background-color: {hover};
    color: {text};
}}
"""


def segment_color(target_id: int | None) -> QColor:
    if target_id is None:
        return QColor(COLORS["segment_neutral"])
    return QColor(SEGMENT_COLORS[int(target_id) % len(SEGMENT_COLORS)])


def load_ui_font(settings_path: Path | str) -> tuple[str, int]:
    settings = QSettings(str(settings_path), QSettings.IniFormat)
    family = str(settings.value("ui/font_family", DEFAULT_FONT_FAMILY) or DEFAULT_FONT_FAMILY)
    try:
        size = int(settings.value("ui/font_size", DEFAULT_FONT_SIZE))
    except (TypeError, ValueError):
        size = DEFAULT_FONT_SIZE
    return family.strip() or DEFAULT_FONT_FAMILY, max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, size))


def load_ui_theme(settings_path: Path | str) -> str:
    settings = QSettings(str(settings_path), QSettings.IniFormat)
    # 2.x installations could have saved other preferences but never selected a theme.
    fallback = "blue" if any(k != "ui/style" for k in settings.allKeys()) else DEFAULT_THEME
    theme = str(settings.value("ui/theme", fallback) or DEFAULT_THEME)
    return theme if theme in _THEME_BASES else DEFAULT_THEME


def load_ui_style(settings_path: Path | str) -> str:
    settings = QSettings(str(settings_path), QSettings.IniFormat)
    style = str(settings.value("ui/style", DEFAULT_STYLE))
    return style if style in dict(STYLE_OPTIONS) else DEFAULT_STYLE


_STYLE_TOKENS = {
    "#0B1B2B": "ink",
    "#0F2236": "topbar",
    "#10263A": "text_dark",
    "#132A40": "disabled_bg",
    "#142B43": "panel",
    "#1A3550": "sidebar",
    "#1F4160": "disabled_border",
    "#2D5A7C": "sidebar_alt",
    "#33202D": "danger_bg",
    "#3A6BAA": "border_light",
    "#3F5E7D": "text_dark_muted",
    "#5D7790": "disabled_text",
    "#627D99": "segment_neutral",
    "#6E92B5": "wave",
    "#7088A2": "menu_disabled",
    "#7C9CC0": "accent",
    "#8A5365": "danger_border",
    "#93B0D0": "accent_hover",
    "#A9C0DA": "text_muted",
    "#B06F82": "danger_hover_border",
    "#B24E60": "close_hover",
    "#C6D7E8": "menu_separator",
    "#D08B9A": "danger",
    "#DCE8F5": "light_accent",
    "#E0B36B": "warning",
    "#E6B4C1": "danger_text",
    "#EAF2FA": "text_strong",
    "#F4F8FC": "text",
    "#FFFFFF": "white",
}


_MIST_COMMON = """
QWidget#PlayerSurface {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0.85,
        stop:0 @base, stop:0.32 @glow, stop:0.64 @base, stop:1 @shade);
}
QWidget#Stage, QWidget#TopBar, QWidget#SidebarHolder { background: transparent; border: none; }
QWidget#LibrarySidebar, QWidget#Sidebar, QWidget#Footer { border-radius: 19px; margin: 5px; }
QLabel#Brand { font-family: "Segoe UI"; font-size: 23px; }
QLabel#BrandSub { font-size: 13px; letter-spacing: 0px; color: @muted; }
QWidget#Stage QLabel#Overline { color: @ink; font-size: 14px; font-weight: 600; }
QWidget#Stage QLabel#StageHint { color: @accent; }
QWidget#Stage QWidget#AlbumTile QLabel#CardTitle { font-size: 21px; }
QWidget#Stage QLabel#CardSub, QWidget#Sidebar QLabel#SideMuted { color: @muted; }
QWidget#TopBar QPushButton#TopBarButton, QWidget#TopBar QPushButton#SidebarToggle,
QWidget#TopBar QPushButton#AccentButton, QWidget#Sidebar QPushButton#CurveLink {
    background: transparent; border: none; color: @ink; font-weight: 600;
}
QWidget#TopBar QPushButton#TopBarButton:checked {
    color: @accent; font-weight: 700; border-bottom: 2px solid @accent;
}
QWidget#Sidebar QPushButton#CurveLink, QWidget#TopBar QPushButton#TopBarButton:hover,
QWidget#TopBar QPushButton#AccentButton:hover, QWidget#TopBar QPushButton#SidebarToggle:hover { color: @accent; }
QWidget#Sidebar QPushButton#CurveLink:disabled { color: @muted; }
QWidget#Sidebar QLabel#SideTitle, QWidget#LibrarySidebar QLabel#SideTitle { font-size: 17px; }
QPushButton#TransportButton { border: none; background: transparent; }
QPushButton#StageLink:hover, QTabBar::tab:hover { color: @accent; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: @muted; }
QSlider::handle:horizontal { background: @accent; }
QWidget#TopBar QPushButton#WindowCloseButton:hover { color: white; background: #AB475C; }
QPlainTextEdit#LyricsEditor {
    background: rgba(222,230,255,18);
    color: @ink;
    border: 1px solid rgba(222,230,255,26);
}
QPlainTextEdit#LyricsEditor:focus { border-color: @accent; }
QPlainTextEdit#LyricsEditor { selection-background-color: @accent; selection-color: @base; }
"""

_MIST_DARK = """
QWidget#LibrarySidebar, QWidget#Sidebar, QWidget#Footer {
    background: rgba(16,20,34,100); border: 1px solid rgba(230,238,255,26);
}
QPushButton, QPushButton#GhostButton, QPushButton#ABButton,
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit {
    background: rgba(222,230,255,23); border: 1px solid rgba(222,230,255,22);
    color: @ink; border-radius: 10px; selection-color: @base;
}
QPushButton:hover, QPushButton#TransportButton:hover, QPushButton#GhostButton:hover,
QPushButton#ABButton:hover { background: rgba(223,230,255,46); border-color: transparent; }
QPushButton:checked, QPushButton#ABButton:checked, QPushButton#GhostButton:checked,
QPushButton#PlayButton, QPushButton#AccentButton { background: @accent; color: @base; border-color: transparent; }
QPushButton#PlayButton:hover, QPushButton#AccentButton:hover { background: @ink; }
QPushButton:disabled, QPushButton#GhostButton:disabled, QPushButton#AccentButton:disabled {
    background: rgba(210,220,240,10); color: #99A2B8; border-color: transparent;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: @accent; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { background: @glow; }
QMenu, QMenu::item, QComboBox QAbstractItemView, QComboBox QAbstractItemView::item { background: @base; color: @ink; }
QMenu::item:selected { background: @accent; color: @base; }
QComboBox QAbstractItemView::item:selected { background: @accent; color: @base; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: rgba(207,217,246,76); }
QFrame#PluginRail, QFrame#PluginPanel {
    background: rgba(16,20,34,110); border: 1px solid rgba(230,238,255,26); border-radius: 19px;
}
QFrame#PluginSubpanel, QFrame#PluginMetric {
    background: rgba(222,230,255,15); border: 1px solid rgba(222,230,255,22); border-radius: 13px;
}
QPushButton#PluginCard {
    background: rgba(222,230,255,18); border: 1px solid rgba(222,230,255,22); border-radius: 14px;
}
QPushButton#PluginCard:hover { background: rgba(223,230,255,40); border-color: rgba(223,230,255,45); }
QPushButton#PluginCard:checked { background: rgba(223,230,255,45); border: 2px solid @accent; }
QFrame#DeviceCard { background: rgba(222,230,255,12); border: 2px solid rgba(222,230,255,22); }
QFrame#DeviceCard[selected="true"] { background: rgba(223,230,255,36); border-color: @accent; }
QSpinBox#DeviceCardSpin, QSpinBox#DeviceIntensitySpin, QSpinBox#DeviceGlobalSpin {
    background: rgba(222,230,255,23); border: 1px solid rgba(222,230,255,22); color: @ink;
}
"""

_MIST_LIGHT = """
QWidget#LibrarySidebar, QWidget#Sidebar, QWidget#Footer {
    background: rgba(255,255,255,135); border: 1px solid rgba(255,255,255,128);
}
QPushButton, QPushButton#GhostButton, QPushButton#TopBarButton, QPushButton#SidebarToggle,
QPushButton#ABButton, QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit {
    background: rgba(255,255,255,166); border: 1px solid rgba(255,255,255,120);
    color: @ink; border-radius: 10px; selection-color: white;
}
QPushButton#TransportButton { border: none; background: transparent; }
QPushButton:hover, QPushButton#TransportButton:hover, QPushButton#GhostButton:hover,
QPushButton#TopBarButton:hover, QPushButton#SidebarToggle:hover, QPushButton#ABButton:hover {
    background: white; border-color: @glow;
}
QPushButton#StageLink:hover, QTabBar::tab:hover { color: @accent; }
QPushButton#WindowMinButton, QPushButton#WindowMaxButton, QPushButton#WindowCloseButton,
QCheckBox, QLabel#TimeLabel, QListWidget#LibraryGrid::item,
QLabel#PanelPath, QLabel#CurveSourceLabel { color: @ink; }
QPushButton:checked, QPushButton#ABButton:checked, QPushButton#GhostButton:checked,
QPushButton#AccentButton, QPushButton#PlayButton, QMenu::item:selected {
    background: @accent; color: white; border-color: @accent;
}
QPushButton#PlayButton:hover, QPushButton#AccentButton:hover { background: @ink; color: white; }
QPushButton:disabled, QPushButton#GhostButton:disabled, QPushButton#AccentButton:disabled {
    background: rgba(245,247,250,150); color: #697483; border-color: transparent;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: @accent; }
QMenu, QComboBox QAbstractItemView, QComboBox QAbstractItemView::item { background: white; color: @ink; }
QComboBox QAbstractItemView::item:selected { background: @accent; color: white; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: rgba(63,78,104,76); }
QSlider::handle:horizontal { background: @accent; }
QFrame#PluginRail, QFrame#PluginPanel {
    background: rgba(255,255,255,135); border: 1px solid rgba(255,255,255,128); border-radius: 19px;
}
QFrame#PluginSubpanel, QFrame#PluginMetric {
    background: rgba(255,255,255,120); border: 1px solid rgba(255,255,255,140); border-radius: 13px;
}
QPushButton#PluginCard {
    background: rgba(255,255,255,150); border: 1px solid rgba(255,255,255,140); border-radius: 14px;
}
QPushButton#PluginCard:hover { background: rgba(255,255,255,230); border-color: @glow; }
QPushButton#PluginCard:checked { background: rgba(255,255,255,235); border: 2px solid @accent; }
QFrame#DeviceCard { background: rgba(255,255,255,140); border: 2px solid rgba(255,255,255,140); }
QFrame#DeviceCard[selected="true"] { background: rgba(255,255,255,235); border-color: @accent; }
QPlainTextEdit#LyricsEditor {
    background: rgba(255,255,255,170); color: @ink; border: 1px solid rgba(255,255,255,140);
}
QSpinBox#DeviceCardSpin, QSpinBox#DeviceIntensitySpin, QSpinBox#DeviceGlobalSpin {
    background: rgba(255,255,255,180); border: 1px solid rgba(255,255,255,120); color: @ink;
}
"""


_CLASSIC_LIGHT = """
QMenu, QComboBox QAbstractItemView, QComboBox QAbstractItemView::item { background: white; color: @ink; }
QPushButton#WindowMinButton, QPushButton#WindowMaxButton, QPushButton#WindowCloseButton,
QPushButton#ABButton, QPushButton#GhostButton, QCheckBox, QLabel#TimeLabel,
QListWidget#LibraryGrid::item, QLabel#CurveSourceLabel, QLabel#PanelPath { color: @ink; }
QPushButton#StageLink:hover, QTabBar::tab:hover { color: @accent; }
QPushButton:checked, QPushButton#GhostButton:checked, QPushButton#AccentButton,
QPushButton#PlayButton, QMenu::item:selected, QComboBox QAbstractItemView::item:selected {
    color: white; background: @accent;
}
QPushButton#WindowCloseButton:hover { color: white; }
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit { selection-color: white; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: @muted; }
"""


def build_style_sheet(
    font_family: str, font_size: int, theme: str = DEFAULT_THEME, style: str = DEFAULT_STYLE
) -> str:
    family = (font_family or DEFAULT_FONT_FAMILY).strip().replace('"', "") or DEFAULT_FONT_FAMILY
    size = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, int(font_size)))
    scale = size / DEFAULT_FONT_SIZE
    palette = _theme_palette(theme, style)
    stylesheet = STYLE_SHEET
    for old, role in _STYLE_TOKENS.items():
        stylesheet = stylesheet.replace(old, palette[role])
    light = QColor(palette["topbar"]).lightnessF() > 0.5
    extra = ""
    if palette.get("mist"):
        extra = _MIST_COMMON + (_MIST_LIGHT if light else _MIST_DARK)
    elif light:
        extra = _CLASSIC_LIGHT
    if extra:
        for token, role in (("accent", "accent"), ("ink", "text"), ("glow", "sidebar_alt"),
                            ("shade", "border_light"), ("base", "topbar"), ("muted", "text_muted")):
            extra = extra.replace("@" + token, palette[role])
        stylesheet += extra
    stylesheet = stylesheet.replace(
        'font-family: "Microsoft YaHei UI";',
        f'font-family: "{family}";',
    )
    stylesheet = re.sub(
        r"(font-size:\s*)([0-9.]+)(px;)",
        lambda match: (
            f"{match.group(1)}"
            f"{max(1, round(float(match.group(2)) * scale))}"
            f"{match.group(3)}"
        ),
        stylesheet,
    )
    return stylesheet


def apply_ui_theme(
    app, font_family: str, font_size: int, theme: str = DEFAULT_THEME, style: str = DEFAULT_STYLE
) -> None:
    theme = theme if theme in _THEME_BASES else DEFAULT_THEME
    palette = _theme_palette(theme, style)
    COLORS.clear()
    COLORS.update(palette)
    SEGMENT_COLORS[:] = _segment_colors(theme)
    family, size = font_family, max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, int(font_size)))
    app.setFont(QFont(family, max(1, round(size * 0.75))))
    app.setStyleSheet(build_style_sheet(family, size, theme, style))
    from PySide6.QtWidgets import QComboBox, QApplication

    for widget in QApplication.allWidgets():
        if isinstance(widget, QComboBox):
            style_combo_popup(widget)


def style_combo_popup(combo) -> None:
    """同步输入框与弹层的底色和文字色，避免系统调色板覆盖应用配色。"""
    view = combo.view()
    if view is not None:
        view.setStyleSheet(combo_popup_style())
    targets = [(combo, COLORS["light_accent"])]
    if view is not None:
        targets.extend(
            [
                (view, COLORS["paper_light"]),
                (view.viewport(), COLORS["paper_light"]),
            ]
        )
    dark = bool(COLORS.get("mist")) and not is_light_theme()
    for target, background in targets:
        if dark:
            background = COLORS["panel"]
        palette = target.palette()
        for role in (QPalette.Base, QPalette.Button, QPalette.Window, QPalette.AlternateBase):
            palette.setColor(role, QColor(background))
        for role in (
            QPalette.Text,
            QPalette.WindowText,
            QPalette.ButtonText,
            QPalette.BrightText,
            QPalette.HighlightedText,
        ):
            palette.setColor(role, QColor(COLORS["text" if dark else "text_dark"]))
        palette.setColor(QPalette.Highlight, QColor(COLORS["accent"]))
        if COLORS.get("mist") or is_light_theme():
            palette.setColor(QPalette.HighlightedText, QColor(COLORS["accent_text"]))
        target.setPalette(palette)


STYLE_SHEET = """
* {
    outline: none;
}
QMainWindow, QDialog {
    background: #0B1B2B;
    color: #F4F8FC;
    font-family: "Microsoft YaHei UI";
    font-size: 13px;
}
QWidget {
    color: #F4F8FC;
}
QToolTip {
    background: #2D5A7C;
    color: #F4F8FC;
    border: 1px solid #7C9CC0;
    padding: 6px 8px;
}
QMenu {
    background: #F4F8FC;
    color: #10263A;
    border: 1px solid #7C9CC0;
    padding: 4px;
}
QMenu::item {
    padding: 6px 22px 6px 12px;
    color: #10263A;
    background: transparent;
}
QMenu::item:selected {
    background: #7C9CC0;
    color: #10263A;
}
QMenu::item:disabled {
    color: #7088A2;
}
QMenu::separator {
    height: 1px;
    background: #C6D7E8;
    margin: 4px 8px;
}

QWidget#TopBar {
    background: #0F2236;
    border-bottom: 1px solid #1A3550;
}
QLabel#Brand {
    color: #F4F8FC;
    font-family: "Palatino Linotype";
    font-size: 27px;
    font-weight: 600;
}
QLabel#BrandSub {
    color: #7C9CC0;
    font-size: 11px;
    letter-spacing: 2px;
}
QLabel#TopTitle {
    color: #A9C0DA;
    font-size: 12px;
}

QWidget#Stage {
    background: qradialgradient(cx:0.5, cy:0.36, radius:0.95, fx:0.5, fy:0.25,
        stop:0 #2D5A7C, stop:0.5 #1A3550, stop:1 #0F2236);
}
QWidget#Stage QLabel {
    color: #F4F8FC;
}
QLabel#Overline {
    color: #7C9CC0;
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 1px;
}
QLabel#CardTitle {
    color: #F4F8FC;
    font-size: 17px;
    font-weight: 600;
}
QLabel#CardSub {
    color: #A9C0DA;
    font-size: 12px;
}
QPushButton#StageLink {
    color: #7C9CC0;
    background: transparent;
    border: none;
    padding: 2px 6px;
    font-size: 12px;
}
QPushButton#StageLink:hover {
    color: #DCE8F5;
}
QLabel#StageHint {
    color: #7C9CC0;
    font-size: 12px;
}

QWidget#LibrarySidebar {
    background: #142B43;
    border-right: 1px solid #2D5A7C;
}
QWidget#LibrarySidebar QLabel {
    color: #F4F8FC;
}
QWidget#SidebarHolder {
    background: #0B1B2B;
}
QWidget#Sidebar {
    background: #1A3550;
    border-left: 1px solid #2D5A7C;
}
QWidget#Sidebar QLabel {
    color: #F4F8FC;
}
QLabel#SideOverline {
    color: #7C9CC0;
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 1px;
}
QLabel#SideTitle {
    color: #F4F8FC;
    font-size: 15px;
    font-weight: 600;
}
QLabel#SideMuted {
    color: #A9C0DA;
    font-size: 11px;
}
QLabel#SideValue {
    color: #F4F8FC;
    font-size: 13px;
}
QLabel#StatusLabel {
    color: #A9C0DA;
    font-size: 11px;
}
QLabel#StatusWarn {
    color: #E0B36B;
    font-size: 11px;
}
QFrame#SideDivider {
    background: #2D5A7C;
    max-height: 1px;
    border: none;
}

QListView#TrackList, QListWidget#TrackList {
    background: transparent;
    border: none;
    color: #F4F8FC;
    outline: none;
    padding: 0px;
}
QListView#TrackList::item, QListWidget#TrackList::item {
    border: none;
    padding: 0px;
    margin: 0px;
}
QListView#TrackList::item:selected, QListWidget#TrackList::item:selected {
    background: #2D5A7C;
    border-radius: 9px;
}

QWidget#Footer {
    background: #0F2236;
    border-top: 1px solid #1A3550;
}
QWidget#Footer QLabel {
    color: #F4F8FC;
}
QLabel#TimeLabel {
    color: #DCE8F5;
    font-size: 12px;
}
QLabel#VolumeLabel {
    color: #A9C0DA;
    font-size: 11px;
}
QLabel#RigWarning {
    color: #E0B36B;
    font-size: 11px;
}

QPushButton {
    background: #2D5A7C;
    color: #F4F8FC;
    border: 1px solid #3A6BAA;
    border-radius: 8px;
    padding: 7px 11px;
    min-height: 18px;
}
QPushButton:hover {
    background: #3A6BAA;
    border-color: #7C9CC0;
}
QPushButton:pressed {
    background: #1A3550;
}
QPushButton:checked {
    background: #7C9CC0;
    color: #0F2236;
    border-color: #7C9CC0;
}
QPushButton:disabled {
    color: #5D7790;
    background: #132A40;
    border-color: #1F4160;
}
QPushButton#AccentButton {
    background: #7C9CC0;
    color: #0F2236;
    border-color: #7C9CC0;
    font-weight: 600;
}
QPushButton#AccentButton:hover {
    background: #93B0D0;
    border-color: #93B0D0;
}
QPushButton#TopBarButton {
    background: transparent;
    border: 1px solid #3A6BAA;
    color: #F4F8FC;
    padding: 7px 12px;
}
QPushButton#TopBarButton:hover {
    background: #1A3550;
    border-color: #7C9CC0;
}
QPushButton#TopBarButton:checked {
    background: #7C9CC0;
    color: #0F2236;
    border-color: #7C9CC0;
}

QPushButton#SidebarToggle {
    background: transparent;
    border: 1px solid #3A6BAA;
    color: #EAF2FA;
    padding: 7px 10px;
}
QPushButton#SidebarToggle:hover {
    background: #2D5A7C;
}
QPushButton#GhostButton {
    background: transparent;
    border: 1px solid #3A6BAA;
    color: #DCE8F5;
    padding: 6px 9px;
}
QPushButton#GhostButton:hover {
    background: #2D5A7C;
}
QPushButton#GhostButton:checked {
    background: #7C9CC0;
    color: #0F2236;
    border-color: #7C9CC0;
}
QPushButton#DangerButton {
    background: transparent;
    border: 1px solid #8A5365;
    color: #E6B4C1;
    padding: 6px 9px;
}
QPushButton#DangerButton:hover {
    background: #33202D;
    border-color: #B06F82;
}
QPushButton#TransportButton {
    background: #1A3550;
    border: 1px solid #3A6BAA;
    border-radius: 22px;
    min-width: 42px;
    max-width: 42px;
    min-height: 42px;
    max-height: 42px;
    padding: 0px;
    font-size: 11px;
}
QPushButton#TransportButton:hover {
    background: #2D5A7C;
}
QPushButton#PlayButton {
    background: #7C9CC0;
    color: #0F2236;
    border: none;
    border-radius: 25px;
    min-width: 50px;
    max-width: 50px;
    min-height: 50px;
    max-height: 50px;
    padding: 0px;
    font-size: 15px;
    font-weight: 600;
}
QPushButton#PlayButton:hover {
    background: #93B0D0;
}
QPushButton#WindowMinButton, QPushButton#WindowMaxButton, QPushButton#WindowCloseButton {
    background: transparent;
    border: none;
    color: #DCE8F5;
    min-width: 34px;
    max-width: 34px;
    min-height: 30px;
    max-height: 30px;
    padding: 0px;
    font-size: 15px;
}
QPushButton#WindowMinButton:hover, QPushButton#WindowMaxButton:hover {
    background: #2D5A7C;
}
QPushButton#WindowCloseButton:hover {
    background: #B24E60;
    color: #FFFFFF;
}
QPushButton#ABButton {
    background: transparent;
    border: 1px solid #3A6BAA;
    color: #DCE8F5;
    padding: 7px 12px;
}
QPushButton#ABButton:checked {
    background: #2D5A7C;
    color: #F4F8FC;
    border-color: #7C9CC0;
}

QCheckBox {
    color: #DCE8F5;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #7C9CC0;
    border-radius: 4px;
    background: #0F2236;
}
QCheckBox::indicator:hover {
    border-color: #A9C0DA;
}
QCheckBox::indicator:checked {
    background: #7C9CC0;
    border-color: #7C9CC0;
}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit {
    background: #DCE8F5;
    color: #10263A;
    border: 1px solid #7C9CC0;
    border-radius: 7px;
    padding: 6px 8px;
    min-height: 18px;
    selection-background-color: #7C9CC0;
    selection-color: #10263A;
}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {
    border-color: #3A6BAA;
}
QComboBox {
    background: #DCE8F5;
    color: #10263A;
    border: 1px solid #7C9CC0;
    selection-background-color: #7C9CC0;
    selection-color: #10263A;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: #F4F8FC;
    color: #10263A;
    border: 1px solid #7C9CC0;
    selection-background-color: #7C9CC0;
    selection-color: #10263A;
    outline: none;
    padding: 4px;
}
QComboBox QAbstractItemView::item {
    color: #10263A;
    background-color: #F4F8FC;
    padding: 7px 9px;
}
QComboBox QAbstractItemView::item:selected {
    color: #10263A;
    background-color: #7C9CC0;
}
QComboBox QAbstractItemView::item:hover {
    color: #10263A;
    background-color: #DCE8F5;
}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
    width: 16px;
    border: none;
    background: #C6D7E8;
}
QSlider::groove:horizontal {
    height: 4px;
    background: #2D5A7C;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #7C9CC0;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    width: 12px;
    margin: -5px 0;
    border-radius: 6px;
    background: #F4F8FC;
}
QSlider::handle:horizontal:hover {
    background: #FFFFFF;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea#SidebarScroll, QScrollArea#ShortcutScroll {
    background: transparent;
    border: none;
}
QWidget#SidebarViewport, QWidget#SidebarContent,
QWidget#ShortcutViewport, QWidget#ShortcutContent {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 9px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #3A6BAA;
    border-radius: 4px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover {
    background: #7C9CC0;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 9px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #3A6BAA;
    border-radius: 4px;
    min-width: 30px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}

QTabWidget::pane {
    border: 1px solid #2D5A7C;
    border-radius: 10px;
    background: #0F2236;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    color: #A9C0DA;
    border: none;
    padding: 9px 18px;
    margin-right: 4px;
}
QTabBar::tab:selected {
    color: #F4F8FC;
    border-bottom: 2px solid #7C9CC0;
}
QTabBar::tab:hover {
    color: #DCE8F5;
}
QListWidget#LibraryList, QListWidget#LibraryGrid {
    background: transparent;
    border: none;
    color: #F4F8FC;
    outline: none;
}
QListWidget#LibraryList::item {
    padding: 11px 10px;
    border-radius: 8px;
    margin: 2px 0px;
}
QListWidget#LibraryList::item:selected {
    background: #2D5A7C;
}
QListWidget#LibraryGrid::item {
    color: #DCE8F5;
    padding: 8px;
    border-radius: 10px;
    margin: 4px;
}
QListWidget#LibraryGrid::item:selected {
    background: #2D5A7C;
    border: 1px solid #7C9CC0;
}
QDialog#LibraryDialog {
    background: #0F2236;
}
QLabel#DialogTitle {
    color: #F4F8FC;
    font-size: 20px;
    font-weight: 600;
}
QLabel#DialogMuted {
    color: #A9C0DA;
    font-size: 12px;
}
QFrame#Panel {
    background: #142B43;
    border: 1px solid #2D5A7C;
    border-radius: 10px;
}
QLabel#DialogSourceLabel {
    color: #7C9CC0;
    font-size: 12px;
}
QLabel#DialogTargetLabel {
    color: #EAF2FA;
    font-size: 12px;
}
QLabel#DialogWarningLabel {
    color: #E0B36B;
    font-size: 12px;
}
QLabel#DialogMessage {
    color: #F4F8FC;
    font-size: 14px;
}
QLabel#MessageIcon {
    color: #E0B36B;
    font-size: 28px;
    font-weight: 600;
}
QLabel#CurveNameLabel {
    color: #F4F8FC;
    font-size: 17px;
    font-weight: 600;
}
QLabel#CurveMetaLabel {
    color: #A9C0DA;
    font-size: 12px;
}
QLabel#CurveSourceLabel {
    color: #DCE8F5;
    font-size: 12px;
}
QLabel#CurveNotesLabel {
    color: #A9C0DA;
    font-size: 12px;
}
QLabel#PhotoNameLabel {
    color: #F4F8FC;
    font-size: 16px;
    font-weight: 600;
}
QLabel#PhotoInfoLabel {
    color: #A9C0DA;
    font-size: 12px;
}
QLabel#PanelPath {
    color: #DCE8F5;
    font-size: 12px;
}
QLabel#TrackTitle {
    color: #F4F8FC;
    font-size: 13px;
    font-weight: 600;
}
QLabel#TrackTitle[current="true"] {
    color: #FFFFFF;
}
QLabel#TrackArtist {
    color: #A9C0DA;
    font-size: 11px;
}
QLabel#TrackDuration {
    color: #7C9CC0;
    font-size: 10px;
}
QLabel#TrackFavorite {
    color: #E0B36B;
    font-size: 12px;
}

QWidget#PluginWorkspace, QStackedWidget#PluginPages { background: transparent; border: none; }
QFrame#PluginRail, QFrame#PluginPanel {
    background: #142B43;
    border: 1px solid #2D5A7C;
    border-radius: 19px;
}
QFrame#PluginSubpanel, QFrame#PluginMetric {
    background: #1A3550;
    border: 1px solid #2D5A7C;
    border-radius: 13px;
}
QLabel#PluginHeading { color: #F4F8FC; font-size: 29px; font-weight: 600; }
QLabel#PluginSubtitle { color: #A9C0DA; font-size: 13px; }
QLabel#PluginPageTitle { color: #F4F8FC; font-size: 26px; font-weight: 600; }
QLabel#PluginPageSubtitle { color: #A9C0DA; font-size: 13px; }
QLabel#PluginSectionTitle { color: #F4F8FC; font-size: 16px; font-weight: 600; }
QLabel#PluginFieldLabel { color: #A9C0DA; font-size: 12px; font-weight: 600; }
QLabel#PluginMuted, QLabel#PluginHint { color: #A9C0DA; font-size: 12px; }
QLabel#PluginRailTitle { color: #F4F8FC; font-size: 16px; font-weight: 600; }
QLabel#PluginRailNote { color: #A9C0DA; font-size: 11px; }
QLabel#PluginDirty { color: #E0B36B; font-size: 12px; }
QLabel#PluginMixValue { color: #7C9CC0; font-size: 16px; font-weight: 600; }
QLabel#PluginMetricValue { color: #F4F8FC; font-size: 18px; font-weight: 600; }
QLabel#PluginMetricLabel { color: #A9C0DA; font-size: 11px; }
QLabel#PluginBadge {
    color: #A9C0DA; border: 1px solid #3A6BAA; border-radius: 11px;
    padding: 4px 11px; font-size: 11px; font-weight: 600;
}
QLabel#PluginBadge[active="true"] { color: #EAF2FA; border-color: #7C9CC0; background: #2D5A7C; }
QLabel#PluginGlyph { color: #7C9CC0; font-size: 27px; font-weight: 600; }
QLabel#PluginCardTitle { color: #F4F8FC; font-size: 14px; font-weight: 600; }
QLabel#PluginCardDescription { color: #A9C0DA; font-size: 11px; }
QLabel#PluginCardStatus { color: #A9C0DA; font-size: 11px; }
QLabel#PluginCardStatus[active="true"] { color: #7C9CC0; font-weight: 600; }
QLabel#PluginCardArrow { color: #A9C0DA; font-size: 22px; }
QLabel#PluginComingGlyph { color: #7C9CC0; font-size: 58px; font-weight: 600; }
QLabel#PluginComingTitle { color: #F4F8FC; font-size: 18px; font-weight: 600; }
QPushButton#PluginCard {
    text-align: left; background: #1A3550; border: 1px solid #2D5A7C;
    border-radius: 14px; padding: 0px; min-height: 86px; max-height: 86px;
}
QPushButton#PluginCard:hover { background: #2D5A7C; border-color: #7C9CC0; }
QPushButton#PluginCard:checked { background: #2D5A7C; border: 2px solid #7C9CC0; }
QWidget#DeviceCardInner, QWidget#DeviceLowerContent { background: transparent; }
QFrame#DeviceCard {
    background: #142B43; border: 2px solid #2D5A7C; border-radius: 14px;
}
QFrame#DeviceCard[selected="true"] { background: #1A3550; border-color: #7C9CC0; }
QFrame#DeviceCard:focus { border-color: #7C9CC0; }
QLabel#DeviceDisclaimer { color: #7C9CC0; font-size: 12px; font-weight: 600; }
QLabel#DeviceCardHeader { color: #A9C0DA; font-size: 10px; }
QLabel#DeviceCardName { color: #EAF2FA; font-size: 12px; font-weight: 600; }
QLabel#DeviceCardPercent { color: #7C9CC0; font-size: 10px; }
QLabel#DeviceChainArrow { color: #7C9CC0; font-size: 18px; font-weight: 600; }
QLabel#DeviceValueLabel { color: #7C9CC0; font-size: 12px; font-weight: 600; }
QLabel#DeviceCreativeBadge {
    color: #E0B36B; border: 1px solid #3A6BAA; border-radius: 8px;
    padding: 4px 8px; font-size: 11px;
}
QCheckBox#DeviceBypass { color: #A9C0DA; font-size: 10px; spacing: 3px; }
QWidget#StageStack, QWidget#StageTiles { background: transparent; border: none; }
QSpinBox#DeviceCardSpin, QSpinBox#DeviceIntensitySpin, QSpinBox#DeviceGlobalSpin {
    padding: 1px 2px;
    min-height: 17px;
    border-radius: 6px;
    font-size: 11px;
}
QPlainTextEdit#LyricsEditor {
    background: #0F2236;
    color: #F4F8FC;
    border: 1px solid #2D5A7C;
    border-radius: 10px;
    padding: 8px 10px;
    selection-background-color: #7C9CC0;
    selection-color: #0F2236;
}
QPlainTextEdit#LyricsEditor:focus { border-color: #7C9CC0; }
QScrollArea#LyricsSettingsScroll { background: transparent; border: none; }
"""
