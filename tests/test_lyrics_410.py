from __future__ import annotations

import struct
from pathlib import Path

import pytest

from merodita.db import Repository
from merodita.lyrics import (
    EMPTY_LYRICS_MESSAGE,
    KAOMOJI,
    KAOMOJI_CATEGORIES,
    KAOMOJI_GROUPS,
    LyricsError,
    LyricsManager,
    decode_lyrics_bytes,
    find_sidecar_lrc,
    parse_lyrics,
    read_embedded_lyrics,
    read_lrc_file,
)


def _syncsafe(value: int) -> bytes:
    return bytes(
        [
            (value >> 21) & 0x7F,
            (value >> 14) & 0x7F,
            (value >> 7) & 0x7F,
            value & 0x7F,
        ]
    )


def _write_uslt_mp3(path: Path, text: str) -> None:
    descriptor = b"\xff\xfe" + "歌词".encode("utf-16-le") + b"\x00\x00"
    body = b"\x01eng" + descriptor + b"\xff\xfe" + text.encode("utf-16-le")
    frame = b"USLT" + struct.pack(">I", len(body)) + b"\x00\x00" + body
    tag = b"ID3" + bytes([3, 0, 0]) + _syncsafe(len(frame)) + frame
    # A tiny MPEG frame after the tag is enough for tinytag's tag-only read.
    path.write_bytes(tag + b"\xff\xfb\x90\x64" + b"\x00" * 417)


def _add(repo: Repository, path: Path, title: str, artist: str = "") -> int:
    track = repo.add_track(
        str(path), title, artist, "", 180000, 44100, 2, path.suffix.lstrip(".")
    )
    return track.id


def test_kaomoji_list_matches_the_supplied_wilderness_categories() -> None:
    assert EMPTY_LYRICS_MESSAGE == "这里是一片歌词的荒原"
    assert [len(values) for _name, values in KAOMOJI_GROUPS] == [10, 10, 8, 8]
    assert len(KAOMOJI) == 36
    assert len(set(KAOMOJI)) == 36
    assert [name for name, _values in KAOMOJI_GROUPS] == [
        "失落 委屈系",
        "空旷 发呆系",
        "无奈 尴尬系",
        "温柔 治愈系",
    ]
    assert KAOMOJI_CATEGORIES[0] == "失落 委屈系"
    assert KAOMOJI_CATEGORIES[10] == "空旷 发呆系"
    assert KAOMOJI_CATEGORIES[20] == "无奈 尴尬系"
    assert KAOMOJI_CATEGORIES[28] == "温柔 治愈系"
    assert KAOMOJI[0] == "(｡•́︿•̀｡)"
    assert KAOMOJI[9] == "(;´༎ຶД༎ຶ;)"
    # Keep the backticks that were part of the supplied entries.
    assert KAOMOJI[13] == "(´･_･)`"
    assert KAOMOJI[18] == "(´-).｡oO`"
    assert KAOMOJI[27] == "(´Д;)`"
    assert KAOMOJI[32] == "(っ´ω)ﾉ`"
    assert KAOMOJI[34] == "(´ω)`"
    assert KAOMOJI[-1] == "(｡•̀ᴗ-)✧"


def test_lrc_parser_handles_metadata_multiple_stamps_translation_and_plain_text() -> None:
    raw = (
        "[ti:示例]\n[ar:歌手]\n[offset:+250]\n"
        "[00:01.00][00:03.50]副歌\n"
        "[00:02.123]主歌 <00:02.50>增强\n"
        "[00:02.123]译文\n"
        "[00:04.5]\n"
    )
    document = parse_lyrics(raw)
    assert document.timed
    assert document.metadata["ti"] == "示例"
    assert document.offset_ms == 250
    assert [line.time_ms for line in document.lines] == [1000, 2123, 3500]
    assert [line.text for line in document.lines] == ["副歌", "主歌 增强\n译文", "副歌"]
    assert document.line_count == 3

    plain = parse_lyrics("第一行\n\n第二行\n")
    assert not plain.timed and plain.has_content
    assert [line.text for line in plain.lines] == ["第一行", "第二行"]
    assert not parse_lyrics("[ti:只有标签]\n").has_content
    assert not parse_lyrics("  \r\n ").has_content


def test_lrc_decoding_supports_utf8_gb18030_and_utf16(tmp_path: Path) -> None:
    text = "[00:01.00]中文歌词"
    assert decode_lyrics_bytes(b"\xef\xbb\xbf" + text.encode("utf-8")) == text
    assert decode_lyrics_bytes(text.encode("gb18030")) == text
    assert decode_lyrics_bytes(text.encode("utf-16")) == text
    path = tmp_path / "gb.lrc"
    path.write_bytes(text.encode("gb18030"))
    assert read_lrc_file(path) == text
    empty = tmp_path / "empty.lrc"
    empty.write_text("[ti:空]", encoding="utf-8")
    with pytest.raises(LyricsError):
        read_lrc_file(empty)


def test_embedded_uslt_lyrics_are_read_and_override_precedence_is_clear(
    tmp_path: Path,
) -> None:
    mp3 = tmp_path / "embedded.mp3"
    embedded_text = "[00:01.00]来自标签\n[00:03.00]第二行"
    _write_uslt_mp3(mp3, embedded_text)
    assert read_embedded_lyrics(mp3) == embedded_text

    repo = Repository(tmp_path / "library.db")
    try:
        track_id = _add(repo, mp3, "内嵌测试", "歌手")
        manager = LyricsManager(repo)
        resolved = manager.resolve(repo.get_track(track_id))
        assert resolved.source == "embedded" and not resolved.has_custom
        assert resolved.embedded_available
        assert resolved.document.timed and resolved.document.line_count == 2

        sidecar = mp3.with_suffix(".lrc")
        sidecar.write_text("[00:01.00]同名 LRC 优先于内嵌", encoding="utf-8")
        assert find_sidecar_lrc(mp3) == sidecar
        resolved = manager.resolve(repo.get_track(track_id))
        assert resolved.source == "sidecar" and resolved.document.lines[0].text == "同名 LRC 优先于内嵌"

        manager.save_text(
            track_id,
            "[00:02.00]手动保存\n[00:04.00]覆盖同名与内嵌",
            origin="lrc",
            origin_name="manual.lrc",
            offset_ms=500,
        )
        resolved = manager.resolve(repo.get_track(track_id))
        assert resolved.has_custom and resolved.source == "lrc"
        assert resolved.offset_ms == 500 and resolved.origin_name == "manual.lrc"
        assert resolved.document.lines[0].text == "手动保存"

        # Saving only a timing offset must not copy embedded lyrics into an override.
        manager.remove_custom(track_id)
        manager.save_offset(track_id, -300)
        resolved = manager.resolve(repo.get_track(track_id))
        assert not resolved.has_custom and resolved.offset_ms == -300
        assert resolved.source == "sidecar"
        assert repo.get_track_lyrics(track_id).content is None
    finally:
        repo.close()


def test_lyrics_overrides_persist_migrate_and_delete_with_the_track(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    repo = Repository(db_path)
    track_id = _add(repo, tmp_path / "song.flac", "持久化")
    manager = LyricsManager(repo)
    manager.save_text(
        track_id,
        "[00:00.00]第一句\n[00:02.00]第二句",
        origin="manual",
        origin_name="",
        offset_ms=-250,
    )
    repo.close()

    reopened = Repository(db_path)
    try:
        record = reopened.get_track_lyrics(track_id)
        assert record is not None and record.origin == "manual"
        assert record.offset_ms == -250 and "第二句" in record.content
        resolved = LyricsManager(reopened).resolve(reopened.get_track(track_id))
        assert resolved.has_custom and resolved.document.line_count == 2
        reopened.delete_track(track_id)
        assert reopened.get_track_lyrics(track_id) is None
        reopened.delete_track_lyrics(track_id)
        reopened.delete_track_lyrics(999999)
    finally:
        reopened.close()


def test_auto_match_lrc_by_song_name_and_metadata_without_overwriting_manual_edits(
    tmp_path: Path,
) -> None:
    repo = Repository(tmp_path / "library.db")
    try:
        tracks = [
            repo.get_track(_add(repo, tmp_path / "a.flac", "晴天", "周杰伦")),
            repo.get_track(_add(repo, tmp_path / "b.flac", "Shape of You", "Ed Sheeran")),
            repo.get_track(_add(repo, tmp_path / "c.flac", "Hello", "Adele")),
            repo.get_track(_add(repo, tmp_path / "d.flac", "Hello", "Lionel Richie")),
            repo.get_track(_add(repo, tmp_path / "e.flac", "Protected", "Artist X")),
        ]
        manager = LyricsManager(repo)
        manager.save_text(tracks[-1].id, "[00:00.00]我的手动歌词", origin="manual")
        files = {
            "sunny": tmp_path / "晴天 - 周杰伦.lrc",
            "shape": tmp_path / "random-file-name.lrc",
            "hello": tmp_path / "Hello.lrc",
            "protected": tmp_path / "Protected - Artist X.lrc",
            "missing": tmp_path / "不存在.lrc",
            "duplicate": tmp_path / "周杰伦 - 晴天.lrc",
        }
        files["sunny"].write_text("[00:01.00]故事的小黄花", encoding="utf-8")
        files["shape"].write_text(
            "[ti:Shape of You]\n[ar:Ed Sheeran]\n[00:01.00]The club isn't the best place",
            encoding="utf-8",
        )
        files["hello"].write_text("[00:01.00]Hello from the other side", encoding="utf-8")
        files["protected"].write_text("[00:01.00]不应覆盖", encoding="utf-8")
        files["missing"].write_text("[00:01.00]无对应歌曲", encoding="utf-8")
        files["duplicate"].write_text("[00:01.00]同一首的另一个文件", encoding="utf-8")

        report = manager.match_lrc_files(files.values(), tracks)
        assert len(report.imported) == 2
        by_name = {Path(item.path).name: item for item in report.items}
        assert by_name["晴天 - 周杰伦.lrc"].reason == "imported"
        assert by_name["random-file-name.lrc"].reason == "imported"
        assert by_name["Hello.lrc"].reason == "ambiguous"
        assert by_name["Protected - Artist X.lrc"].reason == "manual_exists"
        assert by_name["不存在.lrc"].reason == "no_match"
        assert by_name["周杰伦 - 晴天.lrc"].reason == "duplicate"
        assert report.summary == "已匹配并导入 2 首，跳过 4 个文件"

        sunny = manager.resolve(tracks[0])
        assert sunny.has_custom and sunny.source == "lrc"
        assert sunny.document.lines[0].text == "故事的小黄花"
        assert sunny.origin_name == "晴天 - 周杰伦.lrc"
        shape = manager.resolve(tracks[1])
        assert shape.document.lines[0].text == "The club isn't the best place"
        protected = manager.resolve(tracks[-1])
        assert protected.document.lines[0].text == "我的手动歌词"
    finally:
        repo.close()


def test_sidecar_discovery_is_case_insensitive_when_needed(tmp_path: Path) -> None:
    audio = tmp_path / "Track.FLAC"
    audio.write_bytes(b"")
    sidecar = tmp_path / "track.LRC"
    sidecar.write_text("[00:01.00]同名文件", encoding="utf-8")
    assert find_sidecar_lrc(audio) == sidecar
    assert not find_sidecar_lrc(tmp_path / "other.flac")
