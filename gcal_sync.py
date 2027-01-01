"""Google Calendar seam for a later version.

v1 of lh-tracker does **not** talk to Google Calendar. Review dates live only
in ``srs_state.json``. This module is the plug-in point for v2:

* keep calendar I/O out of the CLI and the FSRS scheduler
* store a ``calendar_event_id`` on each topic when events exist
* update an existing event on review instead of creating duplicates

The functions below are no-ops so ``lh_srs.py`` can already call them.
When v2 lands, replace the bodies; the CLI call sites stay the same.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping


# Planned v2 calendar name from the project blueprint.
CALENDAR_NAME = "INTEC Study (FSRS)"


class CalendarSync:
    """Interface a real Google Calendar client will implement in v2."""

    def upsert_review_event(
        self,
        topic_id: str,
        title: str,
        course: str,
        due: datetime,
        existing_event_id: str | None = None,
    ) -> str | None:
        """Create or move the calendar event for one topic.

        Returns the event id to store on the topic, or ``None`` in v1.
        ``existing_event_id`` is the value v2 will keep on the topic record
        so a review *moves* the event instead of adding a second one.
        """
        return None

    def sync_all(self, topics: Mapping[str, Mapping[str, Any]]) -> None:
        """Push every topic's due date. No-op until v2."""
        return None


def get_calendar_sync() -> CalendarSync:
    """Return the calendar backend. v1 always returns the no-op stub."""
    return CalendarSync()
