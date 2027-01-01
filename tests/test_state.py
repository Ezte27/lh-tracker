"""srs_state.json round-trip and atomic writes."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fsrs import Card

from lh_srs import (
    Topic,
    apply_review,
    load_state,
    new_card,
    save_state,
    state_to_payload,
)


NOW = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)


def _sample_topics() -> dict[str, Topic]:
    topic = Topic(
        topic_id="circuits2_thevenin",
        title="Thevenin & Norton Equivalents",
        course="Circuits II",
        lh_source="graph/node_or_session_ref",
        card=new_card(NOW),
        kind="practice",
    )
    apply_review(topic, 3, reviewed_at=NOW)
    return {topic.topic_id: topic}


def test_missing_state_file_loads_empty(tmp_path: Path):
    assert load_state(tmp_path / "missing.json") == {}


def test_state_round_trip_preserves_card_fields(tmp_path: Path):
    path = tmp_path / "srs_state.json"
    original = _sample_topics()
    save_state(path, original)

    loaded = load_state(path)
    assert set(loaded) == set(original)
    restored = loaded["circuits2_thevenin"]
    expected = original["circuits2_thevenin"]
    assert restored.title == expected.title
    assert restored.course == expected.course
    assert restored.lh_source == expected.lh_source
    assert restored.kind == expected.kind
    assert restored.card.to_dict() == expected.card.to_dict()

    # Card.from_dict is the documented deserializer.
    raw = json.loads(path.read_text(encoding="utf-8"))
    card = Card.from_dict(raw["topics"]["circuits2_thevenin"]["fsrs_card"])
    assert card.to_dict() == expected.card.to_dict()


def test_payload_matches_documented_schema(tmp_path: Path):
    payload = state_to_payload(_sample_topics())
    record = payload["topics"]["circuits2_thevenin"]
    assert payload["version"] == 1
    assert set(record) >= {"title", "course", "lh_source", "fsrs_card"}
    card = record["fsrs_card"]
    for key in ("card_id", "state", "step", "stability", "difficulty", "due", "last_review"):
        assert key in card


def test_save_is_atomic_and_leaves_no_temp_file(tmp_path: Path):
    path = tmp_path / "srs_state.json"
    save_state(path, _sample_topics())
    leftovers = list(tmp_path.glob("srs_state.json*.tmp"))
    assert leftovers == []
    assert path.exists()

    # A second save writes a .bak of the previous file.
    topics = load_state(path)
    apply_review(topics["circuits2_thevenin"], 4, reviewed_at=NOW + timedelta(days=3))
    save_state(path, topics)
    backup = tmp_path / "srs_state.json.bak"
    assert backup.exists()
    backup_payload = json.loads(backup.read_text(encoding="utf-8"))
    current_payload = json.loads(path.read_text(encoding="utf-8"))
    assert backup_payload["topics"]["circuits2_thevenin"]["fsrs_card"]["last_review"] != (
        current_payload["topics"]["circuits2_thevenin"]["fsrs_card"]["last_review"]
    )


def test_corrupt_state_file_exits(tmp_path: Path):
    path = tmp_path / "srs_state.json"
    path.write_text("{not json", encoding="utf-8")
    try:
        load_state(path)
    except SystemExit as exc:
        assert "Could not read state file" in str(exc)
    else:
        raise AssertionError("expected SystemExit")
