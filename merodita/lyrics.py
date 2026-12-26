"""歌词解析、内嵌标签读取、同名 LRC 发现和曲库匹配。"""

from __future__ import annotations

import re
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from tinytag import TinyTag

if TYPE_CHECKING:
    from .db import Repository
    from .models import Track

MAX_LYRICS_BYTES = 4 * 1024 * 1024
MAX_OFFSET_MS = 30_000
EMPTY_LYRICS_MESSAGE = "这里是一片歌词的荒原"
KAOMOJI_DWELL_DEFAULT_MS = 3_000
KAOMOJI_DWELL_MIN_MS = 500
KAOMOJI_DWELL_MAX_MS = 20_000

# The exact list supplied for the lyrics wilderness.  Order is intentional:
# the saddest group appears first when a song has no lyrics.
KAOMOJI_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "失落 委屈系",
        (
            "(｡•́︿•̀｡)",
            "(´；ω；｀)",
            "(｡•́︿•̀｡)ゞ",
            "(；へ：)",
            "(´-ω-｀)",
            "(｡>﹏<｡)",
            "(╥﹏╥)",
            "(´。＿。｀)",
            "(´；д；)",
            "(;´༎ຶД༎ຶ;)",
        ),
    ),
    (
        "空旷 发呆系",
        (
            "( ˘•ω•˘ )",
            "(・_・;)",
            "( ˙-˙ )",
            "(´･_･)`",
            "( ˘･з･)",
            "(・ω・)",
            "(￣ω￣;)",
            "(´・ω・｀)",
            "(´-).｡oO`",
            "( ˘ω˘ )",
        ),
    ),
    (
        "无奈 尴尬系",
        (
            "(；￣Д￣)",
            "(￣▽￣;)",
            "(・∀・;)",
            "(°ー°〃)",
            "(ー_ー;)",
            "(´д｀;)",
            "(；´Д｀)",
            "(´Д;)`",
        ),
    ),
    (
        "温柔 治愈系",
        (
            "(｡･ω･｡)",
            "(´｡• ᵕ •｡)`",
            "( ˘ ³˘)♥",
            "(｡>ω<｡)",
            "(っ´ω)ﾉ`",
            "(๑•̀ㅂ•́)و",
            "(´ω)`",
            "(｡•̀ᴗ-)✧",
        ),
    ),
)

KAOMOJI: tuple[str, ...] = tuple(
    value for _category, values in KAOMOJI_GROUPS for value in values
)
KAOMOJI_CATEGORIES: tuple[str, ...] = tuple(
    category
    for category, values in KAOMOJI_GROUPS
    for _value in values
)


class LyricsError(ValueError):
    """歌词文件无法读取或内容为空。"""


@dataclass(frozen=True)
class LyricLine:
    time_ms: int | None
    text: str


@dataclass(frozen=True)
class LyricsDocument:
    lines: tuple[LyricLine, ...] = ()
    timed: bool = False
    metadata: dict[str, str] = field(default_factory=dict)
    offset_ms: int = 0

    @property
    def has_content(self) -> bool:
        return any(line.text.strip() for line in self.lines)

    @property
    def line_count(self) -> int:
        return sum(1 for line in self.lines if line.text.strip())


@dataclass
class TrackLyricsRecord:
    track_id: int
    content: str | None = None
    origin: str = ""
    origin_name: str = ""
    offset_ms: int = 0
    updated_at: str = ""


@dataclass
class ResolvedLyrics:
    raw: str = ""
    document: LyricsDocument = field(default_factory=LyricsDocument)
    source: str = "none"
    source_label: str = "未找到歌词"
    origin_name: str = ""
    offset_ms: int = 0
    has_custom: bool = False
    embedded_available: bool = False
    sidecar_available: bool = False

    @property
    def has_content(self) -> bool:
        return self.document.has_content


@dataclass
class LrcImportItem:
    path: str
    track_id: int | None
    track_title: str
    reason: str

    @property
    def imported(self) -> bool:
        return self.reason == "imported"


@dataclass
class LrcImportReport:
    items: list[LrcImportItem] = field(default_factory=list)

    @property
    def imported(self) -> list[LrcImportItem]:
        return [item for item in self.items if item.imported]

    @property
    def skipped(self) -> list[LrcImportItem]:
        return [item for item in self.items if not item.imported]

    @property
    def summary(self) -> str:
        if not self.items:
            return "没有选择 LRC 文件"
        return f"已匹配并导入 {len(self.imported)} 首，跳过 {len(self.skipped)} 个文件"


_META_RE = re.compile(r"^\[([A-Za-z#][A-Za-z0-9_#-]*):(.*?)\]\s*$")
_TIME_RE = re.compile(r"\[(\d{1,4}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_WORD_TIME_RE = re.compile(r"<\d{1,4}:\d{1,2}(?:[.:]\d{1,3})?>")
_BRACKET_RE = re.compile(r"[\(（\[【].*?[\)）\]】]")
_SEPARATOR_RE = re.compile(r"\s+(?:-|–|—)\s+")


def normalize_lyrics_text(text: str) -> str:
    """Canonical newlines and trim only outer blank lines."""

    value = str(text or "").replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    lines = value.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _timestamp_ms(minutes: str, seconds: str, fraction: str | None) -> int:
    millis = 0
    if fraction:
        millis = int(fraction.ljust(3, "0")[:3])
    return (int(minutes) * 60 + int(seconds)) * 1000 + millis


def parse_lyrics(text: str) -> LyricsDocument:
    """Parse standard LRC plus plain lyrics; merge equal-time translations."""

    value = normalize_lyrics_text(text)
    if not value:
        return LyricsDocument()
    metadata: dict[str, str] = {}
    timed_entries: list[tuple[int, str]] = []
    plain_entries: list[str] = []
    for raw_line in value.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        timestamps: list[int] = []
        position = 0
        while position < len(line):
            match = _TIME_RE.match(line, position)
            if match is None:
                break
            timestamps.append(_timestamp_ms(*match.groups()))
            position = match.end()
            while position < len(line) and line[position].isspace():
                position += 1
        if timestamps:
            lyric = _WORD_TIME_RE.sub("", line[position:]).strip()
            if lyric:
                for timestamp in timestamps:
                    timed_entries.append((timestamp, lyric))
            continue
        meta = _META_RE.match(line)
        if meta is not None:
            metadata[meta.group(1).lower()] = meta.group(2).strip()
            continue
        plain_entries.append(line)

    offset_ms = 0
    raw_offset = metadata.get("offset", "")
    if raw_offset:
        try:
            offset_ms = max(-MAX_OFFSET_MS, min(MAX_OFFSET_MS, int(float(raw_offset))))
        except ValueError:
            offset_ms = 0

    if timed_entries:
        grouped: OrderedDict[int, list[str]] = OrderedDict()
        for timestamp, lyric in sorted(timed_entries, key=lambda item: item[0]):
            texts = grouped.setdefault(timestamp, [])
            if lyric not in texts:
                texts.append(lyric)
        lines = tuple(
            LyricLine(timestamp, "\n".join(texts))
            for timestamp, texts in grouped.items()
        )
        return LyricsDocument(lines, True, metadata, offset_ms)

    if plain_entries:
        return LyricsDocument(
            tuple(LyricLine(None, line) for line in plain_entries),
            False,
            metadata,
            offset_ms,
        )
    return LyricsDocument((), False, metadata, offset_ms)


def decode_lyrics_bytes(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if len(data) >= 4 and data[1:2] == b"\x00" and data[3:4] == b"\x00":
        try:
            return data.decode("utf-16-le")
        except UnicodeDecodeError:
            pass
    for encoding in ("utf-8", "gb18030", "big5"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def read_lrc_file(path: Path | str) -> str:
    source = Path(path)
    try:
        data = source.read_bytes()
    except OSError as exc:
        raise LyricsError(f"无法读取歌词文件：{source.name}") from exc
    if len(data) > MAX_LYRICS_BYTES:
        raise LyricsError(f"歌词文件过大：{source.name}")
    text = normalize_lyrics_text(decode_lyrics_bytes(data))
    if not parse_lyrics(text).has_content:
        raise LyricsError(f"歌词文件为空或没有可显示的歌词：{source.name}")
    return text


@lru_cache(maxsize=32)
def _read_embedded_cached(path: str, mtime_ns: int, size: int) -> str:
    del mtime_ns, size  # they are cache-key inputs only
    try:
        tag = TinyTag.get(path, tags=True, duration=False, image=False)
    except Exception:
        return ""
    other = getattr(tag, "other", None) or {}
    values = other.get("lyrics", []) if hasattr(other, "get") else []
    candidates: list[str] = []
    for value in values:
        normalized = normalize_lyrics_text(str(value))
        if normalized and normalized not in candidates:
            candidates.append(normalized)
    # Prefer a timed frame if a file carries both unsynced and synced lyrics.
    for candidate in candidates:
        if parse_lyrics(candidate).timed:
            return candidate
    return candidates[0] if candidates else ""


def read_embedded_lyrics(path: Path | str) -> str:
    source = Path(path)
    try:
        stat = source.stat()
    except OSError:
        return ""
    return _read_embedded_cached(str(source), stat.st_mtime_ns, stat.st_size)


def find_sidecar_lrc(path: Path | str) -> Path | None:
    source = Path(path)
    direct = source.with_suffix(".lrc")
    if direct.is_file():
        return direct
    try:
        for candidate in source.parent.iterdir():
            if (
                candidate.is_file()
                and candidate.suffix.casefold() == ".lrc"
                and candidate.stem.casefold() == source.stem.casefold()
            ):
                return candidate
    except OSError:
        pass
    return None


SOURCE_LABELS = {
    "lrc": "导入 LRC",
    "manual": "手动编辑",
    "embedded": "内嵌歌词",
    "sidecar": "同名 LRC",
    "none": "未找到歌词",
}


def source_label(source: str) -> str:
    return SOURCE_LABELS.get(source, "自定义歌词")


def _match_key(text: str) -> str:
    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return "".join(character for character in value if character.isalnum())


def _without_brackets(text: str) -> str:
    return _BRACKET_RE.sub("", text).strip()


class LyricsManager:
    """Resolve visible lyrics and manage explicit per-track overrides."""

    def __init__(self, repository: "Repository") -> None:
        self.repository = repository

    def resolve(self, track: "Track | None") -> ResolvedLyrics:
        if track is None:
            return ResolvedLyrics()
        record = self.repository.get_track_lyrics(track.id)
        offset_ms = int(record.offset_ms) if record is not None else 0
        embedded = read_embedded_lyrics(track.path)
        sidecar_path = find_sidecar_lrc(track.path)
        sidecar = ""
        if sidecar_path is not None:
            try:
                sidecar = read_lrc_file(sidecar_path)
            except LyricsError:
                sidecar = ""
        custom = record.content if record is not None and record.content else ""
        if custom and parse_lyrics(custom).has_content:
            raw = normalize_lyrics_text(custom)
            source = (record.origin if record is not None else "") or "manual"
            origin_name = record.origin_name if record is not None else ""
            has_custom = True
        elif sidecar:
            raw = sidecar
            source = "sidecar"
            origin_name = sidecar_path.name if sidecar_path is not None else ""
            has_custom = False
        elif embedded:
            raw = embedded
            source = "embedded"
            origin_name = ""
            has_custom = False
        else:
            raw = ""
            source = "none"
            origin_name = ""
            has_custom = False
        return ResolvedLyrics(
            raw=raw,
            document=parse_lyrics(raw),
            source=source,
            source_label=source_label(source),
            origin_name=origin_name,
            offset_ms=offset_ms,
            has_custom=has_custom,
            embedded_available=bool(embedded),
            sidecar_available=bool(sidecar),
        )

    def save_text(
        self,
        track_id: int,
        text: str,
        *,
        origin: str = "manual",
        origin_name: str = "",
        offset_ms: int = 0,
    ) -> TrackLyricsRecord:
        normalized = normalize_lyrics_text(text)
        if not parse_lyrics(normalized).has_content:
            raise LyricsError("歌词不能为空")
        if len(normalized.encode("utf-8")) > MAX_LYRICS_BYTES:
            raise LyricsError("歌词内容过长")
        offset = max(-MAX_OFFSET_MS, min(MAX_OFFSET_MS, int(offset_ms)))
        return self.repository.set_track_lyrics(
            track_id,
            normalized,
            origin=origin if origin in {"manual", "lrc"} else "manual",
            origin_name=origin_name,
            offset_ms=offset,
        )

    def save_offset(self, track_id: int, offset_ms: int) -> TrackLyricsRecord:
        offset = max(-MAX_OFFSET_MS, min(MAX_OFFSET_MS, int(offset_ms)))
        return self.repository.set_track_lyrics_offset(track_id, offset)

    def remove_custom(self, track_id: int) -> None:
        self.repository.delete_track_lyrics(track_id)

    def match_lrc_files(
        self, paths: Iterable[Path | str], tracks: Iterable["Track"]
    ) -> LrcImportReport:
        report = LrcImportReport()
        track_list = list(tracks)
        records = {track.id: self.repository.get_track_lyrics(track.id) for track in track_list}
        assigned: set[int] = set()
        for supplied in paths:
            path = Path(supplied)
            try:
                raw = read_lrc_file(path)
            except LyricsError as exc:
                report.items.append(LrcImportItem(str(path), None, "", f"invalid:{exc}"))
                continue
            document = parse_lyrics(raw)
            meta_title = str(document.metadata.get("ti", "") or "")
            meta_artist = str(document.metadata.get("ar", "") or "")
            stem = path.stem
            candidates = [meta_title] if meta_title else []
            candidates.append(stem)
            parts: list[str] = []
            for candidate in list(candidates):
                for part in _SEPARATOR_RE.split(candidate):
                    cleaned = part.strip()
                    if cleaned and cleaned not in parts:
                        parts.append(cleaned)
            candidates.extend(parts)
            best_score = 0
            best: list[Track] = []
            for track in track_list:
                title = track.title or ""
                stem_title = Path(track.path).stem
                title_keys = {_match_key(title), _match_key(_without_brackets(title))}
                stem_keys = {_match_key(stem_title), _match_key(_without_brackets(stem_title))}
                title_keys.discard("")
                stem_keys.discard("")
                score = 0
                for index, candidate in enumerate(candidates):
                    key = _match_key(candidate)
                    if not key:
                        continue
                    priority = 120 if index == 0 and meta_title else 100
                    if key in title_keys:
                        score = max(score, priority)
                    elif key in stem_keys:
                        score = max(score, priority - 10)
                if score == 0:
                    continue
                artist_key = _match_key(track.artist)
                artist_sources = _match_key(meta_artist) + " ".join(_match_key(part) for part in parts)
                if artist_key and artist_key in artist_sources:
                    score += 25
                if score > best_score:
                    best_score, best = score, [track]
                elif score == best_score:
                    best.append(track)
            if not best or best_score < 70:
                report.items.append(LrcImportItem(str(path), None, "", "no_match"))
                continue
            if len(best) != 1:
                names = "、".join(track.title for track in best[:3])
                report.items.append(
                    LrcImportItem(str(path), None, names, "ambiguous")
                )
                continue
            track = best[0]
            if track.id in assigned:
                report.items.append(
                    LrcImportItem(str(path), track.id, track.title, "duplicate")
                )
                continue
            existing = records.get(track.id)
            if existing is not None and existing.content and existing.origin == "manual":
                report.items.append(
                    LrcImportItem(str(path), track.id, track.title, "manual_exists")
                )
                continue
            offset = int(existing.offset_ms) if existing is not None else 0
            self.repository.set_track_lyrics(
                track.id,
                raw,
                origin="lrc",
                origin_name=path.name,
                offset_ms=offset,
            )
            assigned.add(track.id)
            report.items.append(
                LrcImportItem(str(path), track.id, track.title, "imported")
            )
        return report


__all__ = [
    "KAOMOJI",
    "KAOMOJI_CATEGORIES",
    "KAOMOJI_DWELL_DEFAULT_MS",
    "KAOMOJI_DWELL_MAX_MS",
    "KAOMOJI_DWELL_MIN_MS",
    "KAOMOJI_GROUPS",
    "EMPTY_LYRICS_MESSAGE",
    "LrcImportItem",
    "LrcImportReport",
    "LyricLine",
    "LyricsDocument",
    "LyricsError",
    "LyricsManager",
    "ResolvedLyrics",
    "TrackLyricsRecord",
    "decode_lyrics_bytes",
    "find_sidecar_lrc",
    "normalize_lyrics_text",
    "parse_lyrics",
    "read_embedded_lyrics",
    "read_lrc_file",
    "source_label",
]
