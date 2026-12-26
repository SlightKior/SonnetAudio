"""主窗口。"""

from __future__ import annotations

import ctypes
import json
import logging
import random
import sys
import time
from collections import OrderedDict
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import QAction, QCursor, QPainterPath, QRegion
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSystemTrayIcon,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME
from ..folders import FolderStore
from .folder_browser import FolderBrowser
from .folder_sync import FolderSync, SyncDialog
from .playlist_browser import PlaylistBrowser
from ..audio_fx import (
    CROSSFEED_PRESET_LABELS,
    REVERB_PRESET_LABELS,
    AudioFxSettings,
    load_audio_fx,
    save_audio_fx,
)
from ..db import Repository
from ..default_cover import ensure_default_cover, set_default_cover
from ..device_catalog import DEVICE_SLOTS, SLOT_LABELS as DEVICE_SLOTS_LABELS
from ..library import LibraryService
from ..lyrics import (
    KAOMOJI_DWELL_DEFAULT_MS,
    KAOMOJI_DWELL_MAX_MS,
    KAOMOJI_DWELL_MIN_MS,
    LyricsManager,
)
from ..curves import CurveData, load_curve_file
from ..models import Headphone, Playlist, Scene, SegmentDraft, Track
from ..paths import AppPaths
from ..player import (
    AudioDeviceError,
    OutputDevice,
    PlaybackEngine,
    list_output_devices,
)
from ..render_controller import PrefetchController, RenderController
from ..manual_eq import ManualEq, load_manual_eq, save_manual_eq
from ..rendering import CurveRef, RenderRequest, RenderResult, render_request_key
from ..timeline import (
    canonical_segments,
    format_timecode,
    parse_timecode,
    remove_segment,
    segment_index_at,
    set_range_loudness,
    set_range_target,
    split_at,
)
from .app_dialogs import AppMessageBox as QMessageBox
from .app_dialogs import ask_text
from .dialogs import CurveCompareDialog
from .library_dialog import LibraryDialog, choose_open_files
from .manual_eq_panel import ManualEqPanel
from .lyrics_view import LyricsView
from .pick_dialogs import HeadphonePickerDialog, SongPickerDialog
from .plugin_workspace import PluginWorkspace
from .settings_dialog import SettingsDialog
from .shortcuts import (
    ShortcutHelpDialog,
    ShortcutManager,
    format_keys,
    load_shortcut_bindings,
    save_shortcut_bindings,
)
from .input_guard import (
    SETTINGS_KEY as WHEEL_SETTING_KEY,
    set_wheel_changes_enabled,
    wheel_changes_enabled,
)
from .theme import COLORS, apply_ui_theme, load_ui_font, load_ui_theme, style_combo_popup
from .widgets import (
    ElidedLabel,
    HeadphoneTile,
    MediaTile,
    TRACK_ARTIST_ROLE,
    TRACK_COVER_ROLE,
    TRACK_CURRENT_ROLE,
    TRACK_DURATION_ROLE,
    TRACK_FAVORITE_ROLE,
    TRACK_ID_ROLE,
    TRACK_TITLE_ROLE,
    TrackHoverPreview,
    TrackListWidget,
    TrackRowDelegate,
    TriangleDoubleSpinBox,
    TriangleSpinBox,
    WaveformTimeline,
    make_transport_icon,
)

SIDEBAR_WIDTH = 360
LIBRARY_WIDTH = 280
HOVER_PREVIEW_DELAY_MS = 2500
PLAY_MODES = [
    ("sequential", "顺序播放"),
    ("loop_list", "列表循环"),
    ("loop_one", "单曲循环"),
    ("shuffle", "随机播放"),
]
LIBRARY_SORTS = [
    ("added_desc", "添加时间"),
    ("artist", "歌手"),
    ("title", "歌曲名"),
    ("plays", "播放次数"),
    ("album", "专辑名"),
]
LEFT_MODES = [("library", "歌曲库"), ("queue", "当前播放队列")]
logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(
        self,
        paths: AppPaths,
        repository: Repository,
        library: LibraryService,
    ) -> None:
        super().__init__()
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self._corner_radius = 10
        self.paths = paths
        self.repository = repository
        self.library = library
        self.lyrics_manager = LyricsManager(repository)
        self.settings = QSettings(str(paths.settings_path), QSettings.IniFormat)
        self._ui_font_size = load_ui_font(paths.settings_path)[1]
        self._manual_eq = load_manual_eq(paths.settings_path)
        self._audio_fx = load_audio_fx(paths.settings_path)
        self._default_cover_path = ensure_default_cover(paths)
        try:
            dwell_ms = int(
                self.settings.value("lyrics/kaomoji_dwell_ms", KAOMOJI_DWELL_DEFAULT_MS)
            )
        except (TypeError, ValueError):
            dwell_ms = KAOMOJI_DWELL_DEFAULT_MS
        self._lyrics_dwell_ms = max(
            KAOMOJI_DWELL_MIN_MS, min(KAOMOJI_DWELL_MAX_MS, dwell_ms)
        )
        self._lyrics_visible = False
        self._resolved_lyrics = None
        close_action = str(self.settings.value("ui/close_action", "exit") or "exit")
        self._close_action = close_action if close_action in {"exit", "tray"} else "exit"
        self._tray_icon: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._tray_play_action: QAction | None = None
        self._tray_notice_shown = False
        self._quitting = False
        self._resources_closed = False

        self.player = PlaybackEngine()
        self._updating_ui = False
        self._headphones: list[Headphone] = []
        self._all_tracks: list[Track] = []
        self._tracks: list[Track] = []
        self._queue_ids: list[int] = []
        self._playlists: list[Playlist] = []
        self._playlist_id: int | None = None
        self._folders = FolderStore(paths)
        self._folder_root = str(self.settings.value("ui/folder_root", "") or "")
        self._folder_subdir = str(self.settings.value("ui/folder_subdir", "") or "")
        if self._folder_root not in self._folders.roots():
            self._folder_root = self._folder_subdir = ""
        self._favorites_only = False
        left_mode = str(self.settings.value("ui/left_mode", "library") or "library")
        self._left_mode = left_mode if left_mode in {key for key, _ in LEFT_MODES} else "library"
        sort_key = str(self.settings.value("ui/library_sort", "added_desc") or "added_desc")
        self._library_sort = sort_key if sort_key in {key for key, _ in LIBRARY_SORTS} else "added_desc"
        self._play_counted = False
        self._prefetch_previous = max(0, min(3, int(self._setting_int("audio/prefetch_previous", 1) or 0)))
        self._prefetch_next = max(0, min(3, int(self._setting_int("audio/prefetch_next", 1) or 0)))
        self._prefetch_cache: OrderedDict[tuple, RenderResult] = OrderedDict()
        self._latest_render_key: tuple | None = None
        self._prefetch_tasks: list[tuple[object, RenderRequest]] = []
        play_mode = str(self.settings.value("playback/mode", "list_loop") or "list_loop")
        self._play_mode = play_mode if play_mode in {mode for mode, _ in PLAY_MODES} else "list_loop"
        self._shuffle_order: list[int] = []
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._apply_search)
        self._current_track: Track | None = None
        self._scene: Scene | None = None
        self._segments: list[SegmentDraft] = []
        self._source_id: int | None = None
        self._selected_segment_index = -1
        self._current_result: RenderResult | None = None
        self._render_pending = False
        self._render_keep_playing = False
        self._job_counter = 0
        self._latest_job_id = -1
        self._render_requested_at: float | None = None
        self._pending_position_ms = 0
        self._pending_resume = False
        self._playhead_ms = 0
        self._finished_handled = False
        self._crossfade_ms = 30
        self._devices: list[OutputDevice] = []
        self._device: OutputDevice | None = None
        self._volume = self._setting_int("audio/volume", 85)
        self._muted = False
        self._volume_before_mute = self._volume if self._volume > 0 else 85
        self._timeline_undo: list[tuple[list[SegmentDraft], int]] = []
        self._timeline_redo: list[tuple[list[SegmentDraft], int]] = []
        self._sidebar_expanded = True
        self._sidebar_animation: QPropertyAnimation | None = None
        self._last_stage_target_id: int | None | object = object()
        self._current_page = "player"
        self._embedded_pages: dict[str, QDialog] = {}

        self._build_ui()
        self._shortcut_manager = ShortcutManager(self, self._run_shortcut)
        self._shortcut_bindings = load_shortcut_bindings(self.paths.settings_path)
        self._shortcut_manager.set_bindings(self._shortcut_bindings)
        self._refresh_shortcut_tooltips()
        self.render_controller = RenderController(self)
        self.render_controller.render_finished.connect(self._on_render_finished)
        self.render_controller.render_failed.connect(self._on_render_failed)
        self.render_controller.render_progress.connect(self._on_render_progress)
        self.render_controller.render_preview.connect(self._on_render_preview)
        self.prefetch_controller = PrefetchController(self)
        self.prefetch_controller.prefetched.connect(self._on_prefetched)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(60)
        self._load_initial_state()
        self._setup_tray()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._shutdown_resources)

    # 设置值

    def _setting_int(self, key: str, default: int | None) -> int | None:
        value = self.settings.value(key, default)
        if value is None or value == "":
            return default
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _setting_bool(self, key: str, default: bool) -> bool:
        value = self.settings.value(key, "true" if default else "false")
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")

    # 界面搭建

    def _build_ui(self) -> None:
        self._plugin_mode = False
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(1320, 800)
        self.resize(1440, 900)

        central = QWidget()
        central.setObjectName("PlayerSurface")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.topbar = self._build_topbar()
        outer.addWidget(self.topbar)

        self.content_stack = QStackedWidget()
        self.content_stack.setObjectName("ContentStack")
        outer.addWidget(self.content_stack, 1)

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        self.library_sidebar = self._build_library_sidebar()
        body_layout.addWidget(self.library_sidebar, 0)
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)
        self.stage = self._build_stage()
        left_layout.addWidget(self.stage, 1)
        left_layout.addWidget(self._build_footer(), 0)
        body_layout.addWidget(left_panel, 1)
        self.sidebar = self._build_sidebar()
        self.sidebar.setFixedWidth(SIDEBAR_WIDTH)
        self.sidebar_holder = QWidget()
        self.sidebar_holder.setObjectName("SidebarHolder")
        self.sidebar_holder.setMinimumWidth(0)
        self.sidebar_holder.setMaximumWidth(SIDEBAR_WIDTH)
        holder_layout = QHBoxLayout(self.sidebar_holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.setSpacing(0)
        holder_layout.addWidget(self.sidebar)
        body_layout.addWidget(self.sidebar_holder, 0)
        self.player_page = body
        self.content_stack.addWidget(self.player_page)
        self.plugin_workspace = PluginWorkspace(self._audio_fx, self.paths.device_state_path)
        self.plugin_workspace.fx_apply_requested.connect(self._apply_plugin_fields)
        self.plugin_workspace.device_page.apply_requested.connect(self._on_device_chain_applied)
        self.plugin_workspace.device_page.compare_changed.connect(self._on_device_compare_changed)
        self.plugin_workspace.device_page.state_changed.connect(self._update_plugin_button)
        self.plugin_workspace.return_requested.connect(
            lambda: self.top_plugins_button.setChecked(False)
        )
        self.content_stack.addWidget(self.plugin_workspace)
        self.content_stack.setCurrentWidget(self.player_page)
        self._update_plugin_button()
        self._sync_interface_style()

    def _sync_interface_style(self) -> None:
        modern = bool(COLORS.get("mist"))
        self._brand_layout.setDirection(QHBoxLayout.LeftToRight if modern else QHBoxLayout.TopToBottom)
        self._brand_layout.setSpacing(10 if modern else 0)
        self._brand_mark.setVisible(modern)
        self._brand_text.setText("Merodita" if modern else "MERODITA")
        self.top_add_button.setText("＋ 添加歌曲" if modern else "添加歌曲")
        self.stage.layout().setContentsMargins(30 if modern else 38, 20, 30 if modern else 38, 14)
        self._stage_tiles_layout.setSpacing(20 if modern else 28)
        self._interval_title.setText("区间编辑" if modern else "时间段")
        self._interval_note.setVisible(not modern)
        self.apply_interval_loudness_button.setText("写入响度" if modern else "写入区间响度")
        self._range_grid.removeWidget(self._end_label)
        self._range_grid.removeWidget(self.end_edit)
        self._range_grid.addWidget(self._end_label, 0 if modern else 1, 2 if modern else 0)
        self._range_grid.addWidget(self.end_edit, 0 if modern else 1, 3 if modern else 1)
        self._range_grid.setColumnStretch(3, int(modern))
        self._gain_grid.removeWidget(self.apply_interval_loudness_button)
        if modern:
            self._gain_grid.addWidget(self.apply_interval_loudness_button, 0, 2)
        else:
            self._gain_grid.addWidget(self.apply_interval_loudness_button, 1, 0, 1, 3)
        self.track_list.viewport().update()

    def _build_library_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("LibrarySidebar")
        sidebar.setFixedWidth(LIBRARY_WIDTH)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 16, 14, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.library_title_label = self._side_title("音乐库")
        header.addWidget(self.library_title_label)
        self.library_count_label = QLabel("")
        self.library_count_label.setObjectName("SideMuted")
        header.addWidget(self.library_count_label)
        header.addStretch(1)
        self.new_playlist_button = QPushButton("新建")
        self.new_playlist_button.setObjectName("GhostButton")
        self.new_playlist_button.setCursor(Qt.PointingHandCursor)
        self.new_playlist_button.setToolTip("新建歌单")
        self.new_playlist_button.clicked.connect(self._create_playlist)
        self.manage_playlist_button = QPushButton("管理")
        self.manage_playlist_button.setObjectName("GhostButton")
        self.manage_playlist_button.setCursor(Qt.PointingHandCursor)
        self.manage_playlist_button.setToolTip("重命名、删除或加入当前歌曲")
        self.manage_playlist_button.clicked.connect(self._manage_playlist)
        header.addWidget(self.new_playlist_button)
        header.addWidget(self.manage_playlist_button)
        layout.addLayout(header)

        left_mode_row = QHBoxLayout()
        left_mode_row.setSpacing(6)
        self.library_mode_button = QPushButton("歌曲库")
        self.queue_mode_button = QPushButton("当前播放队列")
        for button, key, _label in (
            (self.library_mode_button, "library", "歌曲库"),
            (self.queue_mode_button, "queue", "当前播放队列"),
        ):
            button.setObjectName("GhostButton")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, mode=key: self._set_left_mode(mode))
            left_mode_row.addWidget(button, 1)
        layout.addLayout(left_mode_row)

        browse_row = QHBoxLayout()
        self.folder_browser_button = QPushButton("文件夹")
        self.playlist_browser_button = QPushButton("歌单")
        for button, handler, hint in (
            (self.folder_browser_button, self._browse_folders, "浏览子目录，添加、更新或移除音乐文件夹"),
            (self.playlist_browser_button, self._browse_playlists, "浏览歌单、搜索或批量管理歌曲"),
        ):
            button.setToolTip(hint)
            button.setObjectName("GhostButton")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(handler)
            browse_row.addWidget(button, 1)
        layout.addLayout(browse_row)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        mode_row.addWidget(self._side_field_label("播放模式"))
        self.play_mode_combo = QComboBox()
        self.play_mode_combo.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.play_mode_combo.setMinimumContentsLength(6)
        for mode, label in PLAY_MODES:
            self.play_mode_combo.addItem(label, mode)
        mode_index = self.play_mode_combo.findData(self._play_mode)
        self.play_mode_combo.setCurrentIndex(mode_index if mode_index >= 0 else 1)
        style_combo_popup(self.play_mode_combo)
        self.play_mode_combo.currentIndexChanged.connect(self._on_play_mode_changed)
        mode_row.addWidget(self.play_mode_combo, 1)
        layout.addLayout(mode_row)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索歌曲、歌手、专辑")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_search_text_changed)
        layout.addWidget(self.search_edit)

        playlist_row = QHBoxLayout()
        playlist_row.setSpacing(8)
        self.playlist_label = self._side_field_label("列表")
        playlist_row.addWidget(self.playlist_label)
        self.playlist_combo = QComboBox()
        self.playlist_combo.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.playlist_combo.setMinimumContentsLength(8)
        style_combo_popup(self.playlist_combo)
        self.playlist_combo.currentIndexChanged.connect(self._on_playlist_changed)
        playlist_row.addWidget(self.playlist_combo, 1)
        layout.addLayout(playlist_row)

        sort_row = QHBoxLayout()
        sort_row.setSpacing(8)
        sort_row.addWidget(self._side_field_label("排序"))
        self.sort_combo = QComboBox()
        for key, label in LIBRARY_SORTS:
            self.sort_combo.addItem(label, key)
        self.sort_combo.setCurrentIndex(max(0, self.sort_combo.findData(self._library_sort)))
        style_combo_popup(self.sort_combo)
        self.sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        sort_row.addWidget(self.sort_combo, 1)
        layout.addLayout(sort_row)
        self._update_left_mode_ui()

        self.track_list = TrackListWidget()
        self.track_list.setObjectName("TrackList")
        self.track_list.setMinimumHeight(200)
        self.track_list.setUniformItemSizes(True)
        self.track_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.track_list.setItemDelegate(TrackRowDelegate(self.track_list))
        self.track_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.track_list.customContextMenuRequested.connect(self._show_track_context_menu)
        self.track_list.heart_clicked.connect(self._on_track_heart_clicked)
        self.track_list.itemDoubleClicked.connect(self._on_track_double_clicked)
        self._track_hover_preview = TrackHoverPreview(self)
        self._track_hover_timer = QTimer(self)
        self._track_hover_timer.setSingleShot(True)
        self._track_hover_timer.setInterval(HOVER_PREVIEW_DELAY_MS)
        self._track_hover_timer.timeout.connect(self._show_track_hover_preview)
        self._pending_hover_track_id: int | None = None
        self.track_list.hover_tracked.connect(self._on_track_hovered)
        self.track_list.hover_left.connect(self._hide_track_preview)
        self.track_list.verticalScrollBar().valueChanged.connect(
            self._hide_track_preview
        )
        layout.addWidget(self.track_list, 1)

        library_actions = QHBoxLayout()
        library_actions.setSpacing(8)
        self.favorite_button = QPushButton("♡ 喜欢")
        self.favorite_button.setObjectName("GhostButton")
        self.favorite_button.setCheckable(True)
        self.favorite_button.setCursor(Qt.PointingHandCursor)
        self.favorite_button.setToolTip("喜欢或取消喜欢当前歌曲")
        self.favorite_button.toggled.connect(self._on_favorite_toggled)
        self.cover_button = QPushButton("更换封面")
        self.cover_button.setObjectName("GhostButton")
        self.cover_button.setCursor(Qt.PointingHandCursor)
        self.cover_button.clicked.connect(self._choose_cover)
        library_actions.addWidget(self.favorite_button)
        library_actions.addWidget(self.cover_button)
        library_actions.addStretch(1)
        layout.addLayout(library_actions)

        # Keep the three actions on two rows.  At the largest UI font a
        # single 280 px sidebar row cannot contain all three captions and Qt
        # would silently squeeze the text; two columns leave headroom for
        # every caption while keeping the normal-size layout compact.
        queue_buttons = QGridLayout()
        queue_buttons.setHorizontalSpacing(8)
        queue_buttons.setVerticalSpacing(8)
        self.add_tracks_button = QPushButton("添加歌曲")
        self.add_tracks_button.setObjectName("GhostButton")
        self.add_tracks_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.add_tracks_button.setCursor(Qt.PointingHandCursor)
        self.add_tracks_button.clicked.connect(self._add_tracks)
        self.import_folder_button = QPushButton("导入文件夹")
        self.import_folder_button.setObjectName("GhostButton")
        self.import_folder_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.import_folder_button.setCursor(Qt.PointingHandCursor)
        self.import_folder_button.clicked.connect(self._import_folder)
        self.remove_track_button = QPushButton("移除")
        self.remove_track_button.setObjectName("DangerButton")
        self.remove_track_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.remove_track_button.setCursor(Qt.PointingHandCursor)
        self.remove_track_button.clicked.connect(self._remove_current_track)
        queue_buttons.addWidget(self.add_tracks_button, 0, 0)
        queue_buttons.addWidget(self.import_folder_button, 0, 1)
        queue_buttons.addWidget(self.remove_track_button, 1, 0, 1, 2)
        queue_buttons.setColumnStretch(0, 1)
        queue_buttons.setColumnStretch(1, 1)
        layout.addLayout(queue_buttons)
        return sidebar

    def _build_topbar(self) -> QWidget:
        topbar = QWidget()
        topbar.setObjectName("TopBar")
        topbar.setFixedHeight(self._topbar_height())
        layout = QHBoxLayout(topbar)
        layout.setContentsMargins(22, 9, 10, 9)
        layout.setSpacing(10)

        brand_box = QHBoxLayout()
        brand_box.setContentsMargins(0, 0, 0, 0)
        brand_box.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(QApplication.windowIcon().pixmap(34, 34))
        brand_box.addWidget(mark)
        brand = QLabel("Merodita")
        self._brand_text, self._brand_mark, self._brand_layout = brand, mark, brand_box
        brand.setObjectName("Brand")
        sub = QLabel("云试听")
        sub.setObjectName("BrandSub")
        brand_box.addWidget(brand)
        brand_box.addWidget(sub)
        layout.addLayout(brand_box)
        layout.addSpacing(10)
        layout.addStretch(1)

        self.top_add_button = QPushButton("＋ 添加歌曲")
        self.top_add_button.setObjectName("AccentButton")
        self.top_add_button.setCursor(Qt.PointingHandCursor)
        self.top_add_button.clicked.connect(self._add_tracks)
        layout.addWidget(self.top_add_button)

        self.top_library_button = QPushButton("素材库")
        self.top_library_button.setObjectName("TopBarButton")
        self.top_library_button.setCheckable(True)
        self.top_library_button.setCursor(Qt.PointingHandCursor)
        self.top_library_button.clicked.connect(self._on_top_library_clicked)
        layout.addWidget(self.top_library_button)

        self.top_plugins_button = QPushButton("插件")
        self.top_plugins_button.setObjectName("TopBarButton")
        self.top_plugins_button.setCheckable(True)
        self.top_plugins_button.setCursor(Qt.PointingHandCursor)
        self.top_plugins_button.toggled.connect(self._set_plugin_mode)
        layout.addWidget(self.top_plugins_button)

        self.top_settings_button = QPushButton("设置")
        self.top_settings_button.setObjectName("TopBarButton")
        self.top_settings_button.setCheckable(True)
        self.top_settings_button.setCursor(Qt.PointingHandCursor)
        self.top_settings_button.clicked.connect(self._on_top_settings_clicked)
        layout.addWidget(self.top_settings_button)

        self.sidebar_toggle_button = QPushButton("收起右栏")
        self.sidebar_toggle_button.setObjectName("SidebarToggle")
        self.sidebar_toggle_button.setCursor(Qt.PointingHandCursor)
        self.sidebar_toggle_button.clicked.connect(self._toggle_sidebar)
        layout.addWidget(self.sidebar_toggle_button)

        layout.addSpacing(10)
        self.window_min_button = QPushButton("—")
        self.window_min_button.setObjectName("WindowMinButton")
        self.window_min_button.setToolTip("最小化")
        self.window_min_button.setCursor(Qt.PointingHandCursor)
        self.window_min_button.setFocusPolicy(Qt.NoFocus)
        self.window_min_button.clicked.connect(self.showMinimized)
        layout.addWidget(self.window_min_button)

        self.window_max_button = QPushButton("□")
        self.window_max_button.setObjectName("WindowMaxButton")
        self.window_max_button.setToolTip("最大化")
        self.window_max_button.setCursor(Qt.PointingHandCursor)
        self.window_max_button.setFocusPolicy(Qt.NoFocus)
        self.window_max_button.clicked.connect(self._toggle_maximize)
        layout.addWidget(self.window_max_button)

        self.window_close_button = QPushButton("✕")
        self.window_close_button.setObjectName("WindowCloseButton")
        self.window_close_button.setToolTip("关闭")
        self.window_close_button.setCursor(Qt.PointingHandCursor)
        self.window_close_button.setFocusPolicy(Qt.NoFocus)
        self.window_close_button.clicked.connect(self.close)
        layout.addWidget(self.window_close_button)
        return topbar

    def _build_stage(self) -> QWidget:
        stage = QWidget()
        stage.setObjectName("Stage")
        layout = QVBoxLayout(stage)
        layout.setContentsMargins(30, 20, 30, 14)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(20)

        self.album_tile = MediaTile()
        self.source_tile = HeadphoneTile()
        self.target_tile = HeadphoneTile()
        for tile in (self.album_tile, self.source_tile, self.target_tile):
            tile.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            row.addWidget(tile, 1)
        self.album_tile.image_clicked.connect(self._toggle_lyrics_view)
        self.album_tile.link_clicked.connect(self._on_album_clicked)
        self.source_tile.image_clicked.connect(self._on_source_tile_clicked)
        self.source_tile.curve_clicked.connect(self._on_source_tile_clicked)
        self.source_tile.link_clicked.connect(self._on_source_tile_clicked)
        self.target_tile.image_clicked.connect(self._on_target_tile_clicked)
        self.target_tile.curve_clicked.connect(self._on_target_tile_clicked)
        self.target_tile.link_clicked.connect(self._on_target_tile_clicked)
        self._stage_tiles_layout = row
        self._stage_tiles = QWidget()
        self._stage_tiles.setObjectName("StageTiles")
        tiles_layout = QVBoxLayout(self._stage_tiles)
        tiles_layout.setContentsMargins(0, 0, 0, 0)
        tiles_layout.setSpacing(0)
        tiles_layout.addLayout(row, 1)
        self.lyrics_view = LyricsView()
        self.lyrics_view.set_kaomoji_dwell(self._lyrics_dwell_ms)
        self.lyrics_view.back_requested.connect(self._show_album_from_lyrics)
        self.stage_stack = QStackedWidget()
        self.stage_stack.setObjectName("StageStack")
        self.stage_stack.addWidget(self._stage_tiles)
        self.stage_stack.addWidget(self.lyrics_view)
        self.stage_stack.setCurrentWidget(self._stage_tiles)
        layout.addWidget(self.stage_stack, 1)

        self.stage_status = QLabel("")
        self.stage_status.setObjectName("StageHint")
        self.stage_status.setAlignment(Qt.AlignCenter)
        self.stage_status.setWordWrap(True)
        layout.addWidget(self.stage_status)
        return stage

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer.setObjectName("Footer")
        layout = QVBoxLayout(footer)
        layout.setContentsMargins(22, 10, 22, 10)
        layout.setSpacing(6)

        self.timeline = WaveformTimeline()
        self.timeline.seek_requested.connect(self._on_timeline_seek)
        self.timeline.segment_clicked.connect(self._on_timeline_segment_clicked)
        layout.addWidget(self.timeline)

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(10)
        self._footer_controls = controls

        self.prev_button = QPushButton()
        self.prev_button.setObjectName("TransportButton")
        self.prev_button.setIconSize(QSize(20, 20))
        self.prev_button.setToolTip("上一首")
        self.prev_button.setAccessibleName("上一首")
        self.prev_button.setCursor(Qt.PointingHandCursor)
        self.prev_button.clicked.connect(self._previous_track)
        controls.addWidget(self.prev_button)

        self.play_button = QPushButton()
        self.play_button.setObjectName("PlayButton")
        self.play_button.setIconSize(QSize(22, 22))
        self.play_button.setToolTip("播放或暂停，也可以按空格键")
        self.play_button.setAccessibleName("播放或暂停")
        self.play_button.setCursor(Qt.PointingHandCursor)
        self.play_button.clicked.connect(self._toggle_play)
        controls.addWidget(self.play_button)

        self.next_button = QPushButton()
        self.next_button.setObjectName("TransportButton")
        self.next_button.setIconSize(QSize(20, 20))
        self.next_button.setToolTip("下一首")
        self.next_button.setAccessibleName("下一首")
        self.next_button.setCursor(Qt.PointingHandCursor)
        self.next_button.clicked.connect(self._next_track)
        controls.addWidget(self.next_button)

        self.time_label = QLabel("00:00 / 00:00")
        self.time_label.setObjectName("TimeLabel")
        self.time_label.setMinimumWidth(96)
        controls.addWidget(self.time_label)
        controls.addSpacing(4)

        self.status_label = ElidedLabel("就绪")
        self.status_label.setObjectName("StatusLabel")
        self.status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status_label.setMaximumWidth(360)
        controls.addWidget(self.status_label, 1)

        self.ab_button = QPushButton("A/B 原声")
        self.ab_button.setObjectName("ABButton")
        self.ab_button.setCheckable(True)
        self.ab_button.setCursor(Qt.PointingHandCursor)
        self.ab_button.setToolTip("临时切换未补偿原声，用于 A/B 对比")
        self.ab_button.toggled.connect(self._on_ab_toggled)
        controls.addWidget(self.ab_button)

        self.volume_label = QLabel("音量")
        self.volume_label.setObjectName("VolumeLabel")
        controls.addWidget(self.volume_label)
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(self._volume)
        self.volume_slider.setFixedWidth(110)
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        self.volume_slider.setAccessibleName("音量")
        controls.addWidget(self.volume_slider)
        layout.addLayout(controls)
        self._refresh_transport_icons()
        return footer

    def _side_title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SideTitle")
        return label

    def _side_field_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SideMuted")
        return label

    def _divider(self) -> QFrame:
        line = QFrame()
        line.setObjectName("SideDivider")
        line.setFixedHeight(1)
        return line

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(0)
        sidebar.setMaximumWidth(SIDEBAR_WIDTH)

        outer = QVBoxLayout(sidebar)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setObjectName("SidebarScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.viewport().setObjectName("SidebarViewport")
        content = QWidget()
        content.setObjectName("SidebarContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(18, 16, 18, 22)
        layout.setSpacing(12)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        self.sidebar_scroll = scroll

        headphone_header = QHBoxLayout()
        headphone_header.addWidget(self._side_title("耳机"))
        headphone_header.addStretch(1)
        layout.addLayout(headphone_header)
        headphone_grid = QGridLayout()
        headphone_grid.setHorizontalSpacing(10)
        headphone_grid.setVerticalSpacing(8)
        headphone_grid.addWidget(self._side_field_label("源耳机"), 0, 0)
        self.source_combo = QComboBox()
        self.source_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.source_combo.setMinimumContentsLength(8)
        style_combo_popup(self.source_combo)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        headphone_grid.addWidget(self.source_combo, 0, 1)
        headphone_grid.addWidget(self._side_field_label("段落目标"), 1, 0)
        self.target_combo = QComboBox()
        self.target_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target_combo.setMinimumContentsLength(8)
        style_combo_popup(self.target_combo)
        self.target_combo.currentIndexChanged.connect(self._on_target_changed)
        headphone_grid.addWidget(self.target_combo, 1, 1)
        headphone_grid.setColumnStretch(1, 1)
        layout.addLayout(headphone_grid)

        self.rig_warning = QLabel("")
        self.rig_warning.setObjectName("RigWarning")
        self.rig_warning.setWordWrap(True)
        self.rig_warning.setVisible(False)
        layout.addWidget(self.rig_warning)

        self.view_curves_button = QPushButton("查看曲线")
        self.view_curves_button.setObjectName("CurveLink")
        self.view_curves_button.setCursor(Qt.PointingHandCursor)
        self.view_curves_button.clicked.connect(self._view_curves)
        headphone_header.addWidget(self.view_curves_button)
        layout.addWidget(self._divider())

        interval_header = QHBoxLayout()
        self._interval_title = self._side_title("区间编辑")
        interval_header.addWidget(self._interval_title)
        interval_header.addStretch(1)
        for caption, action in (("撤销", self._undo_timeline), ("重做", self._redo_timeline)):
            button = QPushButton(caption)
            button.setObjectName("CurveLink")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(action)
            interval_header.addWidget(button)
        layout.addLayout(interval_header)
        range_grid = QGridLayout()
        self._range_grid = range_grid
        range_grid.setHorizontalSpacing(10)
        range_grid.setVerticalSpacing(8)
        range_grid.addWidget(self._side_field_label("开始"), 0, 0)
        self.start_edit = QLineEdit()
        self.start_edit.setPlaceholderText("00:00.000")
        self.start_edit.setMaxLength(12)
        self.start_edit.returnPressed.connect(self._apply_time_range)
        range_grid.addWidget(self.start_edit, 0, 1)
        self._end_label = self._side_field_label("结束")
        range_grid.addWidget(self._end_label, 0, 2)
        self.end_edit = QLineEdit()
        self.end_edit.setPlaceholderText("00:00.000")
        self.end_edit.setMaxLength(12)
        self.end_edit.returnPressed.connect(self._apply_time_range)
        range_grid.addWidget(self.end_edit, 0, 3)
        range_grid.setColumnStretch(1, 1)
        range_grid.setColumnStretch(3, 1)
        layout.addLayout(range_grid)

        self.apply_range_button = QPushButton("写入所选区间")
        self.apply_range_button.setObjectName("AccentButton")
        self.apply_range_button.setCursor(Qt.PointingHandCursor)
        self.apply_range_button.clicked.connect(self._apply_time_range)
        layout.addWidget(self.apply_range_button)

        self._gain_grid = QGridLayout()
        self._gain_grid.setSpacing(8)
        self._gain_grid.addWidget(self._side_field_label("区间响度"), 0, 0)
        self.interval_loudness_spin = TriangleDoubleSpinBox()
        self.interval_loudness_spin.setRange(-18.0, 18.0)
        self.interval_loudness_spin.setDecimals(1)
        self.interval_loudness_spin.setSingleStep(0.5)
        self.interval_loudness_spin.setSuffix(" dB")
        self.interval_loudness_spin.setKeyboardTracking(False)
        self.interval_loudness_spin.setValue(0.0)
        self.interval_loudness_spin.setToolTip(
            "在自动等响度匹配完成后，对开始到结束的区间再叠加手动响度。"
            "0 dB 保持自动等响度；正数更响，负数更轻。"
        )
        self._gain_grid.addWidget(self.interval_loudness_spin, 0, 1)
        self._gain_grid.setColumnStretch(1, 1)
        layout.addLayout(self._gain_grid)
        self.apply_interval_loudness_button = QPushButton("写入响度")
        self.apply_interval_loudness_button.setObjectName("GhostButton")
        self.apply_interval_loudness_button.setCursor(Qt.PointingHandCursor)
        self.apply_interval_loudness_button.setToolTip(
            "把区间响度写入上面的开始到结束范围，只影响这段音频"
        )
        self.apply_interval_loudness_button.clicked.connect(
            self._apply_range_loudness
        )
        self._gain_grid.addWidget(self.apply_interval_loudness_button, 0, 2)
        self._interval_note = self._side_field_label("0 dB 为自动等响。手动值在自动匹配之后叠加，其他区间不变。")
        self._interval_note.setWordWrap(True)
        layout.addWidget(self._interval_note)

        split_row = QHBoxLayout()
        split_row.setSpacing(8)
        self.split_button = QPushButton("在播放头切分")
        self.split_button.setObjectName("GhostButton")
        self.split_button.setCursor(Qt.PointingHandCursor)
        self.split_button.clicked.connect(self._split_at_playhead)
        self.delete_segment_button = QPushButton("删除")
        self.delete_segment_button.setObjectName("DangerButton")
        self.delete_segment_button.setCursor(Qt.PointingHandCursor)
        self.delete_segment_button.clicked.connect(self._delete_selected_segment)
        split_row.addWidget(self.split_button, 2)
        split_row.addWidget(self.delete_segment_button, 1)
        layout.addLayout(split_row)

        self.whole_target_button = QPushButton("整首设为该目标")
        self.whole_target_button.setObjectName("GhostButton")
        self.whole_target_button.setCursor(Qt.PointingHandCursor)
        self.whole_target_button.clicked.connect(self._set_whole_track_target)
        layout.addWidget(self.whole_target_button)

        fade_row = QHBoxLayout()
        fade_row.setSpacing(8)
        fade_row.addWidget(self._side_field_label("段落淡化"))
        self.crossfade_spin = TriangleSpinBox()
        self.crossfade_spin.setRange(0, 250)
        self.crossfade_spin.setSuffix(" 毫秒")
        self.crossfade_spin.setValue(30)
        self.crossfade_spin.valueChanged.connect(self._on_crossfade_changed)
        fade_row.addWidget(self.crossfade_spin, 1)
        layout.addLayout(fade_row)
        layout.addWidget(self._divider())

        layout.addWidget(self._side_title("输出"))
        output_row = QHBoxLayout()
        output_row.setSpacing(8)
        self.output_combo = QComboBox()
        self.output_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.output_combo.setMinimumContentsLength(8)
        style_combo_popup(self.output_combo)
        self.output_combo.currentIndexChanged.connect(self._on_device_changed)
        output_row.addWidget(self.output_combo, 1)
        self.refresh_devices_button = QPushButton("刷新")
        self.refresh_devices_button.setObjectName("GhostButton")
        self.refresh_devices_button.setCursor(Qt.PointingHandCursor)
        self.refresh_devices_button.clicked.connect(self._refresh_devices)
        output_row.addWidget(self.refresh_devices_button)
        layout.addLayout(output_row)
        self.rate_label = QLabel("")
        self.rate_label.setObjectName("SideMuted")
        layout.addWidget(self.rate_label)
        self.loudness_label = QLabel("等响度：等待音频")
        self.loudness_label.setObjectName("SideMuted")
        self.loudness_label.setWordWrap(True)
        self.loudness_label.setToolTip(
            "按 ITU-R BS.1770 K 加权积分响度，把处理后的声音对齐到未处理原声"
        )
        layout.addWidget(self.loudness_label)
        layout.addWidget(self._divider())

        self.manual_eq_panel = ManualEqPanel(self._manual_eq, self)
        self.manual_eq_panel.eq_changed.connect(self._on_manual_eq_changed)
        layout.addWidget(self.manual_eq_panel)
        layout.addWidget(self._divider())

        layout.addWidget(self._side_title("素材"))
        material_grid = QGridLayout()
        material_grid.setHorizontalSpacing(8)
        material_grid.setVerticalSpacing(8)
        self.quick_import_curve_button = QPushButton("导入曲线")
        self.quick_import_curve_button.setObjectName("GhostButton")
        self.quick_import_curve_button.setCursor(Qt.PointingHandCursor)
        self.quick_import_curve_button.clicked.connect(self._import_curves_quick)
        self.curve_library_button = QPushButton("曲线库")
        self.curve_library_button.setObjectName("GhostButton")
        self.curve_library_button.setCursor(Qt.PointingHandCursor)
        self.curve_library_button.clicked.connect(lambda: self._open_library(0))
        self.photo_library_button = QPushButton("照片库")
        self.photo_library_button.setObjectName("GhostButton")
        self.photo_library_button.setCursor(Qt.PointingHandCursor)
        self.photo_library_button.clicked.connect(lambda: self._open_library(1))
        self.cover_library_button = QPushButton("封面库")
        self.cover_library_button.setObjectName("GhostButton")
        self.cover_library_button.setCursor(Qt.PointingHandCursor)
        self.cover_library_button.clicked.connect(lambda: self._open_library(2))
        material_grid.addWidget(self.quick_import_curve_button, 0, 0)
        material_grid.addWidget(self.curve_library_button, 0, 1)
        material_grid.addWidget(self.photo_library_button, 1, 0)
        material_grid.addWidget(self.cover_library_button, 1, 1)
        layout.addLayout(material_grid)
        layout.addStretch(1)
        return sidebar

    # 初始数据

    def _load_initial_state(self) -> None:
        self.player.set_volume(self._volume / 100.0)
        self._headphones = self.repository.list_headphones()
        self._all_tracks = self.repository.list_tracks()
        self._load_playlists(initial=True)
        self._load_queue_state()

        sidebar_visible = self._setting_bool("ui/sidebar_visible", True)
        self._set_sidebar_visible(sidebar_visible, animate=False, persist=False)
        self._refresh_devices(initial=True)
        self._rebuild_track_list()
        self._rebuild_headphone_combos()
        self._update_stage()
        self._update_enabled()

        last_track_id = self._setting_int("playback/last_track_id", None)
        track = self._track_by_id(last_track_id)
        if track is not None and all(item.id != track.id for item in self._queue_tracks()):
            track = None
        if track is None and self._queue_tracks():
            track = self._queue_tracks()[0]
        if track is None:
            track = self._track_by_id(last_track_id)
        if track is None and self._all_tracks:
            track = self._all_tracks[0]
        if track is not None:
            self._load_track(track.id, autoplay=False)
        else:
            self._clear_current_track_ui()

    def _valid_headphone_id(self, value) -> int | None:
        if value is None or value == "":
            return None
        try:
            headphone_id = int(value)
        except (TypeError, ValueError):
            return None
        return headphone_id if self._headphone_by_id(headphone_id) is not None else None

    def _headphone_by_id(self, headphone_id: int | None) -> Headphone | None:
        if headphone_id is None:
            return None
        for headphone in self._headphones:
            if headphone.id == headphone_id:
                return headphone
        return None

    def _track_cover_path(self, track: Track | None) -> str | None:
        if track is not None and track.cover is not None:
            cover = Path(track.cover.path)
            if cover.is_file():
                return str(cover)
        if self._default_cover_path is not None and Path(self._default_cover_path).is_file():
            return str(self._default_cover_path)
        return None

    def _track_by_id(self, track_id: int | None) -> Track | None:
        if track_id is None:
            return None
        for track in self._all_tracks:
            if track.id == track_id:
                return track
        return None

    def _load_playlists(self, *, initial: bool) -> None:
        self._playlists = self.repository.list_playlists()
        if initial:
            raw = self.settings.value("ui/playlist_id")
            try:
                self._playlist_id = int(raw) if raw not in (None, "", "None") else None
            except (TypeError, ValueError):
                self._playlist_id = None
            self._favorites_only = self._setting_bool("ui/favorites_only", False)
        if self._playlist_id is not None and all(
            playlist.id != self._playlist_id for playlist in self._playlists
        ):
            self._playlist_id = None
        if self._favorites_only:
            self._playlist_id = None
        self._rebuild_playlist_combo()
        self._refresh_queue_tracks()

    def _rebuild_playlist_combo(self) -> None:
        self.playlist_combo.blockSignals(True)
        self.playlist_combo.clear()
        self.playlist_combo.addItem("全部歌曲", None)
        self.playlist_combo.addItem("喜欢的歌", "favorites")
        for playlist in self._playlists:
            self.playlist_combo.addItem(playlist.name, playlist.id)
        for root in self._folders.roots():
            path = Path(root)
            self.playlist_combo.addItem("文件夹：" + (path.name or root), "folder:" + root)
            self.playlist_combo.setItemData(self.playlist_combo.count()-1, root, Qt.ToolTipRole)
        if self._folder_root and self._folder_subdir:
            self.playlist_combo.addItem("子目录：" + Path(self._folder_subdir).name, "subdir")
        if self._folder_root:
            index = self.playlist_combo.findData("subdir" if self._folder_subdir else "folder:" + self._folder_root)
        elif self._favorites_only:
            index = self.playlist_combo.findData("favorites")
        elif self._playlist_id is not None:
            index = self.playlist_combo.findData(self._playlist_id)
        else:
            index = 0
        if index >= 0:
            self.playlist_combo.setCurrentIndex(index)
        self.playlist_combo.blockSignals(False)
        self._update_queue_actions()

    def _refresh_queue_tracks(self) -> None:
        if self._folder_root:
            self._tracks = self._folders.tracks(self._folder_root, self._all_tracks, self._folder_subdir)
        elif self._favorites_only:
            self._tracks = [track for track in self._all_tracks if track.favorite]
        elif self._playlist_id is None:
            self._tracks = list(self._all_tracks)
        else:
            self._tracks = self.repository.list_playlist_tracks(self._playlist_id)
        query = self.search_edit.text().strip().lower() if hasattr(self, "search_edit") else ""
        tokens = [token for token in query.split() if token]
        if tokens:
            self._tracks = [
                track
                for track in self._tracks
                if all(
                    token
                    in f"{track.title} {track.artist} {track.album}".lower()
                    for token in tokens
                )
            ]
        self._tracks = self._sort_tracks(self._tracks)
        if not self._queue_ids:
            self._regenerate_shuffle_order()

    def _sort_tracks(self, tracks: list[Track]) -> list[Track]:
        key = self._library_sort
        if key == "artist":
            return sorted(tracks, key=lambda t: ((t.artist or "").casefold(), t.album.casefold(), t.title.casefold(), t.id))
        if key == "title":
            return sorted(tracks, key=lambda t: (t.title.casefold(), (t.artist or "").casefold(), t.id))
        if key == "album":
            return sorted(tracks, key=lambda t: ((t.album or "").casefold(), (t.artist or "").casefold(), t.title.casefold(), t.id))
        if key == "plays":
            return sorted(tracks, key=lambda t: (-int(t.play_count or 0), (t.artist or "").casefold(), t.title.casefold(), t.id))
        return sorted(tracks, key=lambda t: (t.added_at or "", t.id), reverse=True)

    def _queue_tracks(self) -> list[Track]:
        by_id = {track.id: track for track in self._all_tracks}
        return [by_id[tid] for tid in self._queue_ids if tid in by_id]

    def _display_tracks(self) -> list[Track]:
        return self._queue_tracks() if self._left_mode == "queue" else self._tracks

    def _load_queue_state(self) -> None:
        valid = {track.id for track in self._all_tracks}
        saved = []
        raw = self.settings.value("playback/queue", "")
        if raw:
            try:
                parsed = json.loads(str(raw))
                if isinstance(parsed, list):
                    saved = [int(value) for value in parsed if int(value) in valid]
            except (TypeError, ValueError, json.JSONDecodeError):
                saved = []
        self._queue_ids = saved or [track.id for track in self._tracks]
        self._regenerate_shuffle_order()

    def _save_queue_state(self) -> None:
        self.settings.setValue("playback/queue", json.dumps(self._queue_ids))
        self.settings.sync()

    def _regenerate_shuffle_order(self) -> None:
        if self._play_mode != "shuffle":
            self._shuffle_order = []
            return
        order = [track.id for track in self._queue_tracks()] if self._queue_ids else [track.id for track in self._tracks]
        random.shuffle(order)
        self._shuffle_order = order

    def _update_left_mode_ui(self) -> None:
        if not hasattr(self, "sort_combo"):
            return
        library = self._left_mode == "library"
        self.library_mode_button.setChecked(library)
        self.queue_mode_button.setChecked(not library)
        self.search_edit.setVisible(library)
        self.playlist_label.setVisible(library)
        self.playlist_combo.setVisible(library)
        self.new_playlist_button.setVisible(library)
        self.manage_playlist_button.setVisible(library)
        self.folder_browser_button.setVisible(library)
        self.playlist_browser_button.setVisible(library)
        self.library_title_label.setText("音乐库" if library else "当前播放队列")

    def _set_left_mode(self, mode: str) -> None:
        if mode not in {key for key, _ in LEFT_MODES}:
            return
        self._left_mode = mode
        self.settings.setValue("ui/left_mode", mode)
        self._update_left_mode_ui()
        self._rebuild_track_list()
        self._update_queue_actions()

    def _on_sort_changed(self, _index: int) -> None:
        key = str(self.sort_combo.currentData() or "added_desc")
        if key not in {item for item, _ in LIBRARY_SORTS}:
            return
        self._library_sort = key
        self.settings.setValue("ui/library_sort", key)
        if self._left_mode == "queue":
            ordered = self._sort_tracks(self._queue_tracks())
            self._queue_ids = [track.id for track in ordered]
            self._save_queue_state()
            self._regenerate_shuffle_order()
        else:
            self._refresh_queue_tracks()
        self._rebuild_track_list()
        self._schedule_prefetch()

    def _update_queue_actions(self) -> None:
        if not hasattr(self, "remove_track_button"):
            return
        if self._folder_root:
            self.remove_track_button.setText("隐藏")
            self.remove_track_button.setToolTip("从这个文件夹的浏览结果中隐藏，不删除歌曲")
        elif self._favorites_only:
            self.remove_track_button.setText("取消喜欢")
            self.remove_track_button.setToolTip("从喜欢的歌里移除当前歌曲")
        elif self._playlist_id is None:
            self.remove_track_button.setText("移除")
            self.remove_track_button.setToolTip("从曲库移除当前歌曲，不会删除磁盘文件")
        else:
            self.remove_track_button.setText("从歌单移除")
            self.remove_track_button.setToolTip("只从当前歌单移除，不会删除曲库和磁盘文件")
        if hasattr(self, "manage_playlist_button"):
            self.manage_playlist_button.setEnabled(self._playlist_id is not None)

    def _select_folder(self, root: str = "", subdir: str = "") -> None:
        self._folder_root, self._folder_subdir = root, subdir if root else ""
        self.settings.setValue("ui/folder_root", self._folder_root)
        self.settings.setValue("ui/folder_subdir", self._folder_subdir)
        if root:
            self._favorites_only = False
            self._playlist_id = None
            self.settings.setValue("ui/playlist_id", "")
            self.settings.setValue("ui/favorites_only", False)

    def _on_playlist_changed(self, _index: int) -> None:
        data = self.playlist_combo.currentData()
        if data == "subdir":
            return
        if isinstance(data, str) and data.startswith("folder:"):
            self._select_folder(data[7:])
            self._load_playlists(initial=False)
            self._rebuild_track_list()
            return
        was_folder = bool(self._folder_root)
        self._select_folder()
        if data == "favorites":
            self._favorites_only = True
            self._playlist_id = None
        elif data is None:
            self._favorites_only = False
            self._playlist_id = None
        else:
            self._favorites_only = False
            self._playlist_id = int(data)
        self.settings.setValue(
            "ui/playlist_id", "" if self._playlist_id is None else self._playlist_id
        )
        self.settings.setValue("ui/favorites_only", self._favorites_only)
        if was_folder:
            self._rebuild_playlist_combo()
        self._refresh_queue_tracks()
        self._update_queue_actions()
        self._rebuild_track_list()

    def _on_search_text_changed(self, _text: str) -> None:
        self._search_timer.start()

    def _apply_search(self) -> None:
        self._refresh_queue_tracks()
        self._rebuild_track_list()
        self._update_queue_actions()

    def _on_play_mode_changed(self, _index: int) -> None:
        mode = self.play_mode_combo.currentData()
        if mode not in {value for value, _ in PLAY_MODES}:
            return
        self._play_mode = str(mode)
        self.settings.setValue("playback/mode", self._play_mode)
        self._regenerate_shuffle_order()
        labels = dict(PLAY_MODES)
        self._set_status(f"播放模式：{labels.get(self._play_mode, self._play_mode)}")
        self._schedule_prefetch()

    def _update_favorite_button(self) -> None:
        if not hasattr(self, "favorite_button"):
            return
        has_track = self._current_track is not None
        favorite = bool(has_track and self._current_track.favorite)
        self.favorite_button.blockSignals(True)
        self.favorite_button.setEnabled(has_track)
        self.favorite_button.setChecked(favorite)
        self.favorite_button.setText("♥ 已喜欢" if favorite else "♡ 喜欢")
        self.favorite_button.blockSignals(False)
        if hasattr(self, "cover_button"):
            self.cover_button.setEnabled(has_track)

    def _on_favorite_toggled(self, checked: bool) -> None:
        if self._current_track is None:
            return
        self._set_track_favorite(self._current_track.id, checked)

    def _set_track_favorite(self, track_id: int, favorite: bool) -> None:
        self.repository.set_track_favorite(track_id, favorite)
        for collection in (self._all_tracks, self._tracks):
            for track in collection:
                if track.id == track_id:
                    track.favorite = favorite
        if self._current_track is not None and self._current_track.id == track_id:
            self._current_track.favorite = favorite
        if self._favorites_only:
            scroll = self.track_list.verticalScrollBar().value()
            self._refresh_queue_tracks()
            self._rebuild_track_list()
            self.track_list.verticalScrollBar().setValue(scroll)
        else:
            for row in range(self.track_list.count()):
                item = self.track_list.item(row)
                if item.data(TRACK_ID_ROLE) == track_id:
                    item.setData(TRACK_FAVORITE_ROLE, favorite)
        self._update_favorite_button()
        self._set_status("已喜欢" if favorite else "已取消喜欢")

    # 曲目列表

    def _rebuild_track_list(self) -> None:
        self._updating_ui = True
        self.track_list.blockSignals(True)
        self.track_list.clear()
        self.track_list.itemDelegate().thumbnails.reset(self._default_cover_path)
        current_id = self._current_track.id if self._current_track else None
        selected_row = -1
        display_tracks = self._display_tracks()
        for index, track in enumerate(display_tracks):
            item = QListWidgetItem()
            item.setData(TRACK_ID_ROLE, track.id)
            item.setData(TRACK_TITLE_ROLE, track.title)
            item.setData(TRACK_ARTIST_ROLE, track.artist or "未知艺人")
            item.setData(
                TRACK_DURATION_ROLE,
                format_timecode(track.duration_ms, compact=True),
            )
            item.setData(TRACK_FAVORITE_ROLE, bool(track.favorite))
            item.setData(TRACK_CURRENT_ROLE, track.id == current_id)
            # 可见行才在后台读取封面，避免筛选和排序时逐曲访问磁盘。
            item.setData(TRACK_COVER_ROLE, str(track.cover.path) if track.cover else "")
            item.setText(f"{track.title} {track.artist}".strip())
            item.setSizeHint(QSize(0, self._track_row_height()))
            self.track_list.addItem(item)
            if track.id == current_id:
                selected_row = index
        if selected_row >= 0:
            self.track_list.setCurrentRow(selected_row)
        self.track_list.blockSignals(False)
        if hasattr(self, "library_count_label"):
            self.library_count_label.setText(f"{len(display_tracks)} 首")
        self._updating_ui = False

    def _update_track_indicators(self) -> None:
        current_id = self._current_track.id if self._current_track is not None else None
        for index in range(self.track_list.count()):
            item = self.track_list.item(index)
            is_current = current_id is not None and item.data(TRACK_ID_ROLE) == current_id
            if bool(item.data(TRACK_CURRENT_ROLE)) != is_current:
                item.setData(TRACK_CURRENT_ROLE, is_current)

    def _sync_track_selection(self) -> None:
        current_id = self._current_track.id if self._current_track is not None else None
        selected_row = -1
        if current_id is not None:
            for index in range(self.track_list.count()):
                if self.track_list.item(index).data(TRACK_ID_ROLE) == current_id:
                    selected_row = index
                    break
        self.track_list.blockSignals(True)
        if selected_row >= 0:
            self.track_list.setCurrentRow(selected_row)
        else:
            self.track_list.clearSelection()
            self.track_list.setCurrentRow(-1)
        self.track_list.blockSignals(False)

    def _hide_track_preview(self, *_args) -> None:
        if hasattr(self, "_track_hover_timer"):
            self._track_hover_timer.stop()
        self._pending_hover_track_id = None
        if hasattr(self, "_track_hover_preview"):
            self._track_hover_preview.hide()

    def _on_track_hovered(self, track_id: int) -> None:
        self._hide_track_preview()
        if self._track_by_id(track_id) is None:
            return
        self._pending_hover_track_id = track_id
        self._track_hover_timer.start()

    def _show_track_hover_preview(self) -> None:
        track_id = self._pending_hover_track_id
        self._pending_hover_track_id = None
        if track_id is None or not self.track_list.viewport().underMouse():
            return
        track = self._track_by_id(track_id)
        if track is None:
            return
        self._track_hover_preview.show_track(track, QCursor.pos(), self._track_cover_path(track))

    def _on_track_heart_clicked(self, track_id: int) -> None:
        self._hide_track_preview()
        track = self._track_by_id(track_id)
        if track is None:
            return
        self._set_track_favorite(track_id, not track.favorite)

    def _on_track_double_clicked(self, item: QListWidgetItem) -> None:
        self._hide_track_preview()
        track_id = int(item.data(TRACK_ID_ROLE))
        if self._left_mode == "library":
            self._set_queue_from_library()
        self._play_now(track_id)

    def _set_queue_from_library(self) -> None:
        self._queue_ids = [track.id for track in self._tracks]
        self._save_queue_state()
        self._regenerate_shuffle_order()
        if self._left_mode == "queue":
            self._rebuild_track_list()
        self._schedule_prefetch()

    def _queue_add_next(self, track_id: int) -> None:
        queue = list(self._queue_ids)
        current_id = self._current_track.id if self._current_track is not None else None
        if current_id is not None and current_id in queue:
            index = queue.index(current_id)
            if index + 1 < len(queue) and queue[index + 1] == track_id:
                self._set_status("这首歌已经在下一首")
                return
            queue.insert(index + 1, track_id)
        else:
            queue.insert(0, track_id)
        self._queue_ids = queue
        self._save_queue_state()
        self._regenerate_shuffle_order()
        if self._play_mode == "shuffle":
            order = [value for value in self._shuffle_order if value != track_id]
            if current_id is not None and current_id in order:
                order.insert(order.index(current_id) + 1, track_id)
            else:
                order.insert(0, track_id)
            self._shuffle_order = order
        if self._left_mode == "queue":
            self._rebuild_track_list()
        track = self._track_by_id(track_id)
        self._set_status(f"下一首播放：{track.title if track else track_id}")
        self._schedule_prefetch()

    def _queue_append(self, track_id: int) -> None:
        self._queue_ids = [*self._queue_ids, track_id]
        self._save_queue_state()
        self._regenerate_shuffle_order()
        if self._play_mode == "shuffle":
            order = [value for value in self._shuffle_order if value != track_id]
            order.append(track_id)
            self._shuffle_order = order
        if self._left_mode == "queue":
            self._rebuild_track_list()
        track = self._track_by_id(track_id)
        self._set_status(f"已添加到队列末尾：{track.title if track else track_id}")
        self._schedule_prefetch()

    def _queue_play_now(self, track_id: int) -> None:
        if self._left_mode == "library":
            self._set_queue_from_library()
        self._play_now(track_id)
        if self._left_mode == "queue":
            self._rebuild_track_list()

    def _play_now(self, track_id: int) -> None:
        track = self._track_by_id(track_id)
        if track is None:
            return
        if self._current_track is not None and track_id == self._current_track.id:
            if not self.player.playing:
                self._toggle_play()
            return
        self._load_track(track_id, autoplay=True)

    # 曲目加载

    def _load_track(self, track_id: int, *, autoplay: bool) -> None:
        track = self._track_by_id(track_id)
        if track is None:
            return
        if (
            self._current_track is not None
            and self._current_track.id == track_id
            and self._current_result is not None
            and not self._render_pending
        ):
            if autoplay:
                self._toggle_play()
            return

        keep_rig = self._current_track is not None and bool(self._segments)
        keep_source = self._source_id if keep_rig else None
        keep_target = self._selected_target_id() if keep_rig else None

        was_playing = self.player.playing or autoplay
        self.player.pause()
        self.player.clear()
        self.player.set_original(False)
        self.ab_button.blockSignals(True)
        self.ab_button.setChecked(False)
        self.ab_button.blockSignals(False)
        self._render_pending = False
        self._latest_job_id = -1
        self._current_result = None
        self._finished_handled = False
        self._current_track = track
        self._play_counted = False
        self._clear_timeline_history()
        self._playhead_ms = 0
        self._pending_position_ms = 0
        self._pending_resume = was_playing

        scene = self.repository.get_scene(track.id)
        if scene is None:
            last_source = self._valid_headphone_id(self.settings.value("audio/source_id"))
            last_target = self._valid_headphone_id(self.settings.value("audio/target_id"))
            scene = self.repository.ensure_scene(
                track.id,
                track.duration_ms,
                source_id=last_source,
                target_id=last_target,
            )
        self._scene = scene
        self._source_id = scene.source_id
        self._segments = canonical_segments(scene.drafts(), track.duration_ms)
        if not self._segments:
            self._segments = [SegmentDraft(0, track.duration_ms, None)]
        if keep_rig:
            self._source_id = keep_source
            self._segments[0].target_id = keep_target
        if self._scene is not None and (
            [seg.to_draft() for seg in self._scene.segments] != self._segments
            or self._scene.source_id != self._source_id
        ):
            self._scene = self.repository.save_scene(
                self._scene.id,
                track.id,
                self._source_id,
                self._scene.crossfade_ms,
                self._segments,
                track.duration_ms,
            )
            self._segments = self._scene.drafts()
        self._crossfade_ms = self._scene.crossfade_ms
        self._selected_segment_index = 0 if self._segments else -1
        self.settings.setValue("playback/last_track_id", track.id)
        self.settings.setValue(
            "audio/source_id", "" if self._source_id is None else self._source_id
        )
        selected_target = self._segments[0].target_id if self._segments else None
        self.settings.setValue(
            "audio/target_id", "" if selected_target is None else selected_target
        )

        self._rebuild_headphone_combos()
        self._select_segment(self._selected_segment_index, update_stage=False)
        self._set_crossfade_spin(self._crossfade_ms)
        self.timeline.set_waveform(track.duration_ms, None)
        self.timeline.set_segments(self._segments, self._target_names())
        self.timeline.set_playhead(0)
        self.timeline.set_selected_index(self._selected_segment_index)
        self._update_track_indicators()
        self._sync_track_selection()
        self._update_time_ui()
        self._update_stage()
        self._update_enabled()
        self._update_favorite_button()
        self._request_render(resume=was_playing, position_ms=0)

    def _clear_current_track_ui(self) -> None:
        self._current_track = None
        self._scene = None
        self._segments = []
        self._clear_timeline_history()
        self._source_id = None
        self._selected_segment_index = -1
        self._current_result = None
        self._render_pending = False
        self._render_keep_playing = False
        self._latest_job_id = -1
        self._playhead_ms = 0
        self._pending_position_ms = 0
        self._pending_resume = False
        self.player.clear()
        self.player.set_original(False)
        self.ab_button.blockSignals(True)
        self.ab_button.setChecked(False)
        self.ab_button.blockSignals(False)
        self._rebuild_headphone_combos()
        self.timeline.set_waveform(0, None)
        self.timeline.set_segments([], self._target_names())
        self.timeline.set_playhead(0)
        self.timeline.set_selected_index(-1)
        self._update_time_ui()
        self._update_stage()
        self._update_enabled()
        self._update_favorite_button()
        self._update_track_indicators()
        self._sync_track_selection()
        if hasattr(self, "loudness_label"):
            self.loudness_label.setText("等响度：等待音频")
        if hasattr(self, "interval_loudness_spin"):
            self.interval_loudness_spin.setValue(0.0)
        self._set_status("请导入歌曲")

    # 耳机下拉与时间段

    def _rebuild_headphone_combos(self) -> None:
        self._updating_ui = True
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        self.source_combo.addItem("未选择", None)
        for headphone in self._headphones:
            self.source_combo.addItem(headphone.name, headphone.id)
        if self._source_id is not None:
            index = self.source_combo.findData(self._source_id)
            self.source_combo.setCurrentIndex(index if index >= 0 else 0)
        else:
            self.source_combo.setCurrentIndex(0)
        self.source_combo.blockSignals(False)

        selected_target = self._selected_target_id()
        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        self.target_combo.addItem("原声", None)
        for headphone in self._headphones:
            self.target_combo.addItem(headphone.name, headphone.id)
        if selected_target is not None:
            index = self.target_combo.findData(selected_target)
            self.target_combo.setCurrentIndex(index if index >= 0 else 0)
        else:
            self.target_combo.setCurrentIndex(0)
        self.target_combo.blockSignals(False)
        style_combo_popup(self.source_combo)
        style_combo_popup(self.target_combo)
        self._updating_ui = False

    def _target_names(self) -> dict[int | None, str]:
        names: dict[int | None, str] = {None: "原声"}
        for headphone in self._headphones:
            names[headphone.id] = headphone.name
        return names

    def _selected_target_id(self) -> int | None:
        if 0 <= self._selected_segment_index < len(self._segments):
            return self._segments[self._selected_segment_index].target_id
        return None

    def _selected_segment(self) -> SegmentDraft | None:
        if 0 <= self._selected_segment_index < len(self._segments):
            return self._segments[self._selected_segment_index]
        return None

    def _select_segment(self, index: int, *, update_stage: bool = True) -> None:
        if not self._segments:
            self._selected_segment_index = -1
        else:
            self._selected_segment_index = max(0, min(index, len(self._segments) - 1))
        self.timeline.set_selected_index(self._selected_segment_index)
        self._updating_ui = True
        target_id = self._selected_target_id()
        if target_id is None:
            self.target_combo.setCurrentIndex(0)
        else:
            found = self.target_combo.findData(target_id)
            self.target_combo.setCurrentIndex(found if found >= 0 else 0)
        self._updating_ui = False
        segment = self._selected_segment()
        if segment is not None:
            self.start_edit.setText(format_timecode(segment.start_ms))
            self.end_edit.setText(format_timecode(segment.end_ms))
            self.interval_loudness_spin.setValue(float(segment.manual_gain_db))
        else:
            self.start_edit.clear()
            self.end_edit.clear()
            self.interval_loudness_spin.setValue(0.0)
        if update_stage:
            self._update_target_tile()
            self._update_rig_warning()
            self._last_stage_target_id = self._stage_target_id()

    def _on_source_changed(self, _index: int) -> None:
        if self._updating_ui:
            return
        headphone_id = self.source_combo.currentData()
        if headphone_id == self._source_id:
            return
        self._source_id = headphone_id
        self.settings.setValue(
            "audio/source_id", "" if headphone_id is None else headphone_id
        )
        self._save_scene()
        self._update_stage()
        self._request_render()

    def _on_target_changed(self, _index: int) -> None:
        if self._updating_ui:
            return
        segment = self._selected_segment()
        if segment is None:
            return
        target_id = self.target_combo.currentData()
        if target_id == segment.target_id:
            return
        duration = self._track_duration_ms()
        try:
            updated = set_range_target(
                self._segments, duration, segment.start_ms, segment.end_ms, target_id
            )
        except ValueError as exc:
            self._set_status(str(exc))
            return
        old_start = segment.start_ms
        self._push_timeline_undo()
        self._segments = updated
        self._selected_segment_index = segment_index_at(self._segments, old_start)
        self.settings.setValue(
            "audio/target_id", "" if target_id is None else target_id
        )
        self._save_scene()
        self._refresh_timeline()
        self._select_segment(self._selected_segment_index)
        self._update_stage()
        self._request_render()

    def _apply_time_range(self) -> None:
        if self._current_track is None:
            return
        try:
            start_ms = parse_timecode(self.start_edit.text())
            end_ms = parse_timecode(self.end_edit.text())
        except ValueError as exc:
            QMessageBox.information(self, "时间格式", str(exc))
            return
        duration = self._track_duration_ms()
        if start_ms < 0 or end_ms > duration or end_ms <= start_ms:
            QMessageBox.information(
                self,
                "时间范围",
                "时间范围需要位于歌曲内，并且结束时间晚于开始时间。",
            )
            return
        target_id = self.target_combo.currentData()
        try:
            updated = set_range_target(self._segments, duration, start_ms, end_ms, target_id)
        except ValueError as exc:
            QMessageBox.information(self, "时间段", str(exc))
            return
        self._push_timeline_undo()
        self._segments = updated
        self._selected_segment_index = segment_index_at(self._segments, start_ms)
        if target_id is not None:
            self.settings.setValue("audio/target_id", target_id)
        self._save_scene()
        self._refresh_timeline()
        self._select_segment(self._selected_segment_index)
        self._update_stage()
        self._request_render()

    def _apply_range_loudness(self) -> None:
        if self._current_track is None:
            return
        try:
            start_ms = parse_timecode(self.start_edit.text())
            end_ms = parse_timecode(self.end_edit.text())
        except ValueError as exc:
            QMessageBox.information(self, "时间格式", str(exc))
            return
        duration = self._track_duration_ms()
        if start_ms < 0 or end_ms > duration or end_ms <= start_ms:
            QMessageBox.information(
                self,
                "时间范围",
                "时间范围需要位于歌曲内，并且结束时间晚于开始时间。",
            )
            return
        gain_db = float(self.interval_loudness_spin.value())
        try:
            updated = set_range_loudness(
                self._segments, duration, start_ms, end_ms, gain_db
            )
        except ValueError as exc:
            QMessageBox.information(self, "区间响度", str(exc))
            return
        if updated == self._segments:
            self._set_status("区间响度没有变化")
            return
        self._push_timeline_undo()
        self._segments = updated
        self._selected_segment_index = segment_index_at(self._segments, start_ms)
        self._save_scene()
        self._refresh_timeline()
        self._select_segment(self._selected_segment_index)
        self._update_stage()
        self._request_render()

    def _split_at_playhead(self) -> None:
        if not self._segments:
            return
        position = self._playhead_position_for_edit()
        old_count = len(self._segments)
        updated = split_at(self._segments, position)
        if len(updated) == old_count:
            self._set_status("播放头位于段落边界")
            return
        self._push_timeline_undo()
        self._segments = updated
        self._selected_segment_index = segment_index_at(self._segments, position)
        self._save_scene()
        self._refresh_timeline()
        self._select_segment(self._selected_segment_index)
        self._update_stage()
        self._request_render()

    def _delete_selected_segment(self) -> None:
        segment = self._selected_segment()
        if segment is None:
            return
        old_start = segment.start_ms
        updated = remove_segment(
            self._segments, self._track_duration_ms(), self._selected_segment_index
        )
        self._push_timeline_undo()
        self._segments = updated
        self._selected_segment_index = segment_index_at(self._segments, old_start)
        self._save_scene()
        self._refresh_timeline()
        self._select_segment(self._selected_segment_index)
        self._update_stage()
        self._request_render()

    def _set_whole_track_target(self) -> None:
        if self._current_track is None:
            return
        if len(self._segments) > 1:
            answer = QMessageBox.question(
                self,
                "整首使用一个目标",
                "这会清除其他时间段的目标和区间响度设置，整首歌使用当前目标。继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        target_id = self.target_combo.currentData()
        duration = self._track_duration_ms()
        if (
            len(self._segments) == 1
            and self._segments[0].start_ms == 0
            and self._segments[0].end_ms == duration
            and self._segments[0].target_id == target_id
        ):
            return
        self._push_timeline_undo()
        self._segments = [SegmentDraft(0, duration, target_id)]
        self._selected_segment_index = 0
        if target_id is not None:
            self.settings.setValue("audio/target_id", target_id)
        self._save_scene()
        self._refresh_timeline()
        self._select_segment(0)
        self._update_stage()
        self._request_render()

    def _update_plugin_button(self) -> None:
        if not hasattr(self, "top_plugins_button"):
            return
        parts = []
        if self._audio_fx.crossfeed_enabled:
            label = CROSSFEED_PRESET_LABELS.get(self._audio_fx.crossfeed_preset, "")
            parts.append(f"Crossfeed：{label}")
        if self._audio_fx.reverb_enabled:
            label = REVERB_PRESET_LABELS.get(self._audio_fx.reverb_preset, "")
            parts.append(
                f"场景混响：{label}，{round(self._audio_fx.reverb_mix * 100)}%"
            )
        if hasattr(self, "plugin_workspace"):
            device_status, device_active = self.plugin_workspace.device_page.card_status()
            if device_active:
                parts.append(f"器材模拟：{device_status}")
        status = "；".join(parts) if parts else "当前未启用"
        self.top_plugins_button.setToolTip(f"打开插件界面：{status}")

    def _discard_embedded_page(self, page: str) -> None:
        """Remove a transient in-window page and discard its unsubmitted edits."""

        dialog = self._embedded_pages.pop(page, None)
        if dialog is None:
            return
        dialog.blockSignals(True)
        self.content_stack.removeWidget(dialog)
        dialog.hide()
        dialog.deleteLater()
        # Playlist/folder edits take effect immediately in the repository,
        # even when the user leaves through the top bar rather than a page
        # action.  Pull those changes into the main player view as well.
        if page == "playlists" and getattr(dialog, "changed", False):
            self._load_playlists(initial=False)
            self._rebuild_track_list()
        elif page == "folders":
            self._all_tracks = self.repository.list_tracks()
            if self._folder_root and self._folder_root not in self._folders.roots():
                self._select_folder()
            self._load_playlists(initial=False)
            self._rebuild_track_list()

    def _install_embedded_page(self, page: str, dialog: QDialog) -> None:
        self._discard_embedded_page(page)
        dialog.embed_as_page()
        self._embedded_pages[page] = dialog
        self.content_stack.addWidget(dialog)

    def _show_page(self, page: str) -> None:
        """Switch among player, plugin, settings and library pages in-window."""

        if page not in {"player", "plugins", "settings", "library", "playlists", "folders"}:
            return
        previous = self._current_page
        if page != previous:
            self._discard_embedded_page(previous)
            if previous == "plugins":
                self.plugin_workspace.device_page.stop_compare(emit=True)
        self._current_page = page
        self._plugin_mode = page == "plugins"
        for button, key in (
            (self.top_plugins_button, "plugins"),
            (self.top_library_button, "library"),
            (self.top_settings_button, "settings"),
        ):
            button.blockSignals(True)
            button.setChecked(page == key)
            button.blockSignals(False)
        for widget in (self.top_add_button, self.sidebar_toggle_button):
            widget.setVisible(page == "player")
        target = {
            "player": self.player_page,
            "plugins": self.plugin_workspace,
            "settings": self._embedded_pages.get("settings"),
            "library": self._embedded_pages.get("library"),
            "playlists": self._embedded_pages.get("playlists"),
            "folders": self._embedded_pages.get("folders"),
        }[page]
        if target is not None:
            self.content_stack.setCurrentWidget(target)
        if page == "plugins":
            self.plugin_workspace.set_audio_fx(self._audio_fx)
            self._set_status("插件：Crossfeed、场景混响、器材模拟；环境声即将推出")

    def _set_plugin_mode(self, enabled: bool) -> None:
        if not hasattr(self, "content_stack") or not hasattr(self, "plugin_workspace"):
            return
        self._show_page("plugins" if enabled else "player")

    def _on_top_library_clicked(self, checked: bool) -> None:
        if checked:
            self._open_library(0)
        elif self._current_page == "library":
            self._show_page("player")

    def _on_top_settings_clicked(self, checked: bool) -> None:
        if checked:
            self._open_settings()
        elif self._current_page == "settings":
            self._show_page("player")

    def _apply_audio_fx(self, fx: AudioFxSettings) -> None:
        self._audio_fx = fx
        save_audio_fx(self.paths.settings_path, self._audio_fx)
        if hasattr(self, "plugin_workspace"):
            self.plugin_workspace.set_audio_fx(fx)
        self._update_plugin_button()
        if self._current_track is not None and self._scene is not None:
            self._request_render(keep_playing=True)

    def _remember_presets(self, old: AudioFxSettings, new: AudioFxSettings) -> None:
        if old.crossfeed_preset != "off":
            self.settings.setValue("audio/crossfeed_last", old.crossfeed_preset)
        if new.crossfeed_preset != "off":
            self.settings.setValue("audio/crossfeed_last", new.crossfeed_preset)
        if old.reverb_enabled:
            self.settings.setValue("audio/reverb_last", old.reverb_preset)
        if new.reverb_enabled:
            self.settings.setValue("audio/reverb_last", new.reverb_preset)
        self.settings.sync()

    def _apply_plugin_fields(self, kind: str, payload: object) -> None:
        from dataclasses import replace

        if not isinstance(payload, dict):
            return
        old = self._audio_fx
        try:
            if kind == "crossfeed":
                preset = str(payload.get("crossfeed_preset", "off"))
                if preset not in CROSSFEED_PRESET_LABELS:
                    preset = "off"
                new = replace(
                    old,
                    crossfeed_preset=preset,
                    crossfeed_level_db=float(payload.get("crossfeed_level_db", old.crossfeed_level_db)),
                    crossfeed_delay_ms=float(payload.get("crossfeed_delay_ms", old.crossfeed_delay_ms)),
                    crossfeed_cutoff_hz=float(payload.get("crossfeed_cutoff_hz", old.crossfeed_cutoff_hz)),
                )
                status = (
                    "Crossfeed：关闭"
                    if preset == "off"
                    else f"Crossfeed：{CROSSFEED_PRESET_LABELS.get(preset, preset)}"
                )
            elif kind == "reverb":
                preset = str(payload.get("reverb_preset", "off"))
                if preset not in REVERB_PRESET_LABELS:
                    preset = "off"
                mix = max(0.0, min(1.0, float(payload.get("reverb_mix", old.reverb_mix))))
                new = replace(old, reverb_preset=preset, reverb_mix=mix)
                label = REVERB_PRESET_LABELS.get(preset, "无")
                status = f"场景混响：{label}，干湿比 {round(mix * 100)}%"
            else:
                return
        except (TypeError, ValueError):
            self._set_status("插件设置无效，尚未应用")
            return
        self._remember_presets(old, new)
        self._apply_audio_fx(new)
        self._set_status(status)

    def _on_device_chain_applied(self, _chain=None) -> None:
        self._update_plugin_button()
        self._set_status("器材模拟已应用")
        if self._current_track is not None and self._scene is not None:
            self._request_render(keep_playing=True)

    def _on_device_compare_changed(self, mode: str, slot: object) -> None:
        page = self.plugin_workspace.device_page
        if mode == "chain":
            self._set_status("器材模拟：整链直通对比（临时，不保存）")
        elif mode == "stage" and slot in DEVICE_SLOTS:
            self._set_status(
                f"器材模拟：只对比当前段「{DEVICE_SLOTS_LABELS[slot]}」（临时，不保存）"
            )
        elif mode == "off":
            self._set_status("器材模拟：已退出直通对比")
        self._update_plugin_button()
        page.set_sample_rate(self._render_sample_rate())
        if self._current_track is not None and self._scene is not None:
            self._request_render(keep_playing=True)

    def _device_chain_for_render(self):
        if not hasattr(self, "plugin_workspace"):
            return None
        page = self.plugin_workspace.device_page
        page.set_sample_rate(self._render_sample_rate())
        return page.effective_chain_for_render()

    def _apply_channel_settings(self, balance: float, left_db: float, right_db: float) -> None:
        from dataclasses import replace

        self._audio_fx = replace(
            self._audio_fx,
            balance=float(balance),
            left_trim_db=float(left_db),
            right_trim_db=float(right_db),
        )
        save_audio_fx(self.paths.settings_path, self._audio_fx)
        if self._current_track is not None and self._scene is not None:
            self._request_render(keep_playing=True)

    def _on_manual_eq_changed(self, eq: ManualEq) -> None:
        self._manual_eq = eq
        save_manual_eq(self.paths.settings_path, eq)
        if self._current_track is not None and self._scene is not None:
            self._request_render(keep_playing=True)
        else:
            self._set_status("手动 EQ 已保存")

    def _on_crossfade_changed(self, value: int) -> None:
        if self._updating_ui:
            return
        if value == self._crossfade_ms:
            return
        self._crossfade_ms = int(value)
        if self._scene is None:
            return
        self._save_scene()
        self._request_render()

    def _set_crossfade_spin(self, value: int) -> None:
        self._updating_ui = True
        self.crossfade_spin.setValue(int(value))
        self._updating_ui = False

    def _clear_timeline_history(self) -> None:
        self._timeline_undo.clear()
        self._timeline_redo.clear()

    def _timeline_snapshot(self) -> tuple[list[SegmentDraft], int]:
        return (
            [segment.copy() for segment in self._segments],
            self._selected_segment_index,
        )

    def _push_timeline_undo(self) -> None:
        if self._current_track is None:
            return
        self._timeline_undo.append(self._timeline_snapshot())
        if len(self._timeline_undo) > 50:
            self._timeline_undo.pop(0)
        self._timeline_redo.clear()

    def _restore_timeline(
        self, snapshot: tuple[list[SegmentDraft], int]
    ) -> None:
        segments, selected_index = snapshot
        self._segments = [segment.copy() for segment in segments]
        if not self._segments:
            self._segments = [SegmentDraft(0, self._track_duration_ms(), None)]
        self._selected_segment_index = max(
            0, min(selected_index, len(self._segments) - 1)
        )
        selected_target = self._selected_target_id()
        self.settings.setValue(
            "audio/target_id", "" if selected_target is None else selected_target
        )
        self._save_scene()
        self._refresh_timeline()
        self._select_segment(self._selected_segment_index)
        self._update_stage()
        self._request_render()

    def _undo_timeline(self) -> None:
        if not self._timeline_undo:
            self._set_status("没有可撤销的时间轴操作")
            return
        self._timeline_redo.append(self._timeline_snapshot())
        snapshot = self._timeline_undo.pop()
        self._restore_timeline(snapshot)
        self._set_status("已撤销时间轴操作")

    def _redo_timeline(self) -> None:
        if not self._timeline_redo:
            self._set_status("没有可重做的时间轴操作")
            return
        self._timeline_undo.append(self._timeline_snapshot())
        snapshot = self._timeline_redo.pop()
        self._restore_timeline(snapshot)
        self._set_status("已重做时间轴操作")

    def _save_scene(self) -> None:
        if self._scene is None or self._current_track is None:
            return
        self._scene = self.repository.save_scene(
            self._scene.id,
            self._current_track.id,
            self._source_id,
            self._crossfade_ms,
            self._segments,
            self._track_duration_ms(),
        )
        self._segments = self._scene.drafts()
        if not self._segments:
            self._segments = [SegmentDraft(0, self._track_duration_ms(), None)]
        self._selected_segment_index = min(
            max(self._selected_segment_index, 0), len(self._segments) - 1
        )

    def _refresh_timeline(self) -> None:
        self._updating_ui = True
        self.timeline.set_segments(self._segments, self._target_names())
        self.timeline.set_selected_index(self._selected_segment_index)
        self._updating_ui = False

    def _track_duration_ms(self) -> int:
        if self._current_track is not None:
            return max(1, self._current_track.duration_ms)
        return 1

    def _playhead_position_for_edit(self) -> int:
        if self._render_pending:
            return self._playhead_ms
        if self.player.ready:
            return self.player.position_ms
        return self._playhead_ms

    # 时间轴与播放

    def _on_timeline_seek(self, position_ms: int) -> None:
        if self._current_track is None:
            return
        self._playhead_ms = max(0, min(self._track_duration_ms(), position_ms))
        if self.player.ready and not self._render_pending:
            self.player.seek_ms(self._playhead_ms)
            self._finished_handled = False
        elif self._render_pending:
            self._pending_position_ms = self._playhead_ms
        self.timeline.set_playhead(self._playhead_ms)
        self._update_time_ui()
        self._update_play_button()

    def _on_timeline_segment_clicked(self, index: int) -> None:
        self._select_segment(index)

    def _shortcut_tooltip(self, label: str, action_id: str) -> str:
        keys = format_keys(self._shortcut_bindings.get(action_id, []))
        return label if keys == "未设置" else f"{label}（{keys}）"

    def _refresh_shortcut_tooltips(self) -> None:
        self.prev_button.setToolTip(self._shortcut_tooltip("上一首", "previous_track"))
        self.play_button.setToolTip(self._shortcut_tooltip("播放或暂停", "play_pause"))
        self.next_button.setToolTip(self._shortcut_tooltip("下一首", "next_track"))
        self.ab_button.setToolTip(
            self._shortcut_tooltip("临时切换未补偿原声，用于 A/B 对比", "ab_toggle")
        )
        self.favorite_button.setToolTip(
            self._shortcut_tooltip("喜欢或取消喜欢当前歌曲", "favorite")
        )
        self.split_button.setToolTip(
            self._shortcut_tooltip("在播放头切分", "split")
        )
        self.delete_segment_button.setToolTip(
            self._shortcut_tooltip("删除当前段", "delete_segment")
        )
        self.add_tracks_button.setToolTip(
            self._shortcut_tooltip("添加歌曲", "add_tracks")
        )
        self.top_add_button.setToolTip(
            self._shortcut_tooltip("添加歌曲", "add_tracks")
        )
        self.import_folder_button.setToolTip(
            self._shortcut_tooltip("导入文件夹", "import_folder")
        )
        self.sidebar_toggle_button.setToolTip(
            self._shortcut_tooltip("收起或展开右栏", "toggle_sidebar")
        )
        self.top_settings_button.setToolTip(
            self._shortcut_tooltip("设置", "open_settings")
        )

    def _run_shortcut(self, action_id: str) -> None:
        handlers = {
            "play_pause": self._toggle_play,
            "previous_track": self._previous_track,
            "next_track": self._next_track,
            "seek_back": lambda: self._seek_relative(-5000),
            "seek_forward": lambda: self._seek_relative(5000),
            "seek_back_fine": lambda: self._seek_relative(-1000),
            "seek_forward_fine": lambda: self._seek_relative(1000),
            "volume_down": lambda: self._change_volume(-5),
            "volume_up": lambda: self._change_volume(5),
            "mute": self._toggle_mute,
            "cycle_play_mode": self._cycle_play_mode,
            "ab_toggle": self._toggle_ab,
            "split": self._split_at_playhead,
            "delete_segment": self._delete_selected_segment,
            "jump_start": lambda: self._on_timeline_seek(0),
            "jump_end": lambda: self._on_timeline_seek(self._track_duration_ms()),
            "previous_segment": lambda: self._cycle_segment(-1),
            "next_segment": lambda: self._cycle_segment(1),
            "undo_timeline": self._undo_timeline,
            "redo_timeline": self._redo_timeline,
            "favorite": self._toggle_current_favorite,
            "focus_search": self._focus_search,
            "play_selected": self._play_selected_track,
            "add_tracks": self._add_tracks,
            "import_folder": self._import_folder,
            "toggle_sidebar": self._toggle_sidebar,
            "open_settings": self._open_settings,
            "shortcut_help": self._show_shortcut_help,
        }
        handler = handlers.get(action_id)
        if handler is not None:
            handler()

    def _seek_relative(self, delta_ms: int) -> None:
        if self._current_track is None:
            return
        base = (
            self.player.position_ms
            if self.player.ready and not self._render_pending
            else self._playhead_ms
        )
        self._on_timeline_seek(base + delta_ms)

    def _change_volume(self, delta: int) -> None:
        value = max(0, min(100, self._volume + delta))
        self.volume_slider.setValue(value)

    def _toggle_mute(self) -> None:
        if self._muted:
            self._muted = False
            if self._volume == 0 and self._volume_before_mute > 0:
                self._volume = self._volume_before_mute
            self.player.set_volume(self._volume / 100.0)
            self.volume_slider.blockSignals(True)
            self.volume_slider.setValue(self._volume)
            self.volume_slider.blockSignals(False)
            self.volume_label.setText("音量")
            self._set_status("已取消静音")
            return
        if self._volume > 0:
            self._volume_before_mute = self._volume
        self._muted = True
        self.player.set_volume(0.0)
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(0)
        self.volume_slider.blockSignals(False)
        self.volume_label.setText("已静音")
        self._set_status("已静音")

    def _toggle_ab(self) -> None:
        if self.ab_button.isEnabled():
            self.ab_button.toggle()

    def _cycle_segment(self, direction: int) -> None:
        if not self._segments:
            return
        index = max(0, min(self._selected_segment_index, len(self._segments) - 1))
        target = max(0, min(index + direction, len(self._segments) - 1))
        if target == index:
            self._set_status("已经是第一段" if direction < 0 else "已经是最后一段")
            return
        self._select_segment(target)
        self._on_timeline_seek(self._segments[target].start_ms)
        self._set_status(f"第 {target + 1} 段")

    def _toggle_current_favorite(self) -> None:
        if self._current_track is None:
            return
        self._set_track_favorite(
            self._current_track.id, not self._current_track.favorite
        )

    def _focus_search(self) -> None:
        if self._left_mode != "library":
            self._set_left_mode("library")
        self.search_edit.setFocus(Qt.ShortcutFocusReason)
        self.search_edit.selectAll()

    def _play_selected_track(self) -> None:
        item = self.track_list.currentItem()
        if item is None:
            self._set_status("请先选择歌曲")
            return
        self._on_track_double_clicked(item)

    def _cycle_play_mode(self) -> None:
        modes = [mode for mode, _label in PLAY_MODES]
        try:
            index = modes.index(self._play_mode)
        except ValueError:
            index = -1
        next_mode = modes[(index + 1) % len(modes)]
        found = self.play_mode_combo.findData(next_mode)
        if found >= 0:
            self.play_mode_combo.setCurrentIndex(found)

    def _show_shortcut_help(self) -> None:
        dialog = ShortcutHelpDialog(self._shortcut_bindings, self)
        dialog.exec()

    def _toggle_play(self) -> None:
        if self._current_result is None and not (
            self._render_pending and self._render_keep_playing and self.player.ready
        ):
            return
        if self._render_pending and not self._render_keep_playing:
            return
        if not self.player.ready:
            return
        if self.player.playing:
            self.player.pause()
            if self._render_pending:
                self._pending_resume = False
            self._update_play_button()
            return
        if self.player.finished or self.player.position_frames >= self.player.duration_frames:
            self.player.seek_frames(0)
            self._playhead_ms = 0
            self.timeline.set_playhead(0)
            self._play_counted = False
        self._record_play_if_needed()
        try:
            self.player.play()
        except AudioDeviceError as exc:
            self._set_status(str(exc), warning=True)
            QMessageBox.warning(self, "音频输出", str(exc))
            return
        self._finished_handled = False
        self._update_play_button()
        self._update_time_ui()

    def _on_ab_toggled(self, checked: bool) -> None:
        self.player.set_original(checked)
        self._update_target_tile()
        self._update_stage_status()

    def _record_play_if_needed(self) -> None:
        if self._play_counted or self._current_track is None:
            return
        self._play_counted = True
        track_id = self._current_track.id
        count = self.repository.increment_play_count(track_id)
        self._current_track.play_count = count
        for track in self._all_tracks:
            if track.id == track_id:
                track.play_count = count
        for track in self._tracks:
            if track.id == track_id:
                track.play_count = count

    def _queue_neighbor(self, direction: int, *, wrap: bool):
        queue = self._queue_tracks()
        if not queue:
            return None
        current = self._current_track
        if self._play_mode == "shuffle":
            if not self._shuffle_order:
                self._regenerate_shuffle_order()
            order = self._shuffle_order
            if not order:
                return None
            try:
                index = order.index(current.id) if current is not None else -1
            except ValueError:
                index = -1 if direction > 0 else 0
            target_index = index + direction
            if 0 <= target_index < len(order):
                return self._track_by_id(order[target_index])
            if wrap:
                return self._track_by_id(order[0 if direction > 0 else -1])
            return None
        try:
            index = queue.index(current)
        except ValueError:
            index = -1 if direction > 0 else len(queue)
        target_index = index + direction
        if 0 <= target_index < len(queue):
            return queue[target_index]
        if wrap:
            return queue[0 if direction > 0 else -1]
        return None

    def _previous_track(self) -> None:
        if not self._queue_ids or self._current_track is None:
            return
        wrap = self._play_mode != "sequential"
        target = self._queue_neighbor(-1, wrap=wrap)
        if target is not None and target.id != self._current_track.id:
            was_playing = self.player.playing
            self._load_track(target.id, autoplay=was_playing)

    def _next_track(self) -> None:
        if not self._queue_ids or self._current_track is None:
            return
        wrap = self._play_mode != "sequential"
        target = self._queue_neighbor(1, wrap=wrap)
        if target is not None and target.id != self._current_track.id:
            was_playing = self.player.playing
            self._load_track(target.id, autoplay=was_playing)

    def _handle_track_finished(self) -> None:
        if self._current_track is None:
            return
        if self._play_mode == "loop_one":
            self._load_track(self._current_track.id, autoplay=True)
            return
        wrap = self._play_mode in {"loop_list", "shuffle"}
        target = self._queue_neighbor(1, wrap=wrap)
        if target is None:
            self._update_play_button()
            self._set_status("播放结束")
            return
        self._load_track(target.id, autoplay=True)

    def _on_volume_changed(self, value: int) -> None:
        if self._muted:
            self._muted = False
            self.volume_label.setText("音量")
        self._volume = int(value)
        self.player.set_volume(self._volume / 100.0)
        self.settings.setValue("audio/volume", self._volume)

    def _on_tick(self) -> None:
        if self._render_pending and not self._render_keep_playing:
            return
        if self._current_result is None and not (
            self._render_pending and self._render_keep_playing and self.player.ready
        ):
            return
        if self.player.ready:
            position = self.player.position_ms
            if position != self._playhead_ms:
                self._playhead_ms = position
                self.timeline.set_playhead(position)
                self._update_time_ui()
            if self._lyrics_visible:
                self.lyrics_view.set_position(position)
            if (
                self.player.finished
                and not self._finished_handled
                and not self._render_pending
            ):
                self._finished_handled = True
                self._handle_track_finished()
            elif not self.player.playing and not self._finished_handled:
                # 暂停状态下播放按钮显示的文本只需要跟随状态变化。
                pass
        self._update_play_button()
        desired_target = self._stage_target_id()
        if desired_target != self._last_stage_target_id:
            self._update_target_tile()
            self._update_rig_warning()
            self._last_stage_target_id = desired_target
        self._update_stage_status()

    # 渲染

    def _request_render(
        self,
        *,
        resume: bool | None = None,
        position_ms: int | None = None,
        keep_playing: bool = False,
    ) -> None:
        if self._current_track is None or self._scene is None:
            return
        continue_old = bool(
            keep_playing
            and self._current_result is not None
            and self.player.ready
            and self.player.playing
        )
        if not self._render_pending:
            if self.player.ready:
                self._pending_position_ms = self.player.position_ms
                self._pending_resume = self.player.playing
            else:
                self._pending_resume = False
        if position_ms is not None:
            self._pending_position_ms = position_ms
        if resume is not None:
            self._pending_resume = resume
        # Audio-setting edits can keep the old, fully valid result audible
        # until the new one is complete.  Track changes and seeks still use
        # the original stop-and-replace path.
        self._render_keep_playing = continue_old
        if self.player.playing and not continue_old:
            self.player.pause()
        self.prefetch_controller.cancel()
        self._prefetch_tasks = []
        self._render_pending = True
        self._job_counter += 1
        self._latest_job_id = self._job_counter
        self._render_requested_at = time.perf_counter()
        self.player.set_original(False)
        self.ab_button.blockSignals(True)
        self.ab_button.setChecked(False)
        self.ab_button.blockSignals(False)
        self._finished_handled = False

        source_headphone = self._headphone_by_id(self._source_id)
        source_ref = (
            CurveRef(source_headphone.id, source_headphone.name, source_headphone.curve_path)
            if source_headphone is not None
            else None
        )
        used_target_ids = {
            segment.target_id for segment in self._segments if segment.target_id is not None
        }
        target_refs: dict[int, CurveRef] = {}
        for target_id in used_target_ids:
            headphone = self._headphone_by_id(target_id)
            if headphone is not None:
                target_refs[target_id] = CurveRef(
                    headphone.id, headphone.name, headphone.curve_path
                )

        job_id = self._latest_job_id
        request = RenderRequest(
            job_id=job_id,
            track_id=self._current_track.id,
            track_path=self._current_track.path,
            duration_ms=self._track_duration_ms(),
            sample_rate=self._render_sample_rate(),
            source=source_ref,
            targets=target_refs,
            segments=[segment.copy() for segment in self._segments],
            crossfade_ms=self._crossfade_ms,
            manual_eq=self._manual_eq,
            audio_fx=self._audio_fx,
            device_chain=self._device_chain_for_render(),
            should_cancel=lambda: self._latest_job_id != job_id,
        )
        if continue_old and self._track_duration_ms() >= 30000:
            preview_start = int(self.player.position_frames)
            frames = int(round(self._track_duration_ms() / 1000.0 * request.sample_rate))
            remaining = max(0, frames - preview_start)
            # Five percent of a track is plenty of audible headroom: on the
            # reference 4-minute track the full result arrives in roughly
            # 2.5...5.5s while this window covers 12s.  Keeping it short is
            # what makes the first new sample arrive around 0.2...0.35s.
            preview_frames = int(round(frames * 0.05))
            preview_frames = min(remaining, ((preview_frames + 2047) // 2048) * 2048)
            if preview_frames >= 8192:
                request.preview_start_frame = preview_start
                request.preview_frames = preview_frames
        elif (
            self._current_result is None
            and not self.player.ready
            and self._pending_resume
            and self._track_duration_ms() >= 30000
        ):
            # A next track can be cold when the user jumps faster than
            # prefetch.  Give the worker a start-of-track bridge too: it can
            # decode and process the first few percent without waiting for a
            # multi-minute FLAC to be fully decoded first.
            frames = int(round(self._track_duration_ms() / 1000.0 * request.sample_rate))
            request.preview_start_frame = 0
            request.preview_frames = int(round(frames * 0.06))
        key = render_request_key(request)
        self._latest_render_key = key
        cached = self._prefetch_cache.pop(key, None)
        if cached is not None:
            self._prefetch_cache[key] = cached
            self._prefetch_cache.move_to_end(key)
            QTimer.singleShot(
                0,
                lambda current_job=job_id, ready=cached: self._finish_cached_render(
                    current_job, ready
                ),
            )
            self._set_status("已使用预渲染音频")
            return
        self._set_status("正在准备音频")
        if hasattr(self, "loudness_label"):
            self.loudness_label.setText("等响度：正在匹配原声")
        self._update_enabled()
        self._update_play_button()
        self.render_controller.request_render(request)
        # Keep the immediate-next prefetch alive while the foreground result
        # renders.  If the user changes an effect shortly before the song
        # ends, waiting for the full foreground render before restarting
        # prefetch would guarantee a silent seam.  The prefetch worker has its
        # own RenderEngine and thread, so both requests can make progress.
        self._schedule_prefetch(during_render=True)

    def _on_render_preview(self, job_id: int, preview) -> None:
        """Swap in a short new-effect window while the full render continues."""

        if job_id != self._latest_job_id or not self._render_pending:
            return
        if self._current_track is None or preview.track_id != self._current_track.id:
            return
        cold_start = self._current_result is None
        if cold_start:
            if not self._pending_resume or preview.start_frame != 0:
                return
            device_index = self._device.index if self._device is not None else None
            self.player.set_buffers(
                preview.processed, preview.dry, preview.sample_rate, device_index
            )
            self.player.set_volume(self._volume / 100.0)
            self.player.set_original(False)
            self._playhead_ms = 0
            self._record_play_if_needed()
            try:
                self.player.play()
            except AudioDeviceError as exc:
                self._set_status(str(exc), warning=True)
                return
            # The short preview is now the live source.  The same-stream swap
            # path will replace it with the complete result at its position.
            self._render_keep_playing = True
            self._pending_resume = False
            self._update_time_ui()
            self._update_play_button()
            self._update_enabled()
            if self._render_requested_at is not None:
                logger.info(
                    "音效切换预览 job=%s preview_ms=%.1f",
                    job_id,
                    (time.perf_counter() - self._render_requested_at) * 1000.0,
                )
            self._set_status("已开始试听下一首，正在生成完整结果")
            return
        elif not self._render_keep_playing or not self.player.playing:
            return
        if self.player.set_preview(
            preview.start_frame,
            preview.sample_rate,
            preview.processed,
            preview.dry,
        ):
            if self._render_requested_at is not None:
                logger.info(
                    "音效切换预览 job=%s preview_ms=%.1f",
                    job_id,
                    (time.perf_counter() - self._render_requested_at) * 1000.0,
                )
            self._set_status("已试听新设置，正在生成完整结果")

    def _finish_cached_render(self, job_id: int, result: RenderResult) -> None:
        from dataclasses import replace

        self._on_render_finished(job_id, replace(result, job_id=job_id))

    def _prefetch_capacity(self) -> int:
        return max(1, int(self._prefetch_previous) + int(self._prefetch_next) + 1)

    def _remember_prefetch_result(self, key: tuple, result: RenderResult) -> None:
        self._prefetch_cache[key] = result
        self._prefetch_cache.move_to_end(key)
        while len(self._prefetch_cache) > self._prefetch_capacity():
            self._prefetch_cache.popitem(last=False)

    def _on_prefetched(self, key, result: RenderResult) -> None:
        self._remember_prefetch_result(key, result)

    def _build_prefetch_request(self, track: Track) -> RenderRequest | None:
        scene = self.repository.get_scene(track.id)
        if scene is None:
            return None
        segments = canonical_segments(scene.drafts(), track.duration_ms)
        if not segments:
            segments = [SegmentDraft(0, track.duration_ms, None)]
        source_id = scene.source_id
        if self._current_track is not None and self._segments:
            source_id = self._source_id
            segments[0].target_id = self._selected_target_id()
        source = self._headphone_by_id(source_id)
        source_ref = (
            CurveRef(source.id, source.name, source.curve_path)
            if source is not None
            else None
        )
        target_refs: dict[int, CurveRef] = {}
        for target_id in {seg.target_id for seg in segments if seg.target_id is not None}:
            headphone = self._headphone_by_id(target_id)
            if headphone is not None:
                target_refs[target_id] = CurveRef(
                    headphone.id, headphone.name, headphone.curve_path
                )
        return RenderRequest(
            job_id=-1,
            track_id=track.id,
            track_path=track.path,
            duration_ms=track.duration_ms,
            sample_rate=self._render_sample_rate(),
            source=source_ref,
            targets=target_refs,
            segments=segments,
            crossfade_ms=scene.crossfade_ms,
            manual_eq=self._manual_eq,
            audio_fx=self._audio_fx,
            device_chain=self._device_chain_for_render(),
        )

    def _prefetch_candidates(self) -> list[Track]:
        if self._current_track is None:
            return []
        if self._play_mode == "shuffle":
            if not self._shuffle_order:
                self._regenerate_shuffle_order()
            order = self._shuffle_order
        else:
            order = self._queue_ids
        if not order:
            return []
        try:
            index = order.index(self._current_track.id)
        except ValueError:
            return []
        result: list[Track] = []
        max_count = max(self._prefetch_previous, self._prefetch_next)
        for distance in range(1, max_count + 1):
            if distance <= self._prefetch_next:
                next_index = index + distance
                if next_index >= len(order):
                    if self._play_mode in {"list_loop", "shuffle"}:
                        next_index %= len(order)
                    else:
                        next_index = -1
                if 0 <= next_index < len(order):
                    track = self._track_by_id(order[next_index])
                    if track is not None:
                        result.append(track)
            if distance <= self._prefetch_previous:
                prev_index = index - distance
                if prev_index < 0:
                    if self._play_mode != "sequential":
                        prev_index %= len(order)
                    else:
                        prev_index = -1
                if 0 <= prev_index < len(order):
                    track = self._track_by_id(order[prev_index])
                    if track is not None:
                        result.append(track)
        return result

    def _schedule_prefetch(self, *, during_render: bool = False) -> None:
        if (
            self._render_pending
            and not during_render
        ) or self._current_track is None or (
            self._current_result is None and not during_render
        ):
            return
        if self._prefetch_previous <= 0 and self._prefetch_next <= 0:
            self.prefetch_controller.start_batch([])
            return
        tasks: list[tuple[object, RenderRequest]] = []
        seen: set[int] = set()
        for track in self._prefetch_candidates():
            if track.id == self._current_track.id or track.id in seen:
                continue
            request = self._build_prefetch_request(track)
            if request is None:
                continue
            key = render_request_key(request)
            if key == self._latest_render_key or key in self._prefetch_cache:
                seen.add(track.id)
                continue
            tasks.append((key, request))
            seen.add(track.id)
        task_keys = [key for key, _request in tasks]
        active_keys = {key for key, _request in self._prefetch_tasks}
        if set(task_keys).issubset(active_keys):
            # This batch is already queued/in progress.  Calling start_batch
            # again would cancel it from the beginning after every completed
            # stage of the foreground render.
            return
        self._prefetch_tasks = list(tasks)
        self.prefetch_controller.start_batch(tasks)

    def _on_render_progress(self, job_id: int, message: str) -> None:
        if job_id == self._latest_job_id and self._render_pending:
            self._set_status(message)

    def _on_render_finished(self, job_id: int, result: RenderResult) -> None:
        if job_id != self._latest_job_id:
            return
        if self._current_track is None or result.track_id != self._current_track.id:
            return
        logger.info(
            "音频准备完成 track=%s job=%s frames=%s rate=%s bypass=%s device=%s "
            "dry_lufs=%s eq_gain_db=%.2f matched=%s manual_interval=%s safety_db=%.2f",
            self._current_track.id,
            job_id,
            result.frames,
            result.sample_rate,
            result.bypass_all,
            result.device_applied,
            result.reference_lufs,
            result.loudness_gain_db,
            result.loudness_matched,
            result.manual_loudness_applied,
            result.safety_gain_db,
        )
        if self._render_requested_at is not None:
            logger.info(
                "音效切换等待 job=%s ready_ms=%.1f",
                job_id,
                (time.perf_counter() - self._render_requested_at) * 1000.0,
            )
        if hasattr(self, "loudness_label"):
            if result.loudness_matched:
                if result.manual_loudness_applied:
                    self.loudness_label.setText(
                        f"等响度：自动匹配已完成，含手动区间响度（匹配增益 {result.loudness_gain_db:+.1f} dB）"
                    )
                else:
                    self.loudness_label.setText(
                        f"等响度：已与原声匹配（匹配增益 {result.loudness_gain_db:+.1f} dB）"
                    )
            else:
                self.loudness_label.setText("等响度：原声太轻或静音，无法计算")
        keep_old = self._render_keep_playing
        had_complete_result = self._current_result is not None
        old_was_playing = self.player.playing
        old_finished = self.player.finished
        old_position_frames = self.player.position_frames
        self._render_keep_playing = False
        self._render_pending = False
        self._current_result = result
        if self._latest_render_key is not None:
            self._remember_prefetch_result(self._latest_render_key, result)
        device_index = self._device.index if self._device is not None else None
        self.player.set_volume(self._volume / 100.0)
        replaced_live = False
        if keep_old and (not old_finished or not had_complete_result):
            replaced_live = self.player.replace_buffers(
                result.processed,
                result.dry,
                result.sample_rate,
                device_index,
                max(0, min(int(old_position_frames), result.frames)),
            )
        if replaced_live:
            position = int(
                round(self.player.position_frames / result.sample_rate * 1000.0)
            )
            if keep_old and not had_complete_result and old_finished:
                # The start-of-track bridge ran out just before the complete
                # result arrived.  Resume the authoritative buffer at the
                # position the preview reached instead of skipping the track.
                try:
                    self.player.play()
                except AudioDeviceError as exc:
                    self._set_status(str(exc), warning=True)
        else:
            self.player.set_buffers(
                result.processed, result.dry, result.sample_rate, device_index
            )
            position = max(0, min(result.duration_ms, self._pending_position_ms))
            self.player.seek_ms(position)
            resume_after_swap = old_was_playing if keep_old else self._pending_resume
            if resume_after_swap:
                self._record_play_if_needed()
                try:
                    self.player.play()
                except AudioDeviceError as exc:
                    self._set_status(str(exc), warning=True)
        self._playhead_ms = position
        self.player.set_original(False)
        self.ab_button.blockSignals(True)
        self.ab_button.setChecked(False)
        self.ab_button.blockSignals(False)

        self.timeline.set_waveform(result.duration_ms, result.waveform)
        self.timeline.set_segments(self._segments, self._target_names())
        self.timeline.set_selected_index(self._selected_segment_index)
        self.timeline.set_playhead(position)
        self._pending_resume = False
        self._finished_handled = False
        self._update_time_ui()
        self._update_stage()
        self._update_play_button()
        self._update_enabled()
        self._last_stage_target_id = object()
        if result.warnings:
            self._set_status("；".join(result.warnings), warning=True)
        else:
            self._set_status("就绪")
        self._update_stage_status()
        self._schedule_prefetch()
        if keep_old and old_finished and had_complete_result:
            # The old buffer reached its natural end while the updated result
            # was still rendering.  Continue with the normal next-track path
            # instead of silently stopping at the old track's last frame.
            self._handle_track_finished()

    def _on_render_failed(self, job_id: int, message: str) -> None:
        if job_id != self._latest_job_id:
            return
        logger.error("音频准备失败 job=%s：%s", job_id, message)
        if hasattr(self, "loudness_label"):
            self.loudness_label.setText("等响度：准备失败")
        self._render_pending = False
        self._render_keep_playing = False
        self._current_result = None
        self.player.clear()
        self.player.set_original(False)
        self.ab_button.blockSignals(True)
        self.ab_button.setChecked(False)
        self.ab_button.blockSignals(False)
        if self._current_track is not None:
            self.timeline.set_waveform(self._current_track.duration_ms, None)
        self._set_status(f"处理失败：{message}", warning=True)
        self._update_play_button()
        self._update_enabled()
        self._update_stage_status()
        QMessageBox.warning(self, "音频处理失败", message)

    def _render_sample_rate(self) -> int:
        if self._device is not None:
            return int(self._device.sample_rate)
        return 48000

    # 页面状态

    def _refresh_transport_icons(self) -> None:
        mist = bool(COLORS.get("mist"))
        controls = self._footer_controls
        time_index = 0 if mist else 3
        if controls.indexOf(self.time_label) != time_index:
            controls.removeWidget(self.time_label)
            controls.insertWidget(time_index, self.time_label)
        controls.setStretchFactor(self.time_label, 1 if mist else 0)
        self.time_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.time_label.setMaximumWidth(180 if mist else 16777215)
        self.status_label.setAlignment((Qt.AlignCenter if mist else Qt.AlignRight) | Qt.AlignVCenter)
        self.timeline.setMinimumHeight(108 if mist else 122)
        self.timeline.update()
        self.prev_button.setIcon(
            make_transport_icon("prev", COLORS.get("transport", COLORS["light_accent"]))
        )
        self.next_button.setIcon(
            make_transport_icon("next", COLORS.get("transport", COLORS["light_accent"]))
        )
        self._update_play_button()

    def _update_play_button(self) -> None:
        self.play_button.setIcon(
            make_transport_icon(
                "pause" if self.player.playing else "play",
                COLORS["accent_text"],
            )
        )

    def _update_time_ui(self) -> None:
        duration = (
            self._current_result.duration_ms
            if self._current_result is not None
            else (self._current_track.duration_ms if self._current_track is not None else 0)
        )
        current = max(0, min(duration, self._playhead_ms))
        self.time_label.setText(
            f"{format_timecode(current, compact=True)} / {format_timecode(duration, compact=True)}"
        )

    def _set_status(self, message: str, *, warning: bool = False) -> None:
        self.status_label.setText(message)
        self.status_label.setStyleSheet(
            f"color: {COLORS['warning']};"
            if warning
            else f"color: {COLORS['text_muted']};"
        )

    def _update_enabled(self) -> None:
        has_track = self._current_track is not None
        live_old = self._render_keep_playing and self.player.ready
        ready = (
            self._current_result is not None and not self._render_pending
        ) or live_old
        has_device = self._device is not None
        self.play_button.setEnabled(ready and has_device)
        self.ab_button.setEnabled(
            ready
            and self._current_result is not None
            and bool(
                getattr(
                    self._current_result,
                    "processed_changed",
                    not self._current_result.bypass_all,
                )
            )
        )
        self.prev_button.setEnabled(bool(self._queue_ids) and has_track)
        self.next_button.setEnabled(bool(self._queue_ids) and has_track)
        self.remove_track_button.setEnabled(has_track)
        self.source_combo.setEnabled(has_track)
        self.target_combo.setEnabled(has_track and bool(self._segments))
        self.start_edit.setEnabled(has_track)
        self.end_edit.setEnabled(has_track)
        self.apply_range_button.setEnabled(has_track)
        self.interval_loudness_spin.setEnabled(has_track)
        self.apply_interval_loudness_button.setEnabled(has_track)
        self.split_button.setEnabled(has_track and bool(self._segments))
        self.delete_segment_button.setEnabled(has_track and bool(self._segments))
        self.whole_target_button.setEnabled(has_track)
        self.crossfade_spin.setEnabled(has_track)
        self.view_curves_button.setEnabled(has_track and self._source_id is not None)
        self.add_tracks_button.setEnabled(True)
        self.import_folder_button.setEnabled(True)
        self.top_add_button.setEnabled(True)
        self.output_combo.setEnabled(bool(self._devices))
        self.refresh_devices_button.setEnabled(True)
        self.top_library_button.setEnabled(True)

    def _update_stage(self) -> None:
        track = self._current_track
        source = self._headphone_by_id(self._source_id)

        if track is not None:
            self.album_tile.set_content(
                overline="正在播放",
                title=track.title,
                subtitle=track.artist or "",
                kind="cover",
                placeholder="",
                image_path=self._track_cover_path(track),
                link_text="选歌",
            )
            self.album_tile.card.setToolTip("点击封面查看歌词，点“选歌”更换当前歌曲")
        else:
            self.album_tile.set_content(
                overline="正在播放",
                title="尚未导入歌曲",
                subtitle="",
                kind="cover",
                placeholder="",
                image_path=None,
                link_text="选歌",
            )
            self.album_tile.card.setToolTip("点击封面查看歌词，点“选歌”选择歌曲")

        if source is not None:
            self.source_tile.set_content(
                overline="源耳机",
                title=source.name,
                subtitle="正在佩戴",
                kind="headphone",
                placeholder=source.name if source.photo is None else "",
                image_path=source.photo.path if source.photo else None,
                link_text="",
                curve=self._headphone_curve(source),
                curve_placeholder="暂无频响曲线",
                curve_color=COLORS["accent"],
            )
            self.source_tile.image_card.setToolTip("点击选择源耳机")
            self.source_tile.curve_card.setToolTip("源耳机频响曲线，点击选择源耳机")
        else:
            self.source_tile.set_content(
                overline="源耳机",
                title="尚未选择源耳机",
                subtitle="",
                kind="headphone",
                placeholder="尚未选择源耳机",
                image_path=None,
                link_text="",
                curve=None,
                curve_placeholder="选择源耳机后显示频响",
                curve_color=COLORS["accent"],
            )
            self.source_tile.image_card.setToolTip("点击选择源耳机")
            self.source_tile.curve_card.setToolTip("点击选择源耳机")
        self._update_target_tile()
        self._update_rig_warning()
        self._update_stage_status()
        self._reload_lyrics()

    def _stage_target_id(self) -> int | None:
        if self._current_track is None or not self._segments:
            return None
        if self.player.playing and self._current_result is not None:
            index = segment_index_at(self._segments, self.player.position_ms)
            if 0 <= index < len(self._segments):
                return self._segments[index].target_id
        segment = self._selected_segment()
        if segment is not None:
            return segment.target_id
        return self._segments[0].target_id

    def _update_target_tile(self) -> None:
        target_id = self._stage_target_id()
        target = self._headphone_by_id(target_id)
        original_mode = self.player.original_mode
        if target is None:
            self.target_tile.set_content(
                overline="目标耳机",
                title="原声",
                subtitle="此段不进行频响补偿",
                kind="original",
                placeholder="原声",
                image_path=None,
                badge="",
                link_text="",
                curve=None,
                flat_curve=True,
                curve_placeholder="原声",
                curve_color=COLORS["wave"],
            )
            self.target_tile.image_card.setToolTip("点击选择目标耳机")
            self.target_tile.curve_card.setToolTip("原声，目标曲线为平直")
        else:
            self.target_tile.set_content(
                overline="目标耳机",
                title=target.name,
                subtitle="模拟目标",
                kind="headphone",
                placeholder=target.name if target.photo is None else "",
                image_path=target.photo.path if target.photo else None,
                badge="A/B 原声" if original_mode else "",
                link_text="",
                curve=self._headphone_curve(target),
                curve_placeholder="暂无频响曲线",
                curve_color=COLORS["wave"],
            )
            self.target_tile.image_card.setToolTip("点击选择目标耳机")
            self.target_tile.curve_card.setToolTip("目标耳机频响曲线，点击选择目标耳机")
        self._last_stage_target_id = target_id

    @staticmethod
    def _headphone_curve(headphone: Headphone | None) -> CurveData | None:
        if headphone is None:
            return None
        try:
            return load_curve_file(headphone.curve_path)
        except Exception:
            return None

    def _update_rig_warning(self) -> None:
        source = self._headphone_by_id(self._source_id)
        target = self._headphone_by_id(self._stage_target_id())
        if (
            source is not None
            and target is not None
            and source.measurement_source
            and target.measurement_source
            and source.measurement_source != target.measurement_source
        ):
            self.rig_warning.setText("两只耳机的测量来源不同，补偿结果可能不可靠。")
            self.rig_warning.setVisible(True)
        else:
            self.rig_warning.setVisible(False)

    def _update_stage_status(self) -> None:
        if self._render_pending:
            self.stage_status.setText("")
            return
        if self._current_track is None:
            self.stage_status.setText("导入 FLAC 或 MP3 后开始试听")
            return
        if self.player.original_mode and self._current_result is not None:
            self.stage_status.setText("正在对比未补偿的原声")
            return
        if self._source_id is None:
            self.stage_status.setText("选择源耳机后开始频响补偿")
            return
        if self._current_result is not None and self._current_result.warnings:
            self.stage_status.setText("")
            return
        self.stage_status.setText("")

    def _on_album_clicked(self) -> None:
        self._all_tracks = self.repository.list_tracks()
        if self._current_track is not None:
            self._current_track = self._track_by_id(self._current_track.id)
        dialog = SongPickerDialog(
            self,
            self._all_tracks,
            self._current_track.id if self._current_track is not None else None,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        track_id = dialog.selected_track_id()
        if track_id is not None:
            self._play_track_from_library(track_id)

    def _toggle_lyrics_view(self, _checked: bool = False) -> None:
        if self._lyrics_visible:
            self._show_album_from_lyrics()
        else:
            self._lyrics_visible = True
            self._reload_lyrics()
            self.stage_stack.setCurrentWidget(self.lyrics_view)
            self.lyrics_view.setFocus(Qt.FocusReason.MouseFocusReason)

    def _show_album_from_lyrics(self) -> None:
        self._lyrics_visible = False
        if hasattr(self, "stage_stack"):
            self.stage_stack.setCurrentWidget(self._stage_tiles)
        if hasattr(self, "album_tile"):
            self.album_tile.card.setFocus(Qt.FocusReason.MouseFocusReason)

    def _reload_lyrics(self) -> None:
        if not hasattr(self, "lyrics_view"):
            return
        track = self._current_track
        resolved = self.lyrics_manager.resolve(track) if track is not None else None
        self._resolved_lyrics = resolved
        self.lyrics_view.set_content(
            resolved,
            track_id=track.id if track is not None else None,
            title=track.title if track is not None else "",
            artist=track.artist if track is not None else "",
            cover_path=self._track_cover_path(track) if track is not None else None,
            dwell_ms=self._lyrics_dwell_ms,
        )
        if track is not None:
            position = self.player.position_ms if self.player.ready else self._playhead_ms
            self.lyrics_view.set_position(position)

    def _on_lyrics_changed(self, track_id: int) -> None:
        if self._current_track is not None and self._current_track.id == int(track_id):
            self._reload_lyrics()

    def _play_track_from_library(self, track_id: int) -> None:
        if self._track_by_id(track_id) is None:
            return
        self._queue_ids = [track.id for track in self._tracks]
        if track_id not in self._queue_ids:
            self._queue_ids.insert(0, track_id)
        self._save_queue_state()
        self._regenerate_shuffle_order()
        self._play_now(track_id)

    def _open_source_picker(self) -> None:
        dialog = HeadphonePickerDialog(
            self,
            self._headphones,
            title="选择源耳机",
            current_id=self._source_id,
            allow_none=True,
            none_label="未选择",
        )
        if dialog.exec() != QDialog.Accepted:
            return
        headphone_id = dialog.selected_headphone_id()
        index = self.source_combo.findData(headphone_id)
        self.source_combo.setCurrentIndex(index if index >= 0 else 0)

    def _open_target_picker(self) -> None:
        dialog = HeadphonePickerDialog(
            self,
            self._headphones,
            title="选择目标耳机",
            current_id=self._selected_target_id(),
            allow_none=True,
            none_label="原声",
        )
        if dialog.exec() != QDialog.Accepted:
            return
        headphone_id = dialog.selected_headphone_id()
        index = self.target_combo.findData(headphone_id)
        self.target_combo.setCurrentIndex(index if index >= 0 else 0)

    def _on_source_tile_clicked(self) -> None:
        self._open_source_picker()

    def _on_target_tile_clicked(self) -> None:
        self._open_target_picker()

    # 设备

    def _refresh_devices(self, *, initial: bool = False) -> None:
        old_index = self._device.index if self._device is not None else None
        old_rate = self._device.sample_rate if self._device is not None else None
        devices = list_output_devices()
        self._devices = devices
        preferred = old_index if old_index is not None else self._setting_int("audio/device_index", None)
        chosen: OutputDevice | None = None
        if preferred is not None:
            for device in devices:
                if device.index == preferred:
                    chosen = device
                    break
        if chosen is None:
            chosen = next((device for device in devices if device.is_default), None)
        if chosen is None and devices:
            chosen = devices[0]
        self._apply_device_choice(chosen, update_combo=True)
        if not initial and self._current_track is not None:
            new_index = self._device.index if self._device else None
            new_rate = self._device.sample_rate if self._device else 48000
            if new_index != old_index or new_rate != old_rate:
                self._request_render()
        self._update_enabled()

    def _apply_device_choice(
        self, device: OutputDevice | None, *, update_combo: bool
    ) -> None:
        self._device = device
        self.player.set_device(device.index if device is not None else None)
        if update_combo:
            self._updating_ui = True
            self.output_combo.blockSignals(True)
            self.output_combo.clear()
            for item in self._devices:
                self.output_combo.addItem(item.label, item.index)
            if device is not None:
                index = self.output_combo.findData(device.index)
                if index >= 0:
                    self.output_combo.setCurrentIndex(index)
            else:
                self.output_combo.addItem("未检测到输出设备", None)
            self.output_combo.blockSignals(False)
            style_combo_popup(self.output_combo)
            self._updating_ui = False
        if device is not None:
            self.settings.setValue("audio/device_index", device.index)
        self._update_rate_label()

    def _update_rate_label(self) -> None:
        if self._device is None:
            self.rate_label.setText("没有可用的输出设备")
            return
        rate = self._device.sample_rate
        self.rate_label.setText(f"输出采样率 {rate / 1000:g} kHz")

    def _on_device_changed(self, _index: int) -> None:
        if self._updating_ui:
            return
        device_index = self.output_combo.currentData()
        if device_index is None:
            return
        device = next((item for item in self._devices if item.index == device_index), None)
        if device is None or (self._device is not None and device.index == self._device.index):
            return
        self._device = device
        self.player.set_device(device.index)
        self.settings.setValue("audio/device_index", device.index)
        self._update_rate_label()
        if self._current_track is not None:
            self._request_render()
        self._update_enabled()

    # 素材与曲目管理

    def _open_library(self, tab_index: int) -> None:
        dialog = LibraryDialog(
            self.repository,
            self.library,
            self._current_track.id if self._current_track else None,
            self,
            tab_index=tab_index,
        )
        dialog.library_changed.connect(self._on_library_changed)
        dialog.rejected.connect(lambda dialog=dialog: self._close_embedded_page("library", dialog))
        self._install_embedded_page("library", dialog)
        self._show_page("library")

    def _on_library_changed(self) -> None:
        current_id = self._current_track.id if self._current_track else None
        old_source = self._source_id
        old_segments = [segment.copy() for segment in self._segments]
        old_selected_segment = self._selected_segment()
        old_selected_start = old_selected_segment.start_ms if old_selected_segment else 0
        self._headphones = self.repository.list_headphones()
        fresh_track = (
            self.repository.get_track(current_id) if current_id is not None else None
        )
        self._current_track = fresh_track
        if fresh_track is not None:
            self._all_tracks = [
                fresh_track if track.id == fresh_track.id else track
                for track in self._all_tracks
            ]
        if self._current_track is None:
            self._clear_current_track_ui()
            self._rebuild_track_list()
            return
        scene = self.repository.get_scene(self._current_track.id)
        audio_changed = False
        if scene is None:
            current_target = (
                self._segments[0].target_id if self._segments else None
            )
            scene = self.repository.ensure_scene(
                self._current_track.id,
                self._current_track.duration_ms,
                source_id=self._source_id,
                target_id=current_target,
            )
            self._scene = scene
            self._source_id = scene.source_id if self._headphone_by_id(scene.source_id) else None
            self._segments = canonical_segments(
                scene.drafts(), self._current_track.duration_ms
            )
        else:
            clean_source = scene.source_id if self._headphone_by_id(scene.source_id) else None
            clean_segments = canonical_segments(scene.drafts(), self._current_track.duration_ms)
            for segment in clean_segments:
                if segment.target_id is not None and self._headphone_by_id(segment.target_id) is None:
                    segment.target_id = None
            clean_segments = canonical_segments(clean_segments, self._current_track.duration_ms)
            audio_changed = clean_source != old_source or clean_segments != old_segments
            self._scene = scene
            self._source_id = clean_source
            self._segments = clean_segments
            if audio_changed:
                self._scene = self.repository.save_scene(
                    scene.id,
                    self._current_track.id,
                    self._source_id,
                    scene.crossfade_ms,
                    self._segments,
                    self._current_track.duration_ms,
                )
        if self._segments:
            self._selected_segment_index = segment_index_at(self._segments, old_selected_start)
        else:
            self._selected_segment_index = -1
        self._clear_timeline_history()
        self._rebuild_headphone_combos()
        self._refresh_timeline()
        self._select_segment(self._selected_segment_index, update_stage=False)
        self._update_stage()
        self._update_rig_warning()
        self._update_enabled()
        if audio_changed:
            self._request_render()
        self._update_stage_status()

    def _import_curves_quick(self) -> None:
        files = choose_open_files(
            self,
            "导入频响曲线",
            "频响曲线 (*.csv *.txt);;所有文件 (*)",
            "curves",
            settings=self.settings,
        )
        if not files:
            return
        errors: list[str] = []
        imported = 0
        for file in files:
            try:
                self.library.import_curve(file)
                imported += 1
            except Exception as exc:
                errors.append(f"{Path(file).name}：{exc}")
        if imported:
            self._on_library_changed()
        if errors:
            QMessageBox.warning(
                self,
                "部分曲线导入失败",
                f"成功导入 {imported} 个，失败 {len(errors)} 个。\n\n" + "\n".join(errors[:8]),
            )

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._update_window_buttons()

    def _update_window_buttons(self) -> None:
        if not hasattr(self, "window_max_button"):
            return
        if self.isMaximized():
            self.window_max_button.setText("❐")
            self.window_max_button.setToolTip("还原")
        else:
            self.window_max_button.setText("□")
            self.window_max_button.setToolTip("最大化")

    def _update_window_mask(self) -> None:
        if self.isMaximized() or self.isFullScreen():
            self.clearMask()
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), self._corner_radius, self._corner_radius)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_window_mask()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._update_window_mask()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.WindowStateChange:
            self._update_window_buttons()
            self._update_window_mask()
        super().changeEvent(event)

    def nativeEvent(self, eventType, message):
        if sys.platform == "win32":
            try:
                msg = wintypes.MSG.from_address(int(message))
            except Exception:
                return super().nativeEvent(eventType, message)
            if msg.message == 0x0084:  # WM_NCHITTEST
                return True, self._window_hit_test()
        return super().nativeEvent(eventType, message)

    def _window_hit_test(self) -> int:
        if not hasattr(self, "topbar"):
            return 1
        global_pos = QCursor.pos()
        local = self.mapFromGlobal(global_pos)
        if not self.isMaximized():
            margin = 6
            left = local.x() < margin
            right = local.x() >= self.width() - margin
            top = local.y() < margin
            bottom = local.y() >= self.height() - margin
            if left or right or top or bottom:
                if left and top:
                    return 13
                if right and top:
                    return 14
                if left and bottom:
                    return 16
                if right and bottom:
                    return 17
                if left:
                    return 10
                if right:
                    return 11
                if top:
                    return 12
                return 15
        widget = QApplication.widgetAt(global_pos)
        if widget is not None and (widget is self.topbar or self.topbar.isAncestorOf(widget)):
            if isinstance(widget, QPushButton):
                return 1
            return 2
        return 1

    def _open_settings(self) -> None:
        self._hide_track_preview()
        family, size = load_ui_font(self.paths.settings_path)
        theme = load_ui_theme(self.paths.settings_path)
        shortcuts = load_shortcut_bindings(self.paths.settings_path)
        dialog = SettingsDialog(
            self.paths,
            family,
            size,
            wheel_changes_enabled(),
            theme,
            shortcuts,
            self._close_action,
            balance=self._audio_fx.balance,
            left_trim_db=self._audio_fx.left_trim_db,
            right_trim_db=self._audio_fx.right_trim_db,
            default_cover_path=str(self._default_cover_path) if self._default_cover_path else None,
            prefetch_previous=self._prefetch_previous,
            prefetch_next=self._prefetch_next,
            kaomoji_dwell_ms=self._lyrics_dwell_ms,
            lyrics_manager=self.lyrics_manager,
            tracks=self._all_tracks,
            current_track_id=self._current_track.id if self._current_track is not None else None,
            parent=self,
        )
        dialog.accepted.connect(lambda dialog=dialog: self._apply_settings_dialog(dialog))
        dialog.rejected.connect(lambda dialog=dialog: self._close_embedded_page("settings", dialog))
        self._install_embedded_page("settings", dialog)
        self._show_page("settings")

    def _close_embedded_page(self, page: str, dialog: QDialog) -> None:
        if self._embedded_pages.get(page) is dialog and self._current_page == page:
            self._show_page("player")

    def _apply_settings_dialog(self, dialog: SettingsDialog) -> None:
        family, size, wheel_enabled, theme, shortcuts, close_action = dialog.values()
        style = dialog.style_combo.currentData()
        self.settings.setValue("ui/style", style)
        self.settings.setValue("ui/font_family", family)
        self.settings.setValue("ui/font_size", int(size))
        self.settings.setValue(WHEEL_SETTING_KEY, bool(wheel_enabled))
        self.settings.setValue("ui/theme", theme)
        self.settings.setValue(
            "ui/close_action", close_action if close_action in {"exit", "tray"} else "exit"
        )
        self._close_action = (
            close_action if close_action in {"exit", "tray"} else "exit"
        )
        self.settings.sync()
        self._apply_close_action()
        save_shortcut_bindings(self.paths.settings_path, shortcuts)
        self._shortcut_bindings = shortcuts
        self._shortcut_manager.set_bindings(shortcuts)
        self._refresh_shortcut_tooltips()
        app = QApplication.instance()
        if app is not None:
            apply_ui_theme(app, family, size, theme, style)
        self._ui_font_size = size
        self.topbar.setFixedHeight(self._topbar_height())
        self._sync_interface_style()
        self._refresh_transport_icons()
        self._update_stage()
        self._rebuild_track_list()
        set_wheel_changes_enabled(wheel_enabled)
        balance, left_trim, right_trim = dialog.channel_values()
        self._apply_channel_settings(balance, left_trim, right_trim)
        cover_source = dialog.cover_source()
        if cover_source:
            try:
                self._default_cover_path = set_default_cover(self.paths, cover_source)
                self._rebuild_track_list()
                self._update_stage()
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(self, "默认封面", f"无法使用这张图片：{exc}")
        prefetch_previous, prefetch_next = dialog.prefetch_values()
        self._prefetch_previous = max(0, min(3, prefetch_previous))
        self._prefetch_next = max(0, min(3, prefetch_next))
        self.settings.setValue("audio/prefetch_previous", self._prefetch_previous)
        self.settings.setValue("audio/prefetch_next", self._prefetch_next)
        self.settings.sync()
        while len(self._prefetch_cache) > self._prefetch_capacity():
            self._prefetch_cache.popitem(last=False)
        self._schedule_prefetch()
        dwell_ms = dialog.lyrics_values()
        self._lyrics_dwell_ms = max(
            KAOMOJI_DWELL_MIN_MS, min(KAOMOJI_DWELL_MAX_MS, int(dwell_ms))
        )
        self.settings.setValue("lyrics/kaomoji_dwell_ms", self._lyrics_dwell_ms)
        self.settings.sync()
        self.lyrics_view.set_kaomoji_dwell(self._lyrics_dwell_ms)
        self._reload_lyrics()
        self.update()
        self._set_status("设置已应用")
        self._show_page("player")

    def _topbar_height(self) -> int:
        return max(68, round(68 * self._ui_font_size / 13.0))

    def _track_row_height(self) -> int:
        return max(54, round(54 * self._ui_font_size / 13.0))

    def _open_photo_library(self) -> None:
        if not self._headphones:
            self._open_library(0)
        else:
            self._open_library(1)

    def _choose_cover(self) -> None:
        if self._current_track is None:
            return
        start = str(self.settings.value("paths/covers", str(Path.cwd())))
        file, _ = QFileDialog.getOpenFileName(
            self,
            "选择专辑封面",
            start,
            "图片 (*.png *.webp *.jpg *.jpeg);;所有文件 (*)",
        )
        if not file:
            return
        self.settings.setValue("paths/covers", str(Path(file).parent))
        try:
            self.library.set_track_cover_from_file(self._current_track.id, file)
        except Exception as exc:
            QMessageBox.warning(self, "更换封面失败", str(exc))
            return
        self._on_library_changed()

    def _browser_playback(self, action: str, track_ids: list[int]) -> None:
        if action not in ("play", "append"):
            return
        valid = {track.id for track in self._all_tracks}
        ids = [tid for tid in track_ids if tid in valid]
        if not ids:
            return
        if action == "play":
            self._queue_ids = ids
        else:
            self._queue_ids.extend(ids)
        self._save_queue_state()
        self._regenerate_shuffle_order()
        if self._left_mode == "queue":
            self._rebuild_track_list()
        if action == "play":
            self._play_now(ids[0])
        else:
            self._set_status(f"已追加 {len(ids)} 首到播放队列")
        self._schedule_prefetch()

    def _browse_playlists(self) -> None:
        self._hide_track_preview()
        dialog = PlaylistBrowser(self)
        dialog.accepted.connect(lambda dialog=dialog: self._finish_playlist_page(dialog))
        dialog.rejected.connect(lambda dialog=dialog: self._close_embedded_page("playlists", dialog))
        self._install_embedded_page("playlists", dialog)
        self._show_page("playlists")

    def _finish_playlist_page(self, dialog: PlaylistBrowser) -> None:
        action = dialog.action
        playlist_id = dialog.playlist_id
        track_ids = list(dialog.track_ids)
        if action == "browse":
            self._select_folder()
            self._favorites_only = playlist_id == -1
            self._playlist_id = None if self._favorites_only else playlist_id
            self.search_edit.clear()
            self._search_timer.stop()
        if dialog.changed or action == "browse":
            self._load_playlists(initial=False)
            self.settings.setValue("ui/playlist_id", self._playlist_id or "")
            self.settings.setValue("ui/favorites_only", self._favorites_only)
            self._rebuild_track_list()
        self._browser_playback(action, track_ids)
        self._show_page("player")

    def _browse_folders(self) -> None:
        self._hide_track_preview()
        if self._folders.load_error:
            QMessageBox.warning(self, "无法读取文件夹", self._folders.load_error)
            return
        self._open_folder_page(self._folder_root, self._folder_subdir)

    def _open_folder_page(self, root: str = "", subdir: str = "") -> None:
        dialog = FolderBrowser(self, self._folders, self._all_tracks)
        if root:
            dialog.select_folder(root, subdir)
        dialog.accepted.connect(lambda dialog=dialog: self._finish_folder_page(dialog))
        dialog.rejected.connect(lambda dialog=dialog: self._close_embedded_page("folders", dialog))
        self._install_embedded_page("folders", dialog)
        self._show_page("folders")

    def _finish_folder_page(self, dialog: FolderBrowser) -> None:
        action = dialog.action
        root, subdir = dialog.root, dialog.subdir
        track_ids = list(dialog.track_ids)
        files = list(dialog.files) if action == "import" else None
        if action not in ("scan", "import"):
            if action == "browse" and root:
                self.search_edit.clear()
                self._search_timer.stop()
                self._select_folder(root, subdir)
            self._load_playlists(initial=False)
            self._rebuild_track_list()
            self._browser_playback(action, track_ids)
            self._show_page("player")
            return
        if self._folder_root and self._folder_root not in self._folders.roots():
            self._select_folder()
        self._show_page("player")
        job = FolderSync(self.paths, self._folders, root, files)
        SyncDialog(self, job).run()
        if self._resources_closed:
            return
        self._all_tracks = self.repository.list_tracks()
        self._set_status(job.summary())
        if job.errors or job.failure:
            QMessageBox.warning(self, "文件夹更新", "\n".join([job.summary(), *job.errors]))
        # Scanning/importing returns to the refreshed folder browser instead
        # of dropping the user back to the player like a modal popup did.
        self._open_folder_page(root, subdir)

    def _add_tracks(self) -> None:
        files = choose_open_files(
            self,
            "添加歌曲",
            "音频文件 (*.flac *.mp3);;所有文件 (*)",
            "tracks",
            settings=self.settings,
        )
        if not files:
            return
        errors: list[str] = []
        imported_ids: list[int] = []
        imported_paths: list[str] = []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for file in files:
                try:
                    track = self.library.import_track(file)
                    imported_ids.append(track.id)
                    imported_paths.append(track.path)
                except Exception as exc:
                    errors.append(f"{Path(file).name}：{exc}")
        finally:
            QApplication.restoreOverrideCursor()
        if imported_paths:
            try:
                self._folders.record_added(imported_paths)
                if self._folder_root:
                    self._folders.include(self._folder_root, imported_paths)
            except OSError as exc:
                errors.append(f"保存文件夹列表失败：{exc}")
        if self._playlist_id is not None and imported_ids:
            self.repository.add_tracks_to_playlist(self._playlist_id, imported_ids)
        if self._favorites_only:
            self._favorites_only = False
            self.settings.setValue("ui/favorites_only", False)
        self._load_tracks_and_headphones()
        if not self._current_track and self._tracks:
            target = self._track_by_id(imported_ids[0]) if imported_ids else self._tracks[0]
            if target is not None:
                self._load_track(target.id, autoplay=False)
        if errors:
            QMessageBox.warning(
                self,
                "部分歌曲导入失败",
                "\n".join(errors[:8]),
            )

    def _import_folder(self) -> None:
        start = str(self.settings.value("paths/tracks", str(Path.home())))
        folder = QFileDialog.getExistingDirectory(
            self,
            "导入歌曲文件夹",
            start,
            QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks,
        )
        if not folder:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            playlist, tracks, errors = self.library.import_folder(folder)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导入文件夹失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.settings.setValue("paths/tracks", folder)
        try:
            root = self._folders.add(folder)
            self._folders.record_scan(root, [track.path for track in tracks])
        except OSError as exc:
            errors.append(f"保存文件夹列表失败：{exc}")
        self._select_folder()
        self._playlist_id = playlist.id
        self._favorites_only = False
        self.settings.setValue("ui/playlist_id", playlist.id)
        self.settings.setValue("ui/favorites_only", False)
        self._load_tracks_and_headphones()
        if not self._current_track and self._tracks:
            self._load_track(self._tracks[0].id, autoplay=False)
        self._set_status(f"已导入文件夹：{Path(folder).name}")
        if errors:
            QMessageBox.warning(
                self,
                "部分歌曲导入失败",
                "\n".join(errors[:8]),
            )

    def _load_tracks_and_headphones(self) -> None:
        self._headphones = self.repository.list_headphones()
        self._all_tracks = self.repository.list_tracks()
        self._load_playlists(initial=False)
        if self._current_track is not None:
            self._current_track = self._track_by_id(self._current_track.id)
        self._rebuild_track_list()
        self._rebuild_headphone_combos()
        self._update_stage()
        self._update_enabled()
        self._update_favorite_button()

    def _remove_current_track(self) -> None:
        if self._current_track is None:
            return
        track = self._current_track
        if self._folder_root:
            if not any(t.id == track.id for t in self._tracks):
                self._set_status("当前歌曲不在浏览的文件夹中")
                return
            try:
                self._folders.exclude(self._folder_root, [track.path])
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "无法隐藏歌曲", str(exc))
                return
            self._refresh_queue_tracks()
            self._rebuild_track_list()
            self._set_status("已从此文件夹隐藏，可在文件夹浏览器中恢复")
            return
        if self._favorites_only:
            answer = QMessageBox.question(
                self,
                "取消喜欢",
                f"从喜欢的歌里移除“{track.title}”吗？\n不会删除曲库里的歌曲。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            self._set_track_favorite(track.id, False)
            return
        if self._playlist_id is not None:
            answer = QMessageBox.question(
                self,
                "从歌单移除",
                f"从当前歌单移除“{track.title}”吗？\n不会删除曲库和磁盘上的音频文件。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            self.repository.remove_track_from_playlist(self._playlist_id, track.id)
            self._refresh_queue_tracks()
            self._rebuild_track_list()
            self._update_queue_actions()
            self._set_status("已从歌单移除")
            return
        answer = QMessageBox.question(
            self,
            "移除歌曲",
            f"从曲库中移除“{track.title}”吗？\n不会删除磁盘上的音频文件。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        was_playing = self.player.playing
        try:
            index = self._tracks.index(track)
        except ValueError:
            index = 0
        self.library.delete_track(track.id)
        self._current_track = None
        self._scene = None
        self._segments = []
        self._source_id = None
        self._current_result = None
        self.player.clear()
        self._rebuild_track_list_from_repository()
        if not self._tracks:
            self._rebuild_track_list()
            self._clear_current_track_ui()
            return
        next_index = min(index, len(self._tracks) - 1)
        self._load_track(self._tracks[next_index].id, autoplay=was_playing)

    def _rebuild_track_list_from_repository(self) -> None:
        self._headphones = self.repository.list_headphones()
        self._all_tracks = self.repository.list_tracks()
        valid = {track.id for track in self._all_tracks}
        self._queue_ids = [track_id for track_id in self._queue_ids if track_id in valid]
        self._save_queue_state()
        self._load_playlists(initial=False)
        self._rebuild_track_list()
        self._rebuild_headphone_combos()
        self._update_stage()
        self._update_enabled()
        self._update_favorite_button()

    def _create_playlist(self) -> None:
        name, accepted = ask_text(self, "新建歌单", "歌单名称：")
        if not accepted:
            return
        name = name.strip()
        if not name:
            return
        existing = self.repository.find_playlist_by_name(name)
        if existing is not None:
            self._select_folder()
            self._playlist_id = existing.id
            self._favorites_only = False
            self.settings.setValue("ui/playlist_id", existing.id)
            self.settings.setValue("ui/favorites_only", False)
            self._load_playlists(initial=False)
            self._rebuild_track_list()
            self._set_status("歌单已存在，已选中")
            return
        try:
            playlist = self.repository.create_playlist(name)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "无法新建歌单", str(exc))
            return
        self._select_folder()
        self._playlist_id = playlist.id
        self._favorites_only = False
        self.settings.setValue("ui/playlist_id", playlist.id)
        self.settings.setValue("ui/favorites_only", False)
        self._load_playlists(initial=False)
        self._rebuild_track_list()
        self._set_status(f"已新建歌单：{playlist.name}")

    def _manage_playlist(self) -> None:
        if self._playlist_id is None:
            return
        playlist = self.repository.get_playlist(self._playlist_id)
        if playlist is None:
            return
        menu = QMenu(self)
        add_current_action = menu.addAction("将当前歌曲加入歌单")
        add_current_action.setEnabled(self._current_track is not None)
        menu.addSeparator()
        rename_action = menu.addAction("重命名歌单")
        delete_action = menu.addAction("删除歌单")
        chosen = menu.exec(
            self.manage_playlist_button.mapToGlobal(
                self.manage_playlist_button.rect().bottomLeft()
            )
        )
        if chosen == add_current_action and self._current_track is not None:
            self._add_track_to_playlist(self._current_track.id, playlist.id)
            return
        if chosen == rename_action:
            name, accepted = ask_text(
                self, "重命名歌单", "歌单名称：", playlist.name
            )
            if not accepted or not name.strip():
                return
            if not self.repository.rename_playlist(playlist.id, name):
                QMessageBox.information(self, "无法重命名", "已经有同名歌单。")
                return
            self._load_playlists(initial=False)
            self._rebuild_track_list()
            return
        if chosen == delete_action:
            answer = QMessageBox.question(
                self,
                "删除歌单",
                f"删除歌单“{playlist.name}”吗？\n歌单里的歌曲仍保留在曲库中。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            self.repository.delete_playlist(playlist.id)
            self._playlist_id = None
            self.settings.setValue("ui/playlist_id", "")
            self._load_playlists(initial=False)
            self._rebuild_track_list()
            self._set_status("歌单已删除")

    def _show_track_context_menu(self, pos) -> None:
        item = self.track_list.itemAt(pos)
        if item is None:
            return
        track_id = int(item.data(TRACK_ID_ROLE))
        track = self._track_by_id(track_id)
        menu = QMenu(self)
        play_now_action = menu.addAction("立即播放")
        play_now_action.triggered.connect(
            lambda _checked=False, tid=track_id: self._queue_play_now(tid)
        )
        play_next_action = menu.addAction("下一首播放（插队）")
        play_next_action.triggered.connect(
            lambda _checked=False, tid=track_id: self._queue_add_next(tid)
        )
        queue_end_action = menu.addAction("添加到队列末尾")
        queue_end_action.triggered.connect(
            lambda _checked=False, tid=track_id: self._queue_append(tid)
        )
        menu.addSeparator()
        favorite_action = menu.addAction(
            "取消喜欢" if track is not None and track.favorite else "喜欢"
        )
        menu.addSeparator()
        add_menu = menu.addMenu("添加到歌单")
        if not self._playlists:
            empty_action = add_menu.addAction("还没有歌单")
            empty_action.setEnabled(False)
        else:
            for playlist in self._playlists:
                action = add_menu.addAction(playlist.name)
                action.triggered.connect(
                    lambda _checked=False, pid=playlist.id: self._add_track_to_playlist(
                        track_id, pid
                    )
                )
        if self._playlist_id is not None:
            remove_action = menu.addAction("从当前歌单移除")
            remove_action.triggered.connect(
                lambda _checked=False: self._remove_track_from_current_playlist(track_id)
            )
        chosen = menu.exec(self.track_list.viewport().mapToGlobal(pos))
        if chosen == favorite_action:
            self._set_track_favorite(
                track_id, not (track is not None and track.favorite)
            )

    def _add_track_to_playlist(self, track_id: int, playlist_id: int) -> None:
        self.repository.add_tracks_to_playlist(playlist_id, [track_id])
        if playlist_id == self._playlist_id:
            self._refresh_queue_tracks()
            self._rebuild_track_list()
            self._update_queue_actions()
        self._set_status("已添加到歌单")

    def _remove_track_from_current_playlist(self, track_id: int) -> None:
        if self._playlist_id is None:
            return
        self.repository.remove_track_from_playlist(self._playlist_id, track_id)
        self._refresh_queue_tracks()
        self._rebuild_track_list()
        self._update_queue_actions()
        self._set_status("已从歌单移除")

    # 曲线视图

    def _view_curves(self) -> None:
        source = self._headphone_by_id(self._source_id)
        if source is None:
            return
        target_id = self._stage_target_id()
        target = self._headphone_by_id(target_id)
        dialog = CurveCompareDialog(source, target, self)
        dialog.exec()

    # 侧边栏

    def _toggle_sidebar(self) -> None:
        self._set_sidebar_visible(not self._sidebar_expanded, animate=True, persist=True)

    def _set_sidebar_visible(self, visible: bool, *, animate: bool, persist: bool) -> None:
        self._sidebar_expanded = visible
        self.sidebar_toggle_button.setText("收起右栏" if visible else "展开右栏")
        if persist:
            self.settings.setValue("ui/sidebar_visible", visible)
        if self._sidebar_animation is not None:
            self._sidebar_animation.stop()
            self._sidebar_animation = None
        holder = self.sidebar_holder
        if not animate:
            holder.setMaximumWidth(SIDEBAR_WIDTH if visible else 0)
            holder.setVisible(visible)
            return
        if visible:
            holder.setVisible(True)
            holder.setMaximumWidth(0)
            start, end = 0, SIDEBAR_WIDTH
        else:
            start, end = holder.maximumWidth(), 0
        animation = QPropertyAnimation(holder, b"maximumWidth", self)
        animation.setDuration(180)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setEasingCurve(QEasingCurve.InOutCubic)
        if not visible:
            animation.finished.connect(lambda: holder.setVisible(False))
        animation.start()
        self._sidebar_animation = animation

    # 托盘与关闭

    def _setup_tray(self) -> None:
        self._apply_close_action()

    def _apply_close_action(self) -> bool:
        # Recheck on every close: the Windows shell may have restarted since startup.
        app = QApplication.instance()
        use_tray = (
            self._close_action == "tray"
            and not self._quitting
            and not self._resources_closed
            and not app.isSavingSession()
            and QSystemTrayIcon.isSystemTrayAvailable()
        )
        if use_tray:
            self._ensure_tray_icon()
            use_tray = self._tray_icon is not None and not self._tray_icon.icon().isNull()
        if self._tray_icon is not None:
            self._tray_icon.setVisible(use_tray)
            use_tray = use_tray and self._tray_icon.isVisible()
        app.setQuitOnLastWindowClosed(not use_tray)
        return use_tray

    def _ensure_tray_icon(self) -> None:
        if self._tray_icon is not None:
            return
        icon = self.windowIcon()
        if icon.isNull():
            app = QApplication.instance()
            if app is not None:
                icon = app.windowIcon()
        self._tray_icon = QSystemTrayIcon(icon, self)
        self._tray_icon.setToolTip(APP_NAME)
        menu = QMenu(self)
        show_action = menu.addAction("显示主界面")
        show_action.triggered.connect(self._restore_from_tray)
        menu.addSeparator()
        self._tray_play_action = menu.addAction("播放/暂停")
        self._tray_play_action.triggered.connect(self._toggle_play)
        previous_action = menu.addAction("上一首")
        previous_action.triggered.connect(self._previous_track)
        next_action = menu.addAction("下一首")
        next_action.triggered.connect(self._next_track)
        menu.addSeparator()
        quit_action = menu.addAction("退出 Merodita")
        quit_action.triggered.connect(self._quit_from_tray)
        menu.aboutToShow.connect(self._update_tray_menu)
        self._tray_menu = menu
        self._tray_icon.setContextMenu(menu)
        self._tray_icon.activated.connect(self._on_tray_activated)

    def _update_tray_menu(self) -> None:
        if self._tray_play_action is not None:
            self._tray_play_action.setText("暂停" if self.player.playing else "播放")
        if self._tray_icon is not None:
            track = self._current_track
            if track is not None and self.player.playing:
                self._tray_icon.setToolTip(f"{APP_NAME} - {track.title[:42]}")
            else:
                self._tray_icon.setToolTip(APP_NAME)

    def _on_tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        if self._quitting or self._resources_closed:
            return
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        target = QApplication.activeModalWidget() or self
        target.raise_()
        target.activateWindow()

    def _quit_from_tray(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _shutdown_resources(self) -> None:
        if self._resources_closed:
            return
        self._resources_closed = True
        self._hide_track_preview()
        self.settings.setValue("ui/sidebar_visible", self._sidebar_expanded)
        self.settings.sync()
        self._timer.stop()
        if hasattr(self, "lyrics_view"):
            self.lyrics_view.stop_animation()
        self._latest_job_id += 1
        self.prefetch_controller.cancel()
        try:
            self.player.close()
        except Exception:
            pass
        try:
            self.render_controller.shutdown()
        except Exception:
            pass
        try:
            self.prefetch_controller.shutdown()
        except Exception:
            pass
        if self._tray_icon is not None:
            self._tray_icon.hide()

    def closeEvent(self, event) -> None:
        if self._apply_close_action():
            event.ignore()
            self._hide_track_preview()
            self.settings.setValue("ui/sidebar_visible", self._sidebar_expanded)
            self.settings.sync()
            self.hide()
            if not self._tray_notice_shown and self._tray_icon is not None:
                self._tray_notice_shown = True
                self._tray_icon.showMessage(
                    APP_NAME,
                    "已隐藏到托盘，音乐继续播放。双击托盘图标可以重新打开。",
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )
            return
        self._shutdown_resources()
        super().closeEvent(event)
