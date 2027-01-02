"""FSRS scheduling behavior for session-level topics."""

from datetime import datetime, timedelta, timezone

from fsrs import Card, Rating

from lh_srs import apply_review, make_scheduler, new_card, Topic


NOW = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)


def _topic(card: Card | None = None) -> Topic:
    return Topic(
        topic_id="bode_plots",
        title="Bode Plots",
        course="Circuits II",
        lh_source="manual",
        card=card or new_card(NOW),
    )


def test_new_card_is_due_immediately():
    card = new_card(NOW)
    assert card.due == NOW
    assert card.last_review is None


def test_scheduler_uses_ninety_percent_retention():
    scheduler = make_scheduler()
    assert scheduler.desired_retention == 0.90
    assert scheduler.enable_fuzzing is False
    assert scheduler.learning_steps == ()


def test_good_review_schedules_days_ahead_not_minutes():
    topic = _topic()
    apply_review(topic, 3, reviewed_at=NOW)
    delta = topic.card.due - NOW
    # Session-level reviews should not come back in 10 minutes.
    assert delta >= timedelta(days=1)
    assert topic.card.last_review == NOW


def test_easy_waits_longer_than_good_which_waits_longer_than_again():
    dues = {}
    for rating in (1, 2, 3, 4):
        topic = _topic()
        apply_review(topic, rating, reviewed_at=NOW)
        dues[rating] = topic.card.due

    assert dues[1] <= dues[2] <= dues[3] <= dues[4]
    assert dues[4] > dues[1]


def test_second_good_review_increases_interval():
    topic = _topic()
    apply_review(topic, 3, reviewed_at=NOW)
    first_due = topic.card.due
    first_interval = first_due - NOW

    apply_review(topic, 3, reviewed_at=first_due)
    second_interval = topic.card.due - first_due
    assert second_interval > first_interval


def test_again_after_graduation_brings_the_topic_back_soon():
    topic = _topic()
    apply_review(topic, 4, reviewed_at=NOW)
    easy_due = topic.card.due

    apply_review(topic, 1, reviewed_at=easy_due)
    lapse_interval = topic.card.due - easy_due
    assert lapse_interval <= timedelta(days=2)
    assert topic.card.due < easy_due + (easy_due - NOW)


def test_rating_must_be_1_to_4():
    topic = _topic()
    try:
        apply_review(topic, 5, reviewed_at=NOW)
    except ValueError as exc:
        assert "1" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_review_card_matches_direct_fsrs_call():
    scheduler = make_scheduler()
    card = Card(card_id=1, due=NOW)
    updated, _log = scheduler.review_card(card, Rating.Good, review_datetime=NOW)

    topic = _topic(Card(card_id=1, due=NOW))
    apply_review(topic, 3, scheduler=scheduler, reviewed_at=NOW)
    assert topic.card.to_dict() == updated.to_dict()
