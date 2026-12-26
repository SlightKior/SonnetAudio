"""音乐文件夹浏览器：只编辑目录视图，不删除文件或音乐库记录。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QFileDialog, QHeaderView, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSplitter, QTableView, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ..folders import FolderStore, is_audio_path, path_key
from ..models import Track
from ..timeline import format_timecode
from .app_dialogs import AppMessageBox, FramelessDialog, WindowBar
from .theme import COLORS


class _Songs(QAbstractTableModel):
    headers = ("歌曲", "歌手", "文件路径", "时长")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows: list[Track] = []

    def replace(self, rows: list[Track]) -> None:
        self.beginResetModel()
        self.rows = rows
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
        if not index.isValid():
            return None
        track = self.rows[index.row()]
        if role == Qt.ToolTipRole:
            return track.path
        if role == Qt.DisplayRole:
            column = index.column()
            if column == 3:
                return format_timecode(track.duration_ms, compact=True) if track.duration_ms else "—"
            return (track.title, track.artist or "未知歌手", track.path)[column]
        return None


class FolderBrowser(FramelessDialog):
    """Expose a single action for the caller; scans and imports belong to the main window."""

    def __init__(self, parent: QWidget | None, store: FolderStore, tracks: list[Track]):
        super().__init__(parent)
        self.store = store
        self._tracks = list(tracks)
        self._by_path = {path_key(t.path): t for t in self._tracks if t.path}
        self._songs: list[Track] = []
        self._nodes: dict[tuple[str, str], QTreeWidgetItem] = {}
        self.action = self.root = self.subdir = ""
        self.track_ids: list[int] = []
        self.files: list[str] = []
        self.setWindowTitle("文件夹")
        self.resize(1080, 680)
        self.setMinimumSize(880, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 18)
        layout.setSpacing(14)
        bar = WindowBar(self, "文件夹", "按目录浏览音乐库，包含所选目录下的所有子目录。")
        self.window_bar = bar
        self.attach_window_bar(bar)
        layout.addWidget(bar)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(12)
        layout.addWidget(split, 1)
        left, right = QWidget(), QWidget()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([280, 750])
        side, body = QVBoxLayout(left), QVBoxLayout(right)
        for panel in (side, body):
            panel.setContentsMargins(0, 0, 0, 0)
            panel.setSpacing(10)

        tools = QHBoxLayout()
        side.addLayout(tools)
        self._button(tools, "＋ 添加文件夹", self._add, "AccentButton")
        self.remove_button = self._button(tools, "移除", self._remove)
        self.remove_button.setToolTip("选中根目录后从文件夹列表移除，不影响歌曲库及原文件")
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(18)
        self.tree.currentItemChanged.connect(self._select)
        side.addWidget(self.tree)
        scan_hint = QLabel("更新将隐藏磁盘上已不存在的歌曲，不会删除音乐库记录。")
        scan_hint.setObjectName("DialogMuted")
        scan_hint.setWordWrap(True)
        side.addWidget(scan_hint)
        self.scan_button = self._button(side, "更新整个文件夹", self._scan)

        row = QHBoxLayout()
        body.addLayout(row)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索歌曲、歌手或路径")
        self.search.setClearButtonEnabled(True)
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.timeout.connect(self._filter)
        self.search.textChanged.connect(lambda: self._delay.start(130))
        self.search.returnPressed.connect(self._filter)
        row.addWidget(self.search, 1)
        self.hidden_mode = QCheckBox("仅看已隐藏")
        self.hidden_mode.toggled.connect(self._reload)
        row.addWidget(self.hidden_mode)
        self.import_button = self._button(row, "添加歌曲", self._import)
        self.table = QTableView()
        self.model = _Songs(self)
        self.table.setModel(self.model)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.resizeSection(0, 180)
        header.resizeSection(1, 114)
        header.resizeSection(3, 72)
        self.table.selectionModel().selectionChanged.connect(self._update_actions)
        self.table.doubleClicked.connect(self._double_click)
        body.addWidget(self.table, 1)
        actions = QHBoxLayout()
        body.addLayout(actions)
        self.visibility_button = self._button(actions, "隐藏所选", self._visibility)
        self.visibility_button.setToolTip("仅改变当前根目录的显示范围，不会删除原文件或音乐库记录")
        actions.addStretch(1)
        self.browse_button = self._button(actions, "浏览此目录", lambda: self._finish("browse"))
        self.append_button = self._button(actions, "追加到队列", lambda: self._finish("append"))
        self.play_button = self._button(actions, "播放全部", lambda: self._finish("play"), "AccentButton")
        self.status = QLabel()
        self.status.setObjectName("DialogMuted")
        layout.addWidget(self.status)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        c = COLORS
        self.setStyleSheet(f"""
            QTreeWidget, QTableView {{ background: {c['panel']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 12px; padding: 6px;
                selection-background-color: {c['sidebar_alt']}; selection-color: {c['text']}; }}
            QTreeWidget::item {{ height: 36px; border-radius: 7px; }}
            QHeaderView::section {{ color: {c['text_muted']}; background: {c['topbar']};
                padding: 9px 5px; border: none; }}
            QSplitter::handle {{ background: transparent; }}
        """)
        self._build_tree()

    @staticmethod
    def _button(layout, text, callback, style="GhostButton"):
        button = QPushButton(text)
        button.setObjectName(style)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def _build_tree(self):
        # Build from library paths, never walk a disk or a network share on the UI thread.
        self.tree.blockSignals(True)
        self.tree.clear()
        self._nodes.clear()
        for root in self.store.roots():
            base = Path(root)
            node = QTreeWidgetItem(self.tree, [root])
            node.setData(0, Qt.UserRole, (root, ""))
            node.setToolTip(0, root)
            self._nodes[path_key(root), ""] = node
            parents = {Path(t.path).parent for t in self.store.tracks(root, self._tracks)}
            parents.update(Path(p).parent for p in self.store.excluded(root))
            for folder in sorted(parents, key=lambda p: p.parts):
                if not folder.is_relative_to(base):
                    continue
                current, item = base, node
                for part in folder.relative_to(base).parts:
                    current /= part
                    key = path_key(root), path_key(str(current))
                    if key not in self._nodes:
                        child = QTreeWidgetItem(item, [part])
                        child.setToolTip(0, str(current))
                        child.setData(0, Qt.UserRole, (root, str(current)))
                        self._nodes[key] = child
                    item = self._nodes[key]
            node.setExpanded(True)
        self.tree.blockSignals(False)
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        if self.tree.currentItem() is None:
            self._select(None)

    def select_folder(self, root: str, subdir: str = "") -> bool:
        key = path_key(root)
        item = self._nodes.get((key, path_key(subdir) if subdir else ""))
        if item is None:
            item = self._nodes.get((key, ""))
        if item is None:
            return False
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        return True

    def _select(self, item):
        self.root, self.subdir = item.data(0, Qt.UserRole) if item is not None else ("", "")
        self._reload()

    def _reload(self):
        if not self.root:
            self._songs = []
        elif self.hidden_mode.isChecked():
            self._songs = []
            for path in self.store.excluded(self.root):
                if self.subdir and not Path(path).is_relative_to(self.subdir):
                    continue
                song = self._by_path.get(path_key(path))
                self._songs.append(song or Track(0, path, Path(path).stem))
        else:
            self._songs = self.store.tracks(self.root, self._tracks, self.subdir or None)
        self._filter()

    def _filter(self):
        self._delay.stop()
        needle = self.search.text().strip().casefold()
        rows = self._songs if not needle else [t for t in self._songs if needle in
                f"{t.title} {t.artist} {t.path}".casefold()]
        self.model.replace(rows)
        self._update_actions()

    def _selected(self) -> list[Track]:
        return [self.model.rows[i] for i in sorted(idx.row() for idx in self.table.selectionModel().selectedRows())]

    def _update_actions(self):
        hidden = self.hidden_mode.isChecked()
        count = len(self.model.rows)
        n = len(self.table.selectionModel().selectedRows())
        self.remove_button.setEnabled(bool(self.root and not self.subdir))
        self.scan_button.setEnabled(bool(self.root))
        self.import_button.setEnabled(bool(self.root))
        self.hidden_mode.setEnabled(bool(self.root))
        self.visibility_button.setText("恢复所选" if hidden else "隐藏所选")
        self.visibility_button.setEnabled(n > 0)
        self.browse_button.setEnabled(bool(self.root and not hidden))
        self.play_button.setEnabled(bool(count and not hidden))
        self.append_button.setEnabled(bool(count and not hidden))
        self.play_button.setText("播放所选" if n else "播放全部")
        self.append_button.setToolTip("追加所选歌曲；未选择时追加全部搜索结果")
        if not self.root:
            hint = "请先添加音乐文件夹。"
        elif not count:
            hint = "没有匹配的歌曲。" if self.search.text() else ("此目录没有隐藏歌曲。" if hidden else "此目录暂无歌曲，可更新文件夹或添加歌曲。")
        else:
            hint = f"共 {count} 首，已选 {n} 首。Ctrl 或 Shift 可多选。隐藏与移除均不会删除文件或音乐库记录。"
        self.status.setText(hint)

    def _finish(self, action, tracks=None):
        if self._delay.isActive():
            self._filter()
        if self.hidden_mode.isChecked() or not self.root:
            return
        if tracks is None:
            tracks = self._songs if action == "browse" else (self._selected() or self.model.rows)
        if not tracks and action != "browse":
            return
        self.track_ids = [t.id for t in tracks]
        self.action = action
        self.accept()

    def _double_click(self, index):
        if not self._delay.isActive() and index.isValid():
            self._finish("play", [self.model.rows[index.row()]])

    def _add(self):
        path = QFileDialog.getExistingDirectory(self, "添加音乐文件夹")
        if not path:
            return
        try:
            self.root = self.store.add(path)
        except (OSError, ValueError) as exc:
            AppMessageBox.warning(self, "无法添加文件夹", str(exc))
            return
        self.subdir = ""
        self._scan()

    def _scan(self):
        if self.root:
            self.action = "scan"
            self.accept()

    def _remove(self):
        if not self.root or self.subdir:
            return
        if AppMessageBox.question(self, "移除文件夹", f"从列表移除以下文件夹？\n{self.root}\n\n原文件和音乐库中的歌曲会保留。") != AppMessageBox.Yes:
            return
        try:
            self.store.remove(self.root)
        except (OSError, ValueError) as exc:
            AppMessageBox.warning(self, "无法移除文件夹", str(exc))
            return
        self._build_tree()

    def _import(self):
        if not self.root:
            return
        names, _ = QFileDialog.getOpenFileNames(self, "从此文件夹添加歌曲", self.subdir or self.root,
                                                "音频文件 (*.flac *.mp3)")
        if not names:
            return
        try:
            base = Path(self.root).resolve(strict=True)
            files = [Path(n).resolve(strict=True) for n in names]
            if not all(p.is_file() and p.is_relative_to(base) and is_audio_path(str(p)) for p in files):
                raise ValueError("请选择当前根目录内的 MP3 或 FLAC 文件。")
            self.files = list(dict.fromkeys(map(str, files)))
            self.store.include(self.root, self.files)
        except (OSError, ValueError, RuntimeError) as exc:
            self.files = []
            AppMessageBox.warning(self, "无法添加歌曲", str(exc))
            return
        self.action = "import"
        self.accept()

    def _visibility(self):
        if self._delay.isActive():
            self._filter()
            return
        selected = self._selected()
        if not selected:
            return
        update = self.store.include if self.hidden_mode.isChecked() else self.store.exclude
        try:
            update(self.root, [t.path for t in selected])
        except (OSError, ValueError) as exc:
            AppMessageBox.warning(self, "无法保存显示设置", str(exc))
            return
        self._reload()
