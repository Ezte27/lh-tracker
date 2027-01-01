"""Read-only scanner for a LearnHarness ``data/`` folder.

LearnHarness stores teaching/practice sessions and a knowledge graph as plain
JSON and JSONL. This module never writes, locks, or migrates those files.

The public LearnHarness docs describe a native layout (session JSON under
``chats/``, graph ledgers under ``graph/``). Real installs can still drift, so
every reader here is defensive: unknown shapes are skipped with a warning
instead of crashing the CLI.

Session-level topics are kept. Micro-propositions (graph nodes) and reasoning
chains are counted and skipped, because one FSRS card should mean one
15–30 minute practice topic, not one extracted fact.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


# Files that are part of the known graph layout but are not topic sources.
# They are still opened so a corrupt file can be reported, then ignored.
GRAPH_NON_TOPIC_FILES = {
    "nodes.jsonl",
    "chains.jsonl",
    "coverage.jsonl",
    "positions.json",
    "render-settings.json",
    "format.json",
}

# Session JSON keys we will accept as a title, in priority order.
TITLE_KEYS = ("title", "name", "topic", "label", "sessionTitle", "session_title")

# Session JSON keys we will accept as a stable id.
ID_KEYS = ("id", "sessionId", "session_id", "chatId", "chat_id")

# Optional course / subject keys. LearnHarness session files do not currently
# document a course field; these are tolerated if a future version adds one.
COURSE_KEYS = ("course", "subject", "class", "className", "class_name")


@dataclass(frozen=True)
class DiscoveredTopic:
    """One session-level topic found in LearnHarness data."""

    topic_id: str
    title: str
    course: str
    lh_source: str
    kind: str | None = None


@dataclass
class ScanResult:
    """Outcome of a read-only scan. ``warnings`` are safe to print to the user."""

    data_dir: Path
    topics: list[DiscoveredTopic] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped_propositions: int = 0
    skipped_chains: int = 0
    files_read: int = 0


def empty_scan(data_dir: Path) -> ScanResult:
    return ScanResult(data_dir=data_dir, topics=[], warnings=[])


def default_learnharness_data_dir(
    *,
    platform: str | None = None,
    environ: dict[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Return the usual LearnHarness data directory for this OS.

    Windows: ``%APPDATA%\\LearnHarness\\data``
    macOS:   ``~/Library/Application Support/LearnHarness/data``
    Linux:   ``$XDG_CONFIG_HOME/LearnHarness/data`` or ``~/.config/LearnHarness/data``

    This is the folder that *contains* ``chats/`` and ``graph/``.
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else home

    if platform == "win32":
        roaming = environ.get("APPDATA")
        if not roaming:
            raise FileNotFoundError(
                "APPDATA is not set. Pass --data-dir or set LH_DATA_DIR to the "
                "LearnHarness data folder (the one that contains chats/ and graph/)."
            )
        return Path(roaming) / "LearnHarness" / "data"

    if platform == "darwin":
        return home / "Library" / "Application Support" / "LearnHarness" / "data"

    xdg = environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "LearnHarness" / "data"
    return home / ".config" / "LearnHarness" / "data"


def resolve_data_dir(
    override: str | Path | None = None,
    *,
    environ: dict[str, str] | None = None,
) -> Path:
    """Pick the LearnHarness data directory.

    Priority: explicit ``--data-dir``, then ``LH_DATA_DIR``, then the OS default.
    The directory is not created; a missing folder is a scan-time warning.
    """
    environ = os.environ if environ is None else environ
    if override:
        return Path(override).expanduser()
    env_override = environ.get("LH_DATA_DIR")
    if env_override:
        return Path(env_override).expanduser()
    return default_learnharness_data_dir(environ=environ)


def scan_learnharness(data_dir: Path) -> ScanResult:
    """Scan ``chats/`` and ``graph/`` under ``data_dir`` without writing anything."""
    result = empty_scan(data_dir)
    if not data_dir.exists():
        result.warnings.append(
            f"LearnHarness data folder not found: {data_dir}. "
            "Install LearnHarness, or pass --data-dir / set LH_DATA_DIR."
        )
        return result
    if not data_dir.is_dir():
        result.warnings.append(f"LearnHarness data path is not a folder: {data_dir}")
        return result

    chats_dir = data_dir / "chats"
    graph_dir = data_dir / "graph"

    if chats_dir.is_dir():
        _scan_directory(chats_dir, data_dir, result, source_prefix="chats")
    else:
        result.warnings.append(f"No chats/ folder under {data_dir}")

    if graph_dir.is_dir():
        _scan_graph(graph_dir, data_dir, result)
    else:
        result.warnings.append(f"No graph/ folder under {data_dir}")

    result.topics = _dedupe_discovered(result.topics)
    return result


def _scan_directory(
    folder: Path,
    data_dir: Path,
    result: ScanResult,
    *,
    source_prefix: str,
) -> None:
    for path in sorted(folder.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".json", ".jsonl"}:
            continue
        if not _is_within(data_dir, path):
            result.warnings.append(f"Skipped path outside the data folder: {path}")
            continue
        relative = f"{source_prefix}/{path.name}"
        records = _read_records(path, result)
        for index, record in enumerate(records):
            _consider_record(record, relative, result, index=index)


def _scan_graph(graph_dir: Path, data_dir: Path, result: ScanResult) -> None:
    for path in sorted(graph_dir.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".json", ".jsonl"}:
            continue
        if not _is_within(data_dir, path):
            result.warnings.append(f"Skipped path outside the data folder: {path}")
            continue

        relative = f"graph/{path.name}"
        records = _read_records(path, result)

        if path.name == "nodes.jsonl":
            # Proposition ledger: useful as a skip count, never as FSRS cards.
            for record in records:
                if looks_like_proposition(record):
                    result.skipped_propositions += 1
                elif isinstance(record, dict) and _session_title(record):
                    # Tolerant fallback if a future graph file stores sessions here.
                    _consider_record(record, relative, result)
                else:
                    result.warnings.append(
                        f"{relative}: skipped a line that is not a proposition or session"
                    )
            continue

        if path.name == "chains.jsonl":
            for record in records:
                if looks_like_chain(record):
                    result.skipped_chains += 1
                else:
                    result.warnings.append(
                        f"{relative}: skipped a line that is not a reasoning chain"
                    )
            continue

        if path.name == "sessions.jsonl":
            # Checkpoints only record chatId + foldedAt. Titles live on chat files.
            untitled = 0
            for record in records:
                if isinstance(record, dict) and _session_title(record) and _session_id(record):
                    _consider_record(record, relative, result)
                else:
                    untitled += 1
            if untitled:
                result.warnings.append(
                    f"{relative}: {untitled} extraction checkpoint(s) have no title; "
                    "session titles are read from chats/*.json instead"
                )
            continue

        if path.name == "sources.json":
            _consider_sources(records, relative, result)
            continue

        if path.name in GRAPH_NON_TOPIC_FILES:
            continue

        for index, record in enumerate(records):
            _consider_record(record, relative, result, index=index)


def _consider_sources(records: list[Any], relative: str, result: ScanResult) -> None:
    """Imported notes in ``graph/sources.json`` are session-level study sources."""
    if len(records) == 1 and isinstance(records[0], dict) and not _session_id(records[0]):
        mapping = records[0]
        # Native shape: { "src_…": { "id", "filePath", "importedAt" }, ... }
        if mapping and all(isinstance(value, dict) for value in mapping.values()):
            for source_id, payload in mapping.items():
                topic = _topic_from_source(str(source_id), payload, relative)
                if topic is None:
                    result.warnings.append(
                        f"{relative}: skipped imported source {source_id!r} (no usable title)"
                    )
                else:
                    result.topics.append(topic)
            return

    for index, record in enumerate(records):
        _consider_record(record, relative, result, index=index)


def _topic_from_source(
    source_id: str, payload: dict[str, Any], relative: str
) -> DiscoveredTopic | None:
    file_path = payload.get("filePath") or payload.get("path") or payload.get("title")
    title = None
    if isinstance(file_path, str) and file_path.strip():
        title = Path(file_path).stem or file_path.strip()
    if not title:
        title = _session_title(payload)
    if not title:
        return None
    topic_id = _session_id(payload) or source_id
    course = _course_from_record(payload, title)
    return DiscoveredTopic(
        topic_id=_safe_topic_id(topic_id),
        title=title.strip(),
        course=course,
        lh_source=f"{relative}#{topic_id}",
        kind="notes",
    )


def _consider_record(
    record: Any,
    relative: str,
    result: ScanResult,
    *,
    index: int = 0,
) -> None:
    if looks_like_proposition(record):
        result.skipped_propositions += 1
        return
    if looks_like_chain(record):
        result.skipped_chains += 1
        return
    if not isinstance(record, dict):
        result.warnings.append(f"{relative}: skipped a non-object record at index {index}")
        return

    # A JSON object whose values are themselves session objects (tolerant).
    if not _session_title(record) and record and all(isinstance(v, dict) for v in record.values()):
        nested_found = False
        for nested_id, nested in record.items():
            if _session_title(nested):
                nested_found = True
                _consider_record(
                    {**nested, "id": _session_id(nested) or nested_id},
                    relative,
                    result,
                )
        if nested_found:
            return

    title = _session_title(record)
    topic_id = _session_id(record)
    if not title:
        # Untitled objects are common (settings blobs, checkpoints). Skip quietly
        # unless the object looks like it *tried* to be a session.
        if topic_id and any(key in record for key in ("messages", "createdAt", "kind")):
            result.warnings.append(
                f"{relative}: session {topic_id!r} has no title; skipped"
            )
        return
    if not topic_id:
        topic_id = Path(relative).stem

    kind = record.get("kind")
    if kind is not None and not isinstance(kind, str):
        kind = None
    # Native docs: absent kind means a teaching session.
    if kind is None and ("messages" in record or relative.startswith("chats/")):
        kind = "teach"

    result.topics.append(
        DiscoveredTopic(
            topic_id=_safe_topic_id(topic_id),
            title=title.strip(),
            course=_course_from_record(record, title),
            lh_source=relative,
            kind=kind,
        )
    )


def looks_like_proposition(record: Any) -> bool:
    """Graph nodes are short-named propositions with a full ``statement``."""
    if not isinstance(record, dict):
        return False
    if "statement" in record and ("name" in record or "aliases" in record):
        return True
    node_id = record.get("id")
    return isinstance(node_id, str) and node_id.startswith("n_") and "statement" in record


def looks_like_chain(record: Any) -> bool:
    """Reasoning chains list premise node ids and a conclusion node id."""
    if not isinstance(record, dict):
        return False
    return "premises" in record and "conclusion" in record


def _session_title(record: dict[str, Any]) -> str | None:
    for key in TITLE_KEYS:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _session_id(record: dict[str, Any]) -> str | None:
    for key in ID_KEYS:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, int):
            return str(value)
    return None


def _course_from_record(record: dict[str, Any], title: str) -> str:
    for key in COURSE_KEYS:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    guessed = _course_from_title(title)
    return guessed or "Uncategorized"


def _course_from_title(title: str) -> str | None:
    """If a title looks like ``Circuits II - Bode Plots``, use the left side.

    Only split when the left side is short. This is a convenience guess, not a
    LearnHarness field.
    """
    for separator in (" — ", " – ", " - ", ": "):
        if separator in title:
            left, right = title.split(separator, 1)
            left, right = left.strip(), right.strip()
            if 2 <= len(left) <= 40 and right:
                return left
    return None


def _safe_topic_id(raw: str) -> str:
    """Keep ids CLI-friendly: no spaces or path separators."""
    cleaned = "".join(ch if ch.isalnum() or ch in {"_", "-", "."} else "_" for ch in raw.strip())
    return cleaned.strip("._") or "topic"


def _dedupe_discovered(topics: Iterable[DiscoveredTopic]) -> list[DiscoveredTopic]:
    """Keep the first topic for each id. Chat files are scanned before graph files."""
    seen: set[str] = set()
    unique: list[DiscoveredTopic] = []
    for topic in topics:
        if topic.topic_id in seen:
            continue
        seen.add(topic.topic_id)
        unique.append(topic)
    return unique


def _read_records(path: Path, result: ScanResult) -> list[Any]:
    """Load a .json object/array or a .jsonl file. Never raises to the caller."""
    result.files_read += 1
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        result.warnings.append(f"Could not read {path.name}: {exc}")
        return []

    if path.suffix.lower() == ".jsonl":
        return _parse_jsonl(text, path.name, result)
    return _parse_json_document(text, path.name, result)


def _parse_jsonl(text: str, label: str, result: ScanResult) -> list[Any]:
    records: list[Any] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            records.append(json.loads(stripped))
        except json.JSONDecodeError as exc:
            result.warnings.append(f"{label}:{line_number}: invalid JSONL ({exc.msg})")
    return records


def _parse_json_document(text: str, label: str, result: ScanResult) -> list[Any]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        result.warnings.append(f"{label}: invalid JSON ({exc.msg})")
        return []

    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        return [payload]
    result.warnings.append(f"{label}: JSON root is {type(payload).__name__}, expected object or array")
    return []


def _is_within(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False
