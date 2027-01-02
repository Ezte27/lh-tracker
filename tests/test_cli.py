"""CLI commands: due list, --all, add, review."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from lh_srs import load_state, main, save_state


def test_add_creates_card_due_now(state_path: Path, capsys):
    assert main(["--state", str(state_path), "add", "Bode Plots", "--course", "Circuits II"]) == 0
    out = capsys.readouterr().out
    assert "bode_plots" in out
    topics = load_state(state_path)
    topic = topics["bode_plots"]
    assert topic.title == "Bode Plots"
    assert topic.course == "Circuits II"
    assert topic.lh_source == "manual"
    # New cards are due immediately, so they appear on the default list.
    assert main(["--state", str(state_path)]) == 0
    due_out = capsys.readouterr().out
    assert "Bode Plots" in due_out
    assert "bode_plots" in due_out


def test_add_duplicate_title_gets_a_new_id(state_path: Path):
    main(["--state", str(state_path), "add", "Bode Plots", "--course", "Circuits II"])
    main(["--state", str(state_path), "add", "Bode Plots", "--course", "Circuits II"])
    topics = load_state(state_path)
    assert "bode_plots" in topics
    assert "bode_plots_2" in topics


def test_review_updates_due_date(state_path: Path, capsys):
    main(["--state", str(state_path), "add", "Bode Plots", "--course", "Circuits II"])
    before = load_state(state_path)["bode_plots"].card.to_dict()
    capsys.readouterr()

    assert main(["--state", str(state_path), "review", "bode_plots", "3"]) == 0
    out = capsys.readouterr().out
    assert "Good" in out
    after = load_state(state_path)["bode_plots"].card
    assert after.last_review is not None
    assert after.due > after.last_review
    assert after.to_dict() != before

    # After a Good rating the topic should leave today's due list.
    assert main(["--state", str(state_path)]) == 0
    due_out = capsys.readouterr().out
    assert "Nothing due today" in due_out


def test_review_unknown_id_fails(state_path: Path, capsys):
    assert main(["--state", str(state_path), "review", "missing", "3"]) == 2
    err = capsys.readouterr().err
    assert "Unknown topic id" in err


def test_all_groups_today_tomorrow_and_upcoming(state_path: Path, capsys):
    from lh_srs import Topic, new_card

    now = datetime.now(timezone.utc)
    today_topic = Topic(
        topic_id="due_today",
        title="Due Today",
        course="Circuits II",
        lh_source="manual",
        card=new_card(now),
    )
    tomorrow_topic = Topic(
        topic_id="due_tomorrow",
        title="Due Tomorrow",
        course="Circuits II",
        lh_source="manual",
        card=new_card(now + timedelta(days=1)),
    )
    upcoming_topic = Topic(
        topic_id="due_later",
        title="Due Later",
        course="Electronics",
        lh_source="manual",
        card=new_card(now + timedelta(days=5)),
    )
    save_state(
        state_path,
        {
            today_topic.topic_id: today_topic,
            tomorrow_topic.topic_id: tomorrow_topic,
            upcoming_topic.topic_id: upcoming_topic,
        },
    )
    capsys.readouterr()
    assert main(["--state", str(state_path), "--all"]) == 0
    out = capsys.readouterr().out
    assert "Today" in out
    assert "Tomorrow" in out
    assert "Upcoming" in out
    assert "Due Today" in out
    assert "Due Tomorrow" in out
    assert "Due Later" in out
    assert "interval" in out or "new" in out


def test_new_card_label_is_due_now_not_overdue_hour():
    from lh_srs import Topic, interval_label, new_card

    now = datetime.now().astimezone()
    topic = Topic(
        topic_id="fresh",
        title="Fresh",
        course="Circuits II",
        lh_source="manual",
        card=new_card(now),
    )
    label = interval_label(topic, now + timedelta(seconds=5))
    assert label == "due now"


def test_empty_state_suggests_add_or_sync(state_path: Path, capsys):
    assert main(["--state", str(state_path)]) == 0
    out = capsys.readouterr().out
    assert "No topics yet" in out
    assert "sync" in out
