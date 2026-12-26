"""SQLite 数据库。"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .models import (
    Cover,
    Headphone,
    Photo,
    Playlist,
    Scene,
    Segment,
    SegmentDraft,
    Track,
)
from .lyrics import TrackLyricsRecord
from .timeline import canonical_segments


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _path_key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


class Repository:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.db_path))
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA synchronous = NORMAL")
        self._initialize()

    def close(self) -> None:
        self.connection.close()

    def _initialize(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS photos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sha256 TEXT NOT NULL UNIQUE,
                path TEXT NOT NULL,
                name TEXT NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                has_alpha INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS covers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sha256 TEXT NOT NULL UNIQUE,
                path TEXT NOT NULL,
                name TEXT NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS headphones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                curve_path TEXT NOT NULL,
                point_count INTEGER NOT NULL,
                f_min REAL NOT NULL,
                f_max REAL NOT NULL,
                measurement_source TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                photo_id INTEGER REFERENCES photos(id) ON DELETE SET NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT NOT NULL,
                path_key TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                artist TEXT NOT NULL DEFAULT '',
                album TEXT NOT NULL DEFAULT '',
                duration_ms INTEGER NOT NULL,
                sample_rate INTEGER NOT NULL,
                channels INTEGER NOT NULL,
                codec TEXT NOT NULL DEFAULT '',
                cover_id INTEGER REFERENCES covers(id) ON DELETE SET NULL,
                added_at TEXT NOT NULL,
                favorite INTEGER NOT NULL DEFAULT 0,
                play_count INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS scenes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track_id INTEGER NOT NULL UNIQUE REFERENCES tracks(id) ON DELETE CASCADE,
                source_id INTEGER REFERENCES headphones(id) ON DELETE SET NULL,
                crossfade_ms INTEGER NOT NULL DEFAULT 30,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS segments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scene_id INTEGER NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                target_id INTEGER REFERENCES headphones(id) ON DELETE SET NULL,
                manual_gain_db REAL NOT NULL DEFAULT 0.0,
                position INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS playlist_tracks (
                playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
                track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
                position INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (playlist_id, track_id)
            );

            CREATE TABLE IF NOT EXISTS track_lyrics (
                track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
                content TEXT,
                origin TEXT NOT NULL DEFAULT '',
                origin_name TEXT NOT NULL DEFAULT '',
                offset_ms INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_segments_scene ON segments(scene_id, position);
            CREATE INDEX IF NOT EXISTS idx_headphones_name ON headphones(name);
            CREATE INDEX IF NOT EXISTS idx_tracks_added ON tracks(id);
            CREATE INDEX IF NOT EXISTS idx_playlist_tracks ON playlist_tracks(playlist_id, position);
            """
        )
        self._ensure_column("tracks", "favorite", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column("tracks", "play_count", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column("segments", "manual_gain_db", "REAL NOT NULL DEFAULT 0.0")
        self.connection.commit()

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        columns = {
            str(row["name"])
            for row in self.connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in columns:
            self.connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    # 图片库

    def _photo_from_row(self, row: sqlite3.Row) -> Photo:
        return Photo(
            id=int(row["id"]),
            path=row["path"],
            name=row["name"],
            width=int(row["width"]),
            height=int(row["height"]),
            has_alpha=bool(row["has_alpha"]),
            sha256=row["sha256"],
        )

    def list_photos(self) -> list[Photo]:
        rows = self.connection.execute("SELECT * FROM photos ORDER BY id DESC").fetchall()
        return [self._photo_from_row(row) for row in rows]

    def get_photo(self, photo_id: int | None) -> Photo | None:
        if photo_id is None:
            return None
        row = self.connection.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        return self._photo_from_row(row) if row else None

    def get_photo_by_sha(self, sha256: str) -> Photo | None:
        row = self.connection.execute("SELECT * FROM photos WHERE sha256 = ?", (sha256,)).fetchone()
        return self._photo_from_row(row) if row else None

    def add_photo(
        self,
        path: Path | str,
        name: str,
        width: int,
        height: int,
        has_alpha: bool,
        sha256: str,
    ) -> Photo:
        existing = self.get_photo_by_sha(sha256)
        if existing is not None:
            return existing
        cursor = self.connection.execute(
            """
            INSERT INTO photos(path, name, width, height, has_alpha, sha256, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (str(path), name, int(width), int(height), int(has_alpha), sha256, _now()),
        )
        self.connection.commit()
        photo = self.get_photo(int(cursor.lastrowid))
        assert photo is not None
        return photo

    def delete_photo(self, photo_id: int) -> Path | None:
        photo = self.get_photo(photo_id)
        if photo is None:
            return None
        self.connection.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
        self.connection.commit()
        return Path(photo.path)

    # 封面库

    def _cover_from_row(self, row: sqlite3.Row) -> Cover:
        return Cover(
            id=int(row["id"]),
            path=row["path"],
            name=row["name"],
            width=int(row["width"]),
            height=int(row["height"]),
            sha256=row["sha256"],
        )

    def list_covers(self) -> list[Cover]:
        rows = self.connection.execute("SELECT * FROM covers ORDER BY id DESC").fetchall()
        return [self._cover_from_row(row) for row in rows]

    def get_cover(self, cover_id: int | None) -> Cover | None:
        if cover_id is None:
            return None
        row = self.connection.execute("SELECT * FROM covers WHERE id = ?", (cover_id,)).fetchone()
        return self._cover_from_row(row) if row else None

    def get_cover_by_sha(self, sha256: str) -> Cover | None:
        row = self.connection.execute("SELECT * FROM covers WHERE sha256 = ?", (sha256,)).fetchone()
        return self._cover_from_row(row) if row else None

    def add_cover(
        self,
        path: Path | str,
        name: str,
        width: int,
        height: int,
        sha256: str,
    ) -> Cover:
        existing = self.get_cover_by_sha(sha256)
        if existing is not None:
            return existing
        cursor = self.connection.execute(
            """
            INSERT INTO covers(path, name, width, height, sha256, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (str(path), name, int(width), int(height), sha256, _now()),
        )
        self.connection.commit()
        cover = self.get_cover(int(cursor.lastrowid))
        assert cover is not None
        return cover

    def delete_cover(self, cover_id: int) -> Path | None:
        cover = self.get_cover(cover_id)
        if cover is None:
            return None
        self.connection.execute("DELETE FROM covers WHERE id = ?", (cover_id,))
        self.connection.commit()
        return Path(cover.path)

    # 耳机曲线库

    def _headphone_from_row(self, row: sqlite3.Row) -> Headphone:
        photo = None
        if row["photo_id"] is not None:
            photo = Photo(
                id=int(row["photo_id"]),
                path=row["photo_path"],
                name=row["photo_name"],
                width=int(row["photo_width"]),
                height=int(row["photo_height"]),
                has_alpha=bool(row["photo_has_alpha"]),
                sha256=row["photo_sha256"],
            )
        return Headphone(
            id=int(row["id"]),
            name=row["name"],
            curve_path=row["curve_path"],
            point_count=int(row["point_count"]),
            f_min=float(row["f_min"]),
            f_max=float(row["f_max"]),
            measurement_source=row["measurement_source"],
            notes=row["notes"],
            photo=photo,
        )

    _HEADPHONE_SELECT = """
        SELECT h.*,
               p.id AS photo_id, p.path AS photo_path, p.name AS photo_name,
               p.width AS photo_width, p.height AS photo_height,
               p.has_alpha AS photo_has_alpha, p.sha256 AS photo_sha256
        FROM headphones h
        LEFT JOIN photos p ON p.id = h.photo_id
    """

    def list_headphones(self) -> list[Headphone]:
        rows = self.connection.execute(
            self._HEADPHONE_SELECT + " ORDER BY h.name COLLATE NOCASE, h.id"
        ).fetchall()
        return [self._headphone_from_row(row) for row in rows]

    def get_headphone(self, headphone_id: int | None) -> Headphone | None:
        if headphone_id is None:
            return None
        row = self.connection.execute(
            self._HEADPHONE_SELECT + " WHERE h.id = ?", (headphone_id,)
        ).fetchone()
        return self._headphone_from_row(row) if row else None

    def add_headphone(
        self,
        name: str,
        curve_path: Path | str,
        point_count: int,
        f_min: float,
        f_max: float,
        measurement_source: str = "",
        notes: str = "",
    ) -> Headphone:
        cursor = self.connection.execute(
            """
            INSERT INTO headphones(
                name, curve_path, point_count, f_min, f_max,
                measurement_source, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                str(curve_path),
                int(point_count),
                float(f_min),
                float(f_max),
                measurement_source,
                notes,
                _now(),
            ),
        )
        self.connection.commit()
        headphone = self.get_headphone(int(cursor.lastrowid))
        assert headphone is not None
        return headphone

    def update_headphone(
        self,
        headphone_id: int,
        name: str,
        measurement_source: str,
        notes: str,
    ) -> None:
        self.connection.execute(
            """
            UPDATE headphones
            SET name = ?, measurement_source = ?, notes = ?
            WHERE id = ?
            """,
            (name, measurement_source, notes, headphone_id),
        )
        self.connection.commit()

    def assign_photo(self, headphone_id: int, photo_id: int | None) -> None:
        self.connection.execute(
            "UPDATE headphones SET photo_id = ? WHERE id = ?", (photo_id, headphone_id)
        )
        self.connection.commit()

    def delete_headphone(self, headphone_id: int) -> Path | None:
        headphone = self.get_headphone(headphone_id)
        if headphone is None:
            return None
        self.connection.execute("DELETE FROM headphones WHERE id = ?", (headphone_id,))
        self.connection.commit()
        return Path(headphone.curve_path)

    # 曲库

    def _track_from_row(self, row: sqlite3.Row) -> Track:
        cover = None
        if row["cover_id"] is not None:
            cover = Cover(
                id=int(row["cover_id"]),
                path=row["cover_path"],
                name=row["cover_name"],
                width=int(row["cover_width"]),
                height=int(row["cover_height"]),
                sha256=row["cover_sha256"],
            )
        return Track(
            id=int(row["id"]),
            path=row["path"],
            title=row["title"],
            artist=row["artist"],
            album=row["album"],
            duration_ms=int(row["duration_ms"]),
            sample_rate=int(row["sample_rate"]),
            channels=int(row["channels"]),
            codec=row["codec"],
            cover=cover,
            favorite=bool(row["favorite"]),
            play_count=int(row["play_count"] or 0) if "play_count" in row.keys() else 0,
            added_at=str(row["added_at"] or ""),
        )

    _TRACK_SELECT = """
        SELECT t.*,
               c.id AS cover_id, c.path AS cover_path, c.name AS cover_name,
               c.width AS cover_width, c.height AS cover_height, c.sha256 AS cover_sha256
        FROM tracks t
        LEFT JOIN covers c ON c.id = t.cover_id
    """

    def list_tracks(self) -> list[Track]:
        rows = self.connection.execute(self._TRACK_SELECT + " ORDER BY t.id").fetchall()
        return [self._track_from_row(row) for row in rows]

    def get_track(self, track_id: int | None) -> Track | None:
        if track_id is None:
            return None
        row = self.connection.execute(self._TRACK_SELECT + " WHERE t.id = ?", (track_id,)).fetchone()
        return self._track_from_row(row) if row else None

    def find_track_by_path(self, path: Path | str) -> Track | None:
        row = self.connection.execute(
            self._TRACK_SELECT + " WHERE t.path_key = ?", (_path_key(path),)
        ).fetchone()
        return self._track_from_row(row) if row else None

    def add_track(
        self,
        path: Path | str,
        title: str,
        artist: str,
        album: str,
        duration_ms: int,
        sample_rate: int,
        channels: int,
        codec: str,
        cover_id: int | None = None,
    ) -> Track:
        path = Path(path)
        absolute = str(path.absolute())
        existing = self.find_track_by_path(absolute)
        if existing is not None:
            return existing
        cursor = self.connection.execute(
            """
            INSERT INTO tracks(
                path, path_key, title, artist, album, duration_ms,
                sample_rate, channels, codec, cover_id, added_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                absolute,
                _path_key(absolute),
                title,
                artist,
                album,
                int(duration_ms),
                int(sample_rate),
                int(channels),
                codec,
                cover_id,
                _now(),
            ),
        )
        self.connection.commit()
        track = self.get_track(int(cursor.lastrowid))
        assert track is not None
        return track

    def set_track_cover(self, track_id: int, cover_id: int | None) -> None:
        self.connection.execute(
            "UPDATE tracks SET cover_id = ? WHERE id = ?", (cover_id, track_id)
        )
        self.connection.commit()

    def delete_track(self, track_id: int) -> None:
        self.connection.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
        self.connection.commit()

    # 歌词

    def get_track_lyrics(self, track_id: int | None) -> TrackLyricsRecord | None:
        if track_id is None:
            return None
        row = self.connection.execute(
            "SELECT * FROM track_lyrics WHERE track_id = ?", (int(track_id),)
        ).fetchone()
        if row is None:
            return None
        return TrackLyricsRecord(
            track_id=int(row["track_id"]),
            content=row["content"],
            origin=str(row["origin"] or ""),
            origin_name=str(row["origin_name"] or ""),
            offset_ms=int(row["offset_ms"] or 0),
            updated_at=str(row["updated_at"] or ""),
        )

    def set_track_lyrics(
        self,
        track_id: int,
        content: str,
        *,
        origin: str = "manual",
        origin_name: str = "",
        offset_ms: int = 0,
    ) -> TrackLyricsRecord:
        self.connection.execute(
            """
            INSERT INTO track_lyrics(
                track_id, content, origin, origin_name, offset_ms, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(track_id) DO UPDATE SET
                content = excluded.content,
                origin = excluded.origin,
                origin_name = excluded.origin_name,
                offset_ms = excluded.offset_ms,
                updated_at = excluded.updated_at
            """,
            (
                int(track_id),
                str(content),
                str(origin),
                str(origin_name),
                int(offset_ms),
                _now(),
            ),
        )
        self.connection.commit()
        record = self.get_track_lyrics(track_id)
        assert record is not None
        return record

    def set_track_lyrics_offset(self, track_id: int, offset_ms: int) -> TrackLyricsRecord:
        existing = self.get_track_lyrics(track_id)
        if existing is None:
            self.connection.execute(
                """
                INSERT INTO track_lyrics(track_id, content, origin, origin_name, offset_ms, updated_at)
                VALUES (?, NULL, '', '', ?, ?)
                """,
                (int(track_id), int(offset_ms), _now()),
            )
        else:
            self.connection.execute(
                "UPDATE track_lyrics SET offset_ms = ?, updated_at = ? WHERE track_id = ?",
                (int(offset_ms), _now(), int(track_id)),
            )
        self.connection.commit()
        record = self.get_track_lyrics(track_id)
        assert record is not None
        return record

    def delete_track_lyrics(self, track_id: int) -> None:
        self.connection.execute(
            "DELETE FROM track_lyrics WHERE track_id = ?", (int(track_id),)
        )
        self.connection.commit()

    def set_track_favorite(self, track_id: int, favorite: bool) -> None:
        self.connection.execute(
            "UPDATE tracks SET favorite = ? WHERE id = ?", (1 if favorite else 0, track_id)
        )
        self.connection.commit()

    def increment_play_count(self, track_id: int) -> int:
        self.connection.execute(
            "UPDATE tracks SET play_count = play_count + 1 WHERE id = ?", (track_id,)
        )
        self.connection.commit()
        row = self.connection.execute(
            "SELECT play_count FROM tracks WHERE id = ?", (track_id,)
        ).fetchone()
        return int(row["play_count"] or 0) if row else 0

    # 歌单

    def _playlist_from_row(self, row: sqlite3.Row) -> Playlist:
        return Playlist(
            id=int(row["id"]),
            name=row["name"],
            created_at=row["created_at"] if "created_at" in row.keys() else "",
        )

    def list_playlists(self) -> list[Playlist]:
        rows = self.connection.execute("SELECT * FROM playlists ORDER BY id").fetchall()
        return [self._playlist_from_row(row) for row in rows]

    def get_playlist(self, playlist_id: int | None) -> Playlist | None:
        if playlist_id is None:
            return None
        row = self.connection.execute(
            "SELECT * FROM playlists WHERE id = ?", (playlist_id,)
        ).fetchone()
        return self._playlist_from_row(row) if row else None

    def find_playlist_by_name(self, name: str) -> Playlist | None:
        row = self.connection.execute(
            "SELECT * FROM playlists WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()
        return self._playlist_from_row(row) if row else None

    def create_playlist(self, name: str) -> Playlist:
        name = name.strip()
        if not name:
            raise ValueError("歌单名称不能为空")
        cursor = self.connection.execute(
            "INSERT INTO playlists(name, created_at) VALUES (?, ?)", (name, _now())
        )
        self.connection.commit()
        playlist = self.get_playlist(int(cursor.lastrowid))
        assert playlist is not None
        return playlist

    def get_or_create_playlist(self, name: str) -> Playlist:
        existing = self.find_playlist_by_name(name)
        if existing is not None:
            return existing
        return self.create_playlist(name)

    def rename_playlist(self, playlist_id: int, name: str) -> bool:
        name = name.strip()
        if not name:
            return False
        try:
            self.connection.execute(
                "UPDATE playlists SET name = ? WHERE id = ?", (name, playlist_id)
            )
            self.connection.commit()
            return True
        except sqlite3.IntegrityError:
            self.connection.rollback()
            return False

    def delete_playlist(self, playlist_id: int) -> None:
        self.connection.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
        self.connection.commit()

    def playlist_track_ids(self, playlist_id: int) -> list[int]:
        rows = self.connection.execute(
            "SELECT track_id FROM playlist_tracks WHERE playlist_id = ? ORDER BY position, track_id",
            (playlist_id,),
        ).fetchall()
        return [int(row["track_id"]) for row in rows]

    def list_playlist_tracks(self, playlist_id: int) -> list[Track]:
        rows = self.connection.execute(
            self._TRACK_SELECT
            + " JOIN playlist_tracks pt ON pt.track_id = t.id"
            + " WHERE pt.playlist_id = ? ORDER BY pt.position, t.id",
            (playlist_id,),
        ).fetchall()
        return [self._track_from_row(row) for row in rows]

    def add_tracks_to_playlist(self, playlist_id: int, track_ids: Iterable[int]) -> None:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(position), -1) AS max_position FROM playlist_tracks WHERE playlist_id = ?",
            (playlist_id,),
        ).fetchone()
        position = int(row["max_position"]) + 1
        added = False
        for track_id in track_ids:
            exists = self.connection.execute(
                "SELECT 1 FROM playlist_tracks WHERE playlist_id = ? AND track_id = ?",
                (playlist_id, track_id),
            ).fetchone()
            if exists is not None:
                continue
            self.connection.execute(
                "INSERT INTO playlist_tracks(playlist_id, track_id, position) VALUES (?, ?, ?)",
                (playlist_id, track_id, position),
            )
            position += 1
            added = True
        if added:
            self.connection.commit()

    def remove_track_from_playlist(self, playlist_id: int, track_id: int) -> None:
        self.connection.execute(
            "DELETE FROM playlist_tracks WHERE playlist_id = ? AND track_id = ?",
            (playlist_id, track_id),
        )
        self.connection.commit()

    # 场景与时间段

    def get_scene(self, track_id: int) -> Scene | None:
        row = self.connection.execute(
            "SELECT * FROM scenes WHERE track_id = ?", (track_id,)
        ).fetchone()
        if row is None:
            return None
        segment_rows = self.connection.execute(
            "SELECT * FROM segments WHERE scene_id = ? ORDER BY position, id",
            (int(row["id"]),),
        ).fetchall()
        segments = [
            Segment(
                id=int(segment["id"]),
                scene_id=int(segment["scene_id"]),
                start_ms=int(segment["start_ms"]),
                end_ms=int(segment["end_ms"]),
                target_id=segment["target_id"],
                manual_gain_db=float(segment["manual_gain_db"] or 0.0),
                position=int(segment["position"]),
            )
            for segment in segment_rows
        ]
        return Scene(
            id=int(row["id"]),
            track_id=int(row["track_id"]),
            source_id=row["source_id"],
            crossfade_ms=int(row["crossfade_ms"]),
            segments=segments,
        )

    def ensure_scene(
        self,
        track_id: int,
        duration_ms: int,
        source_id: int | None = None,
        target_id: int | None = None,
    ) -> Scene:
        scene = self.get_scene(track_id)
        if scene is not None:
            return scene
        cursor = self.connection.execute(
            """
            INSERT INTO scenes(track_id, source_id, crossfade_ms, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (track_id, source_id, 30, _now()),
        )
        scene_id = int(cursor.lastrowid)
        self.connection.execute(
            """
            INSERT INTO segments(scene_id, start_ms, end_ms, target_id, position)
            VALUES (?, ?, ?, ?, ?)
            """,
            (scene_id, 0, max(1, int(duration_ms)), target_id, 0),
        )
        self.connection.commit()
        scene = self.get_scene(track_id)
        assert scene is not None
        return scene

    def save_scene(
        self,
        scene_id: int,
        track_id: int,
        source_id: int | None,
        crossfade_ms: int,
        segments: Iterable[SegmentDraft],
        duration_ms: int,
    ) -> Scene:
        clean_segments = canonical_segments(list(segments), duration_ms)
        with self.connection:
            self.connection.execute(
                """
                UPDATE scenes
                SET source_id = ?, crossfade_ms = ?, updated_at = ?
                WHERE id = ?
                """,
                (source_id, max(0, min(500, int(crossfade_ms))), _now(), scene_id),
            )
            self.connection.execute("DELETE FROM segments WHERE scene_id = ?", (scene_id,))
            self.connection.executemany(
                """
                INSERT INTO segments(
                    scene_id, start_ms, end_ms, target_id, manual_gain_db, position
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        scene_id,
                        seg.start_ms,
                        seg.end_ms,
                        seg.target_id,
                        float(seg.manual_gain_db),
                        index,
                    )
                    for index, seg in enumerate(clean_segments)
                ],
            )
        scene = self.get_scene(track_id)
        assert scene is not None
        return scene

    def count_photos(self) -> int:
        row = self.connection.execute("SELECT COUNT(*) AS count FROM photos").fetchone()
        return int(row["count"])

    def count_covers(self) -> int:
        row = self.connection.execute("SELECT COUNT(*) AS count FROM covers").fetchone()
        return int(row["count"])
