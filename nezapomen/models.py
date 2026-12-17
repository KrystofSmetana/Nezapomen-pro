"""Data models and recurrence helpers for Nezapomen."""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Optional


class Priority(str, Enum):
    """Reminder priority level."""

    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class Recurrence(str, Enum):
    """Supported reminder recurrence schedules."""

    NONE = "none"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    INTERVAL = "interval"


class ReminderStatus(str, Enum):
    """Lifecycle status of a reminder."""

    PENDING = "pending"
    COMPLETED = "completed"


DATETIME_FORMAT = "%Y-%m-%dT%H:%M:%S"


def now_local() -> datetime:
    """Return current local time truncated to seconds."""
    return datetime.now().replace(microsecond=0)


def format_dt(dt: Optional[datetime]) -> Optional[str]:
    """Serialize a datetime to ISO-8601 string without microseconds."""
    if dt is None:
        return None
    return dt.replace(microsecond=0).strftime(DATETIME_FORMAT)


def parse_dt(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 datetime string stored by Nezapomen."""
    if not value:
        return None
    return datetime.fromisoformat(value).replace(microsecond=0)


def add_months(dt: datetime, months: int = 1) -> datetime:
    """Add calendar months while clamping to the target month's last day."""
    total_months = (dt.year * 12 + (dt.month - 1)) + months
    year, zero_month = divmod(total_months, 12)
    month = zero_month + 1
    last_day = calendar.monthrange(year, month)[1]
    return dt.replace(year=year, month=month, day=min(dt.day, last_day))


def compute_next_due(
    current_due: datetime,
    recurrence: Recurrence,
    interval_minutes: int = 60,
    reference_now: Optional[datetime] = None,
) -> Optional[datetime]:
    """Compute the next occurrence strictly after reference_now (or current_due).

    Returns None when recurrence is NONE.
    """
    if recurrence == Recurrence.NONE:
        return None

    anchor = (reference_now or now_local()).replace(microsecond=0)
    candidate = current_due.replace(microsecond=0)

    def _step(dt: datetime) -> datetime:
        if recurrence == Recurrence.DAILY:
            return dt + timedelta(days=1)
        if recurrence == Recurrence.WEEKLY:
            return dt + timedelta(weeks=1)
        if recurrence == Recurrence.MONTHLY:
            return add_months(dt, 1)
        if recurrence == Recurrence.INTERVAL:
            mins = max(1, int(interval_minutes))
            return dt + timedelta(minutes=mins)
        raise ValueError(f"Unsupported recurrence: {recurrence}")

    # Advance at least once, and catch up past missed occurrences if needed.
    candidate = _step(candidate)
    if recurrence == Recurrence.INTERVAL and candidate <= anchor:
        mins = max(1, int(interval_minutes))
        elapsed_seconds = (anchor - candidate).total_seconds()
        jumps = int(elapsed_seconds // (mins * 60)) + 1
        candidate = candidate + timedelta(minutes=mins * jumps)
    else:
        while candidate <= anchor:
            candidate = _step(candidate)

    return candidate


@dataclass
class Reminder:
    """Represents a single user reminder."""

    title: str
    due_at: datetime
    notes: str = ""
    priority: Priority = Priority.NORMAL
    recurrence: Recurrence = Recurrence.NONE
    interval_minutes: int = 60
    sound_enabled: bool = True
    status: ReminderStatus = ReminderStatus.PENDING
    id: Optional[int] = None
    snoozed_until: Optional[datetime] = None
    notified_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime = field(default_factory=now_local)
    updated_at: datetime = field(default_factory=now_local)

    @property
    def effective_due(self) -> datetime:
        """Return the active trigger time (snooze overrides scheduled due_at)."""
        return self.snoozed_until if self.snoozed_until is not None else self.due_at

    def is_overdue(self, reference: Optional[datetime] = None) -> bool:
        """Return True when pending and past its effective due time."""
        if self.status != ReminderStatus.PENDING:
            return False
        ref = reference or now_local()
        return self.effective_due <= ref

    def recurrence_label(self) -> str:
        """Return human-readable recurrence summary."""
        if self.recurrence == Recurrence.NONE:
            return "Once"
        if self.recurrence == Recurrence.DAILY:
            return "Daily"
        if self.recurrence == Recurrence.WEEKLY:
            return "Weekly"
        if self.recurrence == Recurrence.MONTHLY:
            return "Monthly"
        mins = max(1, self.interval_minutes)
        if mins % 1440 == 0:
            days = mins // 1440
            return f"Every {days}d"
        if mins % 60 == 0:
            hours = mins // 60
            return f"Every {hours}h"
        return f"Every {mins}m"


@dataclass
class AppSettings:
    """User-configurable application settings persisted in SQLite."""

    toast_enabled: bool = True
    sound_enabled: bool = True
    popup_enabled: bool = True
    dnd_enabled: bool = False
    minimize_to_tray: bool = True
    start_minimized: bool = False
    default_snooze_minutes: int = 10
    theme: str = "dark"
