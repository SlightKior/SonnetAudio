"""歌单浏览与编辑。只修改歌单关系，播放动作由主窗口执行。"""
from __future__ import annotations

import sqlite3

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSizePolicy,
    QTableView, QVBoxLayout, QWidget,
)

from ..models import Track
from .app_dialogs import AppMessageBox, FramelessDialog, WindowBar, ask_text
from .theme import COLORS


def _duration(ms: int) -> str:
    minutes, seconds = divmod(max(0, ms) // 1000, 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}:" if hours else "") + f"{minutes:02}:{seconds:02}"


def _button(text, slot, style="GhostButton"):
    button = QPushButton(text)
    button.setObjectName(style)
    button.setAutoDefault(False)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(slot)
    return button


def _label(text, style="SideMuted"):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(style)
    return label


def _layout(dialog, title):
    dialog.setWindowTitle(title)
    root = QVBoxLayout(dialog)
    root.setContentsMargins(20, 16, 20, 18)
    root.setSpacing(14)
    bar = WindowBar(dialog, title)
    dialog.window_bar = bar
    dialog.attach_window_bar(bar)
    for button in bar.findChildren(QPushButton):
        button.setAutoDefault(False)
    root.addWidget(bar)
    return root


class _Rows(QAbstractTableModel):
    """Keep the repository's order without creating widgets for every song."""
    headers = ("歌曲", "歌手", "专辑", "时长")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows: list[Track] = []
        self.source: list[Track] = []

    def filter(self, query):
        words = query.casefold().split()
        self.beginResetModel()
        if words:
            self.rows = []
            for song in self.source:
                text = f"{song.title} {song.artist} {song.album}".casefold()
                if all(word in text for word in words):
                    self.rows.append(song)
        else:
            self.rows = self.source
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role not in (Qt.DisplayRole, Qt.ToolTipRole):
            return None
        song = self.rows[index.row()]
        if index.column() == 3:
            return _duration(song.duration_ms)
        return (song.title, song.artist, song.album)[index.column()] or "—"


class _Songs(QWidget):
    selection_changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索歌曲、歌手或专辑")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.model = _Rows(self)
        self.table = QTableView()
        self.table.setAccessibleName("曲目列表")
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setFrameShape(QFrame.NoFrame)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(42)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.setColumnWidth(3, 100)
        self.table.setStyleSheet(f"""
            QTableView {{ background: transparent; color: {COLORS['text']}; outline: none;
                selection-background-color: {COLORS['sidebar_alt']}; selection-color: {COLORS['text']}; }}
            QTableView::item {{ padding-left: 8px; border: none; }}
            QHeaderView {{ background: transparent; }}
            QHeaderView::section {{ background: {COLORS['topbar']}; color: {COLORS['text_muted']};
                border: none; padding: 8px; }}
        """)
        layout.addWidget(self.table, 1)
        self.empty = _label("")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        self.summary = _label("")
        layout.addWidget(self.summary)
        self.search.textChanged.connect(self._filter)
        self.table.selectionModel().selectionChanged.connect(self._selection)

    def set_songs(self, songs, hint, *, reset=True):
        self.model.source = songs
        self.hint = hint
        if reset and self.search.text():
            self.search.clear()
        else:
            self._filter(self.search.text())

    def _filter(self, query):
        self.model.filter(query)
        rows = self.model.rows
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.empty.setText("没有匹配的曲目" if self.model.source else self.hint)
        self.total = f"{len(rows)} 首，{_duration(sum(t.duration_ms for t in rows))}"
        self._selection()

    def selected_ids(self):
        indices = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        return [self.model.rows[i].id for i in indices]

    def _selection(self):
        count = len(self.table.selectionModel().selectedRows())
        self.summary.setText(self.total + (f"    已选 {count} 首" if count else ""))
        self.selection_changed.emit()


class _Picker(FramelessDialog):
    def __init__(self, parent, choices):
        super().__init__(parent)
        self.resize(740, 530)
        root = _layout(self, "从歌曲库添加")
        self.songs = _Songs(self)
        root.addWidget(self.songs, 1)
        actions = QHBoxLayout()
        actions.addWidget(_button("全选结果", self.songs.table.selectAll))
        actions.addStretch()
        actions.addWidget(_button("取消", self.reject))
        self.add = _button("添加所选", self.accept, "AccentButton")
        actions.addWidget(self.add)
        root.addLayout(actions)
        self.songs.selection_changed.connect(self._sync)
        self.songs.set_songs(choices, "没有可添加的歌曲")

    def _sync(self):
        self.add.setEnabled(self.songs.table.selectionModel().hasSelection())


class PlaylistBrowser(FramelessDialog):
    """Edits persist immediately. Inspect changed even if the dialog was closed."""

    def __init__(self, parent):
        super().__init__(parent)
        self.repository = parent.repository
        self.action = ""
        self.playlist_id = None
        self.track_ids: list[int] = []
        self.changed = False
        self.resize(1050, 680)
        root = _layout(self, "歌单浏览器")
        body = QHBoxLayout()
        body.setSpacing(16)
        root.addLayout(body, 1)
        panel = QFrame()
        panel.setObjectName("Panel")
        panel.setFixedWidth(228)
        body.addWidget(panel)
        side = QVBoxLayout(panel)
        side.setContentsMargins(12, 14, 12, 14)
        side.setSpacing(10)
        side.addWidget(_label("我的歌单", "SideTitle"))
        self.lists = QListWidget()
        self.lists.setObjectName("LibraryList")
        self.lists.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lists.setTextElideMode(Qt.ElideRight)
        side.addWidget(self.lists, 1)
        side.addWidget(_button("＋ 新建歌单", self._create))
        edit = QHBoxLayout()
        self.rename = _button("改名", self._rename)
        self.delete = _button("删除", self._delete, "DangerButton")
        edit.addWidget(self.rename)
        edit.addWidget(self.delete)
        side.addLayout(edit)
        content = QVBoxLayout()
        content.setSpacing(12)
        body.addLayout(content, 1)
        heading = QHBoxLayout()
        self.title = _label("", "SideTitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        heading.addWidget(self.title, 1)
        self.add = _button("从歌曲库添加", self._add)
        self.remove = _button("移出歌单", self._remove)
        heading.addWidget(self.add)
        heading.addWidget(self.remove)
        content.addLayout(heading)
        self.songs = _Songs(self)
        content.addWidget(self.songs, 1)
        actions = QHBoxLayout()
        self.play = _button("播放全部", lambda: self._finish("play", self._ids()), "AccentButton")
        self.play_selected = _button("播放选中", lambda: self._finish("play", self.songs.selected_ids()))
        self.append = _button("加入队列", lambda: self._finish("append", self.songs.selected_ids() or self._ids()))
        for button in (self.play, self.play_selected, self.append):
            actions.addWidget(button)
        actions.addStretch()
        actions.addWidget(_button("打开并返回", lambda: self._finish("browse", [])))
        content.addLayout(actions)
        self.lists.currentItemChanged.connect(self._open)
        self.songs.table.doubleClicked.connect(self._play_one)
        self.songs.selection_changed.connect(self._sync)
        self._reload(-1 if getattr(parent, "_favorites_only", False) else getattr(parent, "_playlist_id", None))

    def _reload(self, target):
        self.lists.blockSignals(True)
        self.lists.clear()
        entries = [(None, "全部歌曲"), (-1, "我喜欢的")]
        entries.extend((p.id, p.name) for p in self.repository.list_playlists())
        current = 0
        for row, (key, title) in enumerate(entries):
            item = QListWidgetItem(title)
            item.setData(Qt.UserRole, key)
            item.setToolTip(title)
            self.lists.addItem(item)
            if key == target:
                current = row
        self.lists.blockSignals(False)
        self.lists.setCurrentRow(current)

    def _open(self, item):
        if item is None:
            return
        self.playlist_id = item.data(Qt.UserRole)
        self.title.setText(item.text())
        self.title.setToolTip(item.text())
        self._refresh(reset=True)

    def _refresh(self, *, reset=False):
        if self.playlist_id is None:
            songs = self.repository.list_tracks()
            hint = "歌曲库为空，请先在主界面添加歌曲"
        elif self.playlist_id == -1:
            songs = [t for t in self.repository.list_tracks() if t.favorite]
            hint = "还没有喜欢的歌曲"
        else:
            songs = self.repository.list_playlist_tracks(self.playlist_id)
            hint = "歌单为空，点击「从歌曲库添加」开始选歌"
        self.songs.set_songs(songs, hint, reset=reset)

    def _sync(self):
        editable = self.playlist_id not in (None, -1)
        selected = self.songs.table.selectionModel().hasSelection()
        for button in (self.add, self.remove, self.rename, self.delete):
            button.setEnabled(editable)
        self.remove.setEnabled(editable and selected)
        self.play.setEnabled(bool(self.songs.model.rows))
        self.play.setText("播放搜索结果" if self.songs.search.text().strip() else "播放全部")
        self.play_selected.setEnabled(selected)
        self.append.setEnabled(bool(self.songs.model.rows))
        self.append.setText("选中加入队列" if selected else "全部加入队列")

    def _ids(self):
        return [song.id for song in self.songs.model.rows]

    def _finish(self, action, ids):
        if action != "browse" and not ids:
            return
        self.action = action
        self.track_ids = ids
        self.accept()

    def _play_one(self, index):
        if index.isValid():
            self._finish("play", [self.songs.model.rows[index.row()].id])

    def _name(self, initial=""):
        text, ok = ask_text(self, "修改歌单名称" if initial else "新建歌单", "歌单名称", initial)
        if not ok or text == initial:
            return None
        if not text:
            AppMessageBox.warning(self, "歌单名称", "请输入歌单名称。")
            return None
        existing = self.repository.find_playlist_by_name(text)
        if existing and (not initial or existing.id != self.playlist_id):
            AppMessageBox.warning(self, "歌单名称", "已有同名歌单，请换一个名称。")
            return None
        return text

    def _write(self, operation):
        try:
            result = operation()
        except sqlite3.Error as exc:
            self.repository.connection.rollback()
            AppMessageBox.warning(self, "歌单更新失败", str(exc))
            return False
        if result is False:
            AppMessageBox.warning(self, "歌单更新失败", "请检查歌单名称是否重复。")
            return False
        self.changed = True
        return True

    def _create(self):
        name = self._name()
        if name and self._write(lambda: self.repository.create_playlist(name)):
            self._reload(self.repository.find_playlist_by_name(name).id)

    def _rename(self):
        if self.playlist_id in (None, -1):
            return
        name = self._name(self.title.text())
        if name and self._write(lambda: self.repository.rename_playlist(self.playlist_id, name)):
            self._reload(self.playlist_id)

    def _delete(self):
        if self.playlist_id in (None, -1):
            return
        prompt = f"确定删除歌单「{self.title.text()}」？歌曲库和音乐文件不会被删除。"
        if AppMessageBox.question(self, "删除歌单", prompt) == AppMessageBox.Yes:
            if self._write(lambda: self.repository.delete_playlist(self.playlist_id)):
                self._reload(None)

    def _add(self):
        if self.playlist_id in (None, -1):
            return
        present = set(self.repository.playlist_track_ids(self.playlist_id))
        choices = [t for t in self.repository.list_tracks() if t.id not in present]
        if not choices:
            AppMessageBox.information(self, "添加歌曲", "歌曲库中没有可添加的新曲目。")
            return
        picker = _Picker(self, choices)
        if picker.exec() == QDialog.Accepted:
            ids = picker.songs.selected_ids()
            if ids and self._write(lambda: self.repository.add_tracks_to_playlist(self.playlist_id, ids)):
                self._refresh(reset=True)
        picker.deleteLater()

    def _remove(self):
        ids = self.songs.selected_ids()
        if self.playlist_id in (None, -1) or not ids:
            return
        prompt = f"从当前歌单移出所选的 {len(ids)} 首歌曲？歌曲库和音乐文件不受影响。"
        if AppMessageBox.question(self, "移出歌单", prompt) != AppMessageBox.Yes:
            return

        def remove():
            # Repository's single-song helper commits each call; keep a multi-selection atomic.
            with self.repository.connection as connection:
                connection.executemany(
                    "DELETE FROM playlist_tracks WHERE playlist_id = ? AND track_id = ?",
                    [(self.playlist_id, track_id) for track_id in ids],
                )

        if self._write(remove):
            self._refresh()
