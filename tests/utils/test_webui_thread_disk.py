"""Tests for WebUI on-disk cleanup (legacy JSON + transcript JSONL)."""

from __future__ import annotations

from nanobot.webui.thread_disk import delete_webui_thread, webui_thread_file_path
from nanobot.webui.transcript import (
    append_transcript_object,
    webui_transcript_path,
    webui_transcript_segments_dir,
)


def test_delete_webui_thread_removes_legacy_json_and_transcript(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("nanobot.config.paths.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("nanobot.webui.transcript._MAX_TRANSCRIPT_FILE_BYTES", 520)
    monkeypatch.setattr("nanobot.webui.transcript._TARGET_ACTIVE_TRANSCRIPT_BYTES", 260)
    key = "websocket:k1"
    json_path = webui_thread_file_path(key)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text('{"x":1}', encoding="utf-8")
    for idx in range(1, 5):
        append_transcript_object(
            key,
            {"event": "user", "chat_id": "k1", "text": f"question {idx} " + ("x" * 24)},
        )
        append_transcript_object(
            key,
            {"event": "message", "chat_id": "k1", "text": f"answer {idx} " + ("y" * 24)},
        )
        append_transcript_object(key, {"event": "turn_end", "chat_id": "k1"})
    assert webui_transcript_path(key).is_file()
    assert webui_transcript_segments_dir(key).is_dir()
    assert delete_webui_thread(key) is True
    assert not json_path.is_file()
    assert not webui_transcript_path(key).is_file()
    assert not webui_transcript_segments_dir(key).exists()
    assert delete_webui_thread(key) is False


def test_colliding_chat_ids_do_not_share_or_delete_transcripts(tmp_path, monkeypatch):
    from nanobot.webui.transcript import read_transcript_lines

    monkeypatch.setattr("nanobot.config.paths.get_data_dir", lambda: tmp_path)
    root = tmp_path / "webui"
    root.mkdir()
    owner = "websocket:review:one"
    alias = "websocket:review_one"
    legacy = root / "websocket_review_one.jsonl"
    legacy.write_text('{"event":"message","chat_id":"review:one","text":"kept"}\n')
    assert read_transcript_lines(alias) == []
    append_transcript_object(alias, {"event": "message", "chat_id": "review_one", "text": "alias"})
    assert delete_webui_thread(alias)
    assert legacy.exists()
    assert [row["text"] for row in read_transcript_lines(owner)] == ["kept"]
    assert not legacy.exists()
    assert webui_transcript_path(owner) != webui_transcript_path(alias)


def test_legacy_segment_with_mixed_owners_is_left_on_disk(tmp_path, monkeypatch):
    from nanobot.webui.transcript import read_transcript_lines

    monkeypatch.setattr("nanobot.config.paths.get_data_dir", lambda: tmp_path)
    mixed = tmp_path / "webui" / "websocket_review_one.segments"
    mixed.mkdir(parents=True)
    segment = mixed / "000001.jsonl"
    segment.write_text(
        '{"event":"message","chat_id":"review:one","text":"one"}\n'
        '{"event":"message","chat_id":"review_one","text":"two"}\n',
        encoding="utf-8",
    )
    for key in ("websocket:review:one", "websocket:review_one"):
        assert read_transcript_lines(key) == []
        assert not delete_webui_thread(key)
        assert segment.exists()
