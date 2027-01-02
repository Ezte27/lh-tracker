#!/usr/bin/env python3
"""LearnHarness FSRS helper (v1).

This CLI keeps one spaced-repetition card per study topic. After a LearnHarness
practice session you rate how the review felt (1–4). The FSRS scheduler then
picks the next due date, aiming for about 90% recall.

State lives in ``srs_state.json`` next to this file. LearnHarness's own data
folder is read during ``sync`` and is never modified.

Typical use (from this folder, with the virtual environment active):

    python lh_srs.py                  # topics due today or overdue
    python lh_srs.py --all            # Today / Tomorrow / Upcoming
    python lh_srs.py add "Bode Plots" --course "Circuits II"
    python lh_srs.py review bode_plots 3
    python lh_srs.py sync             # pick up new LearnHarness sessions
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from fsrs import Card, Rating, Scheduler

from gcal_sync import get_calendar_sync
from lh_reader import DiscoveredTopic, resolve_data_dir, scan_learnharness


# The tool's folder, not the current working directory. That way
# ``srs_state.json`` stays next to the script even if you launch it from
# another path.
TOOL_DIR = Path(__file__).resolve().parent
DEFAULT_STATE_PATH = TOOL_DIR / "srs_state.json"

# Target recall. 0.90 means FSRS tries to schedule reviews so you remember
# about 90% of topics when they come due.
DESIRED_RETENTION = 0.90

# Human labels for the four FSRS ratings.
RATING_LABELS = {
    1: "Again",
    2: "Hard",
    3: "Good",
    4: "Easy",
}

STATE_VERSION = 1


@dataclass
class Topic:
    """One reviewable study topic plus its FSRS card."""

    topic_id: str
    title: str
    course: str
    lh_source: str
    card: Card
    kind: str | None = None

    def to_record(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "title": self.title,
            "course": self.course,
            "lh_source": self.lh_source,
            "fsrs_card": self.card.to_dict(),
        }
        if self.kind:
            record["kind"] = self.kind
        return record

    @classmethod
    def from_record(cls, topic_id: str, record: dict[str, Any]) -> Topic:
        if not isinstance(record, dict):
            raise ValueError(f"Topic {topic_id!r} is not a JSON object")
        card_data = record.get("fsrs_card")
        if not isinstance(card_data, dict):
            raise ValueError(f"Topic {topic_id!r} is missing fsrs_card")
        title = record.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"Topic {topic_id!r} is missing a title")
        course = record.get("course")
        if not isinstance(course, str) or not course.strip():
            course = "Uncategorized"
        lh_source = record.get("lh_source")
        if not isinstance(lh_source, str):
            lh_source = ""
        kind = record.get("kind")
        if kind is not None and not isinstance(kind, str):
            kind = None
        return cls(
            topic_id=topic_id,
            title=title.strip(),
            course=course.strip(),
            lh_source=lh_source,
            card=Card.from_dict(card_data),
            kind=kind,
        )


def make_scheduler() -> Scheduler:
    """Build the FSRS scheduler used for every review.

    Default py-fsrs learning steps are 1 minute and 10 minutes. That fits
    flashcards, not a 15–30 minute LearnHarness practice session. Empty
    learning steps skip those minute-scale repeats: the first rating jumps
    straight to a day-scale interval. Fuzzing is off so the same rating on
    the same day always produces the same due date.
    """
    return Scheduler(
        desired_retention=DESIRED_RETENTION,
        learning_steps=(),
        relearning_steps=(timedelta(days=1),),
        enable_fuzzing=False,
    )


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def local_now() -> datetime:
    return datetime.now().astimezone()


def as_local(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone()


def slugify(title: str) -> str:
    """Turn ``Circuits II - Bode Plots`` into ``circuits_ii_bode_plots``."""
    slug = re.sub(r"[^a-z0-9]+", "_", title.strip().lower())
    return slug.strip("_") or "topic"


def unique_topic_id(title: str, existing_ids: Iterable[str]) -> str:
    base = slugify(title)
    taken = set(existing_ids)
    if base not in taken:
        return base
    suffix = 2
    while f"{base}_{suffix}" in taken:
        suffix += 1
    return f"{base}_{suffix}"


def new_card(now: datetime | None = None) -> Card:
    """A brand-new card is due immediately (FSRS default)."""
    now = utc_now() if now is None else now
    return Card(due=now)


# ---------------------------------------------------------------------------
# State file: load, save, atomic replace
# ---------------------------------------------------------------------------


def load_state(path: Path) -> dict[str, Topic]:
    """Read topics from ``srs_state.json``. A missing file means no topics yet."""
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Could not read state file {path}: {exc}") from exc

    if not isinstance(payload, dict):
        raise SystemExit(f"State file {path} must contain a JSON object")

    raw_topics = payload.get("topics", {})
    if not isinstance(raw_topics, dict):
        raise SystemExit(f"State file {path} has a non-object 'topics' field")

    topics: dict[str, Topic] = {}
    for topic_id, record in raw_topics.items():
        try:
            topics[str(topic_id)] = Topic.from_record(str(topic_id), record)
        except (TypeError, ValueError, KeyError) as exc:
            raise SystemExit(f"State file {path} has a bad topic {topic_id!r}: {exc}") from exc
    return topics


def state_to_payload(topics: dict[str, Topic]) -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "topics": {topic_id: topics[topic_id].to_record() for topic_id in sorted(topics)},
    }


def save_state(path: Path, topics: dict[str, Topic]) -> None:
    """Write state atomically: temp file in the same folder, then replace.

    A crash mid-write leaves the previous ``srs_state.json`` intact. The
    previous file is also copied to ``srs_state.json.bak`` before replace.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state_to_payload(topics), indent=2, ensure_ascii=False) + "\n"

    if path.exists():
        backup = path.with_name(path.name + ".bak")
        try:
            backup.write_bytes(path.read_bytes())
        except OSError:
            # A missing backup is not worth aborting the save.
            pass

    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


# ---------------------------------------------------------------------------
# Scheduling helpers
# ---------------------------------------------------------------------------


def is_due(topic: Topic, now: datetime | None = None) -> bool:
    """True when the card's local due date is today or earlier.

    A card due later today still shows up in the morning list, so you can
    plan the day's reviews in one sitting.
    """
    now = local_now() if now is None else now
    due_local = as_local(topic.card.due)
    return due_local.date() <= now.date()


def due_topics(topics: dict[str, Topic], now: datetime | None = None) -> list[Topic]:
    now = local_now() if now is None else now
    due = [topic for topic in topics.values() if is_due(topic, now)]
    # Course groups stay together; within a course, the most overdue card is first.
    return sorted(due, key=_course_urgency_key)


def _utc_due(topic: Topic) -> datetime:
    due = topic.card.due
    if due.tzinfo is None:
        due = due.replace(tzinfo=timezone.utc)
    return due


def _urgency_key(topic: Topic) -> tuple:
    # Most overdue first, then course, then title. Due timestamps are UTC.
    return (_utc_due(topic), topic.course.lower(), topic.title.lower(), topic.topic_id)


def _course_urgency_key(topic: Topic) -> tuple:
    return (topic.course.lower(), _utc_due(topic), topic.title.lower(), topic.topic_id)


def interval_label(topic: Topic, now: datetime | None = None) -> str:
    """Short due/overdue label for the CLI."""
    now = local_now() if now is None else now
    due_local = as_local(topic.card.due)
    delta = due_local - now
    seconds = delta.total_seconds()
    if due_local.date() < now.date():
        overdue_days = (now.date() - due_local.date()).days
        unit = "day" if overdue_days == 1 else "days"
        return f"overdue {overdue_days} {unit}"
    if seconds < 0:
        hours = int((-seconds) // 3600)
        if hours >= 1:
            unit = "hour" if hours == 1 else "hours"
            return f"overdue {hours} {unit}"
        # A card created a moment ago is due now, not "overdue 1 hour".
        return "due now"
    if due_local.date() == now.date():
        return "due today"
    days = (due_local.date() - now.date()).days
    if days == 1:
        return "due tomorrow"
    return f"in {days} days"


def scheduled_interval_days(topic: Topic) -> str:
    """How long FSRS waited between the last review and the current due date."""
    card = topic.card
    if card.last_review is None:
        return "new"
    last = card.last_review
    due = card.due
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if due.tzinfo is None:
        due = due.replace(tzinfo=timezone.utc)
    days = (due - last).total_seconds() / 86400
    if days < 1:
        hours = max(1, round(days * 24))
        return f"{hours}h interval"
    rounded = int(round(days))
    unit = "day" if rounded == 1 else "days"
    return f"{rounded}-{unit} interval"


def apply_review(
    topic: Topic,
    rating_value: int,
    *,
    scheduler: Scheduler | None = None,
    reviewed_at: datetime | None = None,
) -> Topic:
    if rating_value not in RATING_LABELS:
        raise ValueError("Rating must be 1 (Again), 2 (Hard), 3 (Good), or 4 (Easy)")
    scheduler = make_scheduler() if scheduler is None else scheduler
    reviewed_at = utc_now() if reviewed_at is None else reviewed_at
    if reviewed_at.tzinfo is None:
        raise ValueError("reviewed_at must be timezone-aware")
    rating = Rating(rating_value)
    updated_card, _review_log = scheduler.review_card(
        topic.card, rating, review_datetime=reviewed_at
    )
    topic.card = updated_card
    return topic


def register_topic(
    topics: dict[str, Topic],
    *,
    topic_id: str,
    title: str,
    course: str,
    lh_source: str,
    kind: str | None = None,
    now: datetime | None = None,
) -> Topic:
    topic = Topic(
        topic_id=topic_id,
        title=title,
        course=course or "Uncategorized",
        lh_source=lh_source,
        card=new_card(now),
        kind=kind,
    )
    topics[topic_id] = topic
    return topic


def already_tracked(topics: dict[str, Topic], discovered: DiscoveredTopic) -> bool:
    """Dedupe a sync hit against cards already in state.

    Match on topic id, LearnHarness source path, or the same title+course
    (so a manual ``add`` is not duplicated when sync later finds the session).
    """
    if discovered.topic_id in topics:
        return True
    discovered_title = discovered.title.casefold()
    discovered_course = discovered.course.casefold()
    for topic in topics.values():
        if topic.lh_source and topic.lh_source == discovered.lh_source:
            return True
        if (
            topic.title.casefold() == discovered_title
            and topic.course.casefold() == discovered_course
        ):
            return True
        # Manual add often leaves course as Uncategorized; still treat the
        # same title as the same topic.
        if topic.title.casefold() == discovered_title and (
            topic.course == "Uncategorized" or discovered.course == "Uncategorized"
        ):
            return True
    return False


# ---------------------------------------------------------------------------
# Display
# ---------------------------------------------------------------------------


def print_due(topics: dict[str, Topic], now: datetime | None = None) -> None:
    now = local_now() if now is None else now
    due = due_topics(topics, now)
    if not topics:
        print("No topics yet. Add one with:")
        print('  python lh_srs.py add "Bode Plots" --course "Circuits II"')
        print("or scan LearnHarness with:")
        print("  python lh_srs.py sync")
        return
    if not due:
        print("Nothing due today. Run  python lh_srs.py --all  to see the full schedule.")
        return

    print(f"Due and overdue ({len(due)})")
    print()
    current_course = None
    for topic in due:
        if topic.course != current_course:
            current_course = topic.course
            print(f"  {current_course}")
        print(f"    {topic.topic_id}")
        print(f"      {topic.title}  ·  {interval_label(topic, now)}")
        print(f"      python lh_srs.py review {topic.topic_id} <1-4>")
        print()
    print("Ratings: 1=Again  2=Hard  3=Good  4=Easy")


def print_all(topics: dict[str, Topic], now: datetime | None = None) -> None:
    now = local_now() if now is None else now
    if not topics:
        print_due(topics, now)
        return

    today = now.date()
    tomorrow = today + timedelta(days=1)
    groups: dict[str, list[Topic]] = {"Today": [], "Tomorrow": [], "Upcoming": []}
    for topic in sorted(topics.values(), key=_urgency_key):
        due_date = as_local(topic.card.due).date()
        if due_date <= today:
            groups["Today"].append(topic)
        elif due_date == tomorrow:
            groups["Tomorrow"].append(topic)
        else:
            groups["Upcoming"].append(topic)

    print(f"Schedule as of {today.isoformat()}")
    for heading, key_date in (
        ("Today", today),
        ("Tomorrow", tomorrow),
        ("Upcoming", None),
    ):
        items = groups[heading]
        date_bit = f" ({key_date.isoformat()})" if key_date else ""
        print()
        print(f"{heading}{date_bit} — {len(items)}")
        if not items:
            print("  (none)")
            continue
        for topic in items:
            due_local = as_local(topic.card.due)
            print(
                f"  {due_local.date().isoformat()}  {topic.topic_id}  "
                f"{topic.course}: {topic.title}"
            )
            print(
                f"      {interval_label(topic, now)}  ·  {scheduled_interval_days(topic)}"
            )


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_add(args: argparse.Namespace) -> int:
    title = args.title.strip()
    if not title:
        print("Topic title cannot be empty.", file=sys.stderr)
        return 2
    course = (args.course or "Uncategorized").strip() or "Uncategorized"
    topics = load_state(args.state)
    topic_id = unique_topic_id(title, topics)
    topic = register_topic(
        topics,
        topic_id=topic_id,
        title=title,
        course=course,
        lh_source="manual",
        kind="manual",
    )
    save_state(args.state, topics)
    get_calendar_sync().upsert_review_event(
        topic.topic_id, topic.title, topic.course, topic.card.due
    )
    print(f"Added {topic.topic_id}")
    print(f"  {topic.course}: {topic.title}")
    print("  due now — review it after you practice:")
    print(f"  python lh_srs.py review {topic.topic_id} <1-4>")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    topics = load_state(args.state)
    topic = topics.get(args.topic_id)
    if topic is None:
        print(f"Unknown topic id {args.topic_id!r}.", file=sys.stderr)
        print("Run  python lh_srs.py --all  to list ids.", file=sys.stderr)
        return 2
    try:
        apply_review(topic, args.rating)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    save_state(args.state, topics)
    get_calendar_sync().upsert_review_event(
        topic.topic_id, topic.title, topic.course, topic.card.due
    )
    due_local = as_local(topic.card.due)
    label = RATING_LABELS[args.rating]
    print(f"Reviewed {topic.topic_id} as {args.rating} ({label})")
    print(f"  next due: {due_local.strftime('%Y-%m-%d %H:%M %Z')}  ({interval_label(topic)})")
    print(f"  {scheduled_interval_days(topic)}")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    try:
        data_dir = resolve_data_dir(args.data_dir)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"Scanning LearnHarness data (read-only): {data_dir}")
    scan = scan_learnharness(data_dir)
    for warning in scan.warnings:
        print(f"  warning: {warning}")

    topics = load_state(args.state)
    added: list[Topic] = []
    skipped_existing = 0
    for discovered in scan.topics:
        if already_tracked(topics, discovered):
            skipped_existing += 1
            continue
        topic = register_topic(
            topics,
            topic_id=_sync_topic_id(discovered.topic_id, topics),
            title=discovered.title,
            course=discovered.course,
            lh_source=discovered.lh_source,
            kind=discovered.kind,
        )
        added.append(topic)

    if added:
        save_state(args.state, topics)
        calendar = get_calendar_sync()
        for topic in added:
            calendar.upsert_review_event(
                topic.topic_id, topic.title, topic.course, topic.card.due
            )

    print(
        f"Read {scan.files_read} file(s). "
        f"Found {len(scan.topics)} session-level topic(s). "
        f"Skipped {scan.skipped_propositions} proposition(s) and "
        f"{scan.skipped_chains} chain(s)."
    )
    print(f"Already tracked: {skipped_existing}. Newly added: {len(added)}.")
    for topic in added:
        print(f"  + {topic.topic_id}  {topic.course}: {topic.title}")
    if added:
        print("New cards are due now. Review after you practice.")
    return 0


def _sync_topic_id(preferred: str, topics: dict[str, Topic]) -> str:
    if preferred not in topics:
        return preferred
    return unique_topic_id(preferred, topics)


def cmd_list_due(args: argparse.Namespace) -> int:
    topics = load_state(args.state)
    now = local_now()
    if args.all:
        print_all(topics, now)
    else:
        print_due(topics, now)
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lh_srs.py",
        description="FSRS spaced-repetition helper for LearnHarness study topics.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Show Today, Tomorrow, and Upcoming reviews instead of only due topics.",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=DEFAULT_STATE_PATH,
        help="Path to srs_state.json (default: next to lh_srs.py).",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="LearnHarness data folder (overrides LH_DATA_DIR and the OS default).",
    )

    sub = parser.add_subparsers(dest="command")

    add_parser = sub.add_parser("add", help="Create a new topic that is due now.")
    add_parser.add_argument("title", help='Topic title, e.g. "Bode Plots"')
    add_parser.add_argument("--course", default="Uncategorized", help="Course name")

    review_parser = sub.add_parser("review", help="Rate a topic after practicing it.")
    review_parser.add_argument("topic_id", help="Topic id shown by the due list")
    review_parser.add_argument(
        "rating",
        type=int,
        choices=[1, 2, 3, 4],
        help="1=Again, 2=Hard, 3=Good, 4=Easy",
    )

    sync_parser = sub.add_parser(
        "sync",
        help="Read LearnHarness data and register new session-level topics.",
    )
    # SUPPRESS so  `lh_srs.py --data-dir X sync`  is not overwritten by the
    # subparser default when the flag is omitted after `sync`.
    sync_parser.add_argument(
        "--data-dir",
        default=argparse.SUPPRESS,
        help="LearnHarness data folder for this scan.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.state = Path(args.state)

    # ``sync --data-dir`` should win over the global flag when both appear.
    if args.command == "add":
        return cmd_add(args)
    if args.command == "review":
        return cmd_review(args)
    if args.command == "sync":
        return cmd_sync(args)
    return cmd_list_due(args)


if __name__ == "__main__":
    sys.exit(main())
