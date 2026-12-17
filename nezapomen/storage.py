"""SQLite persistence layer for Nezapomen reminders and settings."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from .models import (
    AppSettings,
    Priority,
    Recurrence,
    Reminder,
    ReminderStatus,
    compute_next_due,
    format_dt,
    now_local,
    parse_dt,
)


def default_db_path() -> Path:
    """Return the default SQLite database path inside the project data directory."""
    root = Path(__file__).resolve().parent.parent
    return root / "data" / "reminders.db"


class ReminderStorage:
    """Thread-safe SQLite repository for reminders and application settings."""

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    due_at TEXT NOT NULL,
                    snoozed_until TEXT,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    recurrence TEXT NOT NULL DEFAULT 'none',
                    interval_minutes INTEGER NOT NULL DEFAULT 60,
                    sound_enabled INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'pending',
                    notified_at TEXT,
                    completed_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_reminders_status_due
                ON reminders (status, due_at, snoozed_until);
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_reminder(row: sqlite3.Row) -> Reminder:
        return Reminder(
            id=row["id"],
            title=row["title"],
            notes=row["notes"],
            due_at=parse_dt(row["due_at"]) or now_local(),
            snoozed_until=parse_dt(row["snoozed_until"]),
            priority=Priority(row["priority"]),
            recurrence=Recurrence(row["recurrence"]),
            interval_minutes=int(row["interval_minutes"]),
            sound_enabled=bool(row["sound_enabled"]),
            status=ReminderStatus(row["status"]),
            notified_at=parse_dt(row["notified_at"]),
            completed_at=parse_dt(row["completed_at"]),
            created_at=parse_dt(row["created_at"]) or now_local(),
            updated_at=parse_dt(row["updated_at"]) or now_local(),
        )

    def add_reminder(self, reminder: Reminder) -> Reminder:
        """Insert a new reminder and return it with its assigned ID."""
        title = reminder.title.strip()
        if not title:
            raise ValueError("Reminder title cannot be empty.")
        now = now_local()
        created = reminder.created_at or now
        updated = now
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO reminders (
                    title, notes, due_at, snoozed_until, priority, recurrence,
                    interval_minutes, sound_enabled, status, notified_at,
                    completed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    title,
                    reminder.notes.strip(),
                    format_dt(reminder.due_at),
                    format_dt(reminder.snoozed_until),
                    reminder.priority.value,
                    reminder.recurrence.value,
                    max(1, int(reminder.interval_minutes)),
                    1 if reminder.sound_enabled else 0,
                    reminder.status.value,
                    format_dt(reminder.notified_at),
                    format_dt(reminder.completed_at),
                    format_dt(created),
                    format_dt(updated),
                ),
            )
            self._conn.commit()
            reminder_id = cur.lastrowid
        return self.get_reminder(int(reminder_id))  # type: ignore[return-value]

    def get_reminder(self, reminder_id: int) -> Optional[Reminder]:
        """Fetch a single reminder by ID."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM reminders WHERE id = ?;",
                (reminder_id,),
            ).fetchone()
            return self._row_to_reminder(row) if row is not None else None

    def update_reminder(self, reminder: Reminder) -> Reminder:
        """Persist updates to an existing reminder."""
        if reminder.id is None:
            raise ValueError("Cannot update a reminder without an id.")
        title = reminder.title.strip()
        if not title:
            raise ValueError("Reminder title cannot be empty.")
        now = now_local()
        with self._lock:
            self._conn.execute(
                """
                UPDATE reminders SET
                    title = ?,
                    notes = ?,
                    due_at = ?,
                    snoozed_until = ?,
                    priority = ?,
                    recurrence = ?,
                    interval_minutes = ?,
                    sound_enabled = ?,
                    status = ?,
                    notified_at = ?,
                    completed_at = ?,
                    updated_at = ?
                WHERE id = ?;
                """,
                (
                    title,
                    reminder.notes.strip(),
                    format_dt(reminder.due_at),
                    format_dt(reminder.snoozed_until),
                    reminder.priority.value,
                    reminder.recurrence.value,
                    max(1, int(reminder.interval_minutes)),
                    1 if reminder.sound_enabled else 0,
                    reminder.status.value,
                    format_dt(reminder.notified_at),
                    format_dt(reminder.completed_at),
                    format_dt(now),
                    reminder.id,
                ),
            )
            self._conn.commit()
        updated = self.get_reminder(reminder.id)
        if updated is None:
            raise KeyError(f"Reminder {reminder.id} not found.")
        return updated

    def delete_reminder(self, reminder_id: int) -> bool:
        """Delete a reminder by ID. Returns True if a row was removed."""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM reminders WHERE id = ?;",
                (reminder_id,),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_reminders(
        self,
        filter_mode: str = "all",
        search: str = "",
        reference_now: Optional[datetime] = None,
    ) -> list[Reminder]:
        """List reminders filtered by view tab and search query."""
        ref = format_dt(reference_now or now_local())
        clauses: list[str] = []
        params: list[object] = []

        if filter_mode == "pending":
            clauses.append("status = 'pending'")
        elif filter_mode == "upcoming":
            clauses.append("status = 'pending' AND COALESCE(snoozed_until, due_at) > ?")
            params.append(ref)
        elif filter_mode == "overdue":
            clauses.append("status = 'pending' AND COALESCE(snoozed_until, due_at) <= ?")
            params.append(ref)
        elif filter_mode == "completed":
            clauses.append("status = 'completed'")
        elif filter_mode != "all":
            raise ValueError(f"Unknown filter_mode: {filter_mode}")

        query_text = search.strip()
        if query_text:
            clauses.append("(title LIKE ? OR notes LIKE ?)")
            like = f"%{query_text}%"
            params.extend([like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = (
            "ORDER BY completed_at DESC, updated_at DESC"
            if filter_mode == "completed"
            else "ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, "
            "COALESCE(snoozed_until, due_at) ASC, id ASC"
        )
        sql = f"SELECT * FROM reminders {where} {order};"

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [self._row_to_reminder(r) for r in rows]

    def get_due_reminders(self, reference_now: Optional[datetime] = None) -> list[Reminder]:
        """Return pending reminders whose effective due time has arrived and not yet notified."""
        ref = format_dt(reference_now or now_local())
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM reminders
                WHERE status = 'pending'
                  AND notified_at IS NULL
                  AND COALESCE(snoozed_until, due_at) <= ?
                ORDER BY COALESCE(snoozed_until, due_at) ASC, id ASC;
                """,
                (ref,),
            ).fetchall()
            return [self._row_to_reminder(r) for r in rows]

    def mark_triggered(
        self,
        reminder_id: int,
        reference_now: Optional[datetime] = None,
    ) -> Optional[Reminder]:
        """Update reminder state right after its notification fires.

        Recurring reminders advance to their next scheduled occurrence;
        one-off reminders are marked with notified_at so they are not re-fired
        until snoozed or edited.
        """
        now = (reference_now or now_local()).replace(microsecond=0)
        with self._lock:
            reminder = self.get_reminder(reminder_id)
            if reminder is None or reminder.status != ReminderStatus.PENDING:
                return reminder

            if reminder.recurrence != Recurrence.NONE:
                next_due = reminder.due_at
                if next_due <= now:
                    computed = compute_next_due(
                        next_due,
                        reminder.recurrence,
                        reminder.interval_minutes,
                        reference_now=now,
                    )
                    if computed is not None:
                        next_due = computed
                reminder.due_at = next_due
                reminder.snoozed_until = None
                reminder.notified_at = None
            else:
                reminder.notified_at = now
                reminder.snoozed_until = None

            return self.update_reminder(reminder)

    def complete_reminder(
        self,
        reminder_id: int,
        reference_now: Optional[datetime] = None,
    ) -> Optional[Reminder]:
        """Mark a one-off reminder completed, or advance a recurring reminder to next due."""
        now = (reference_now or now_local()).replace(microsecond=0)
        with self._lock:
            reminder = self.get_reminder(reminder_id)
            if reminder is None:
                return None

            if reminder.recurrence != Recurrence.NONE:
                next_due = compute_next_due(
                    reminder.due_at,
                    reminder.recurrence,
                    reminder.interval_minutes,
                    reference_now=now,
                )
                if next_due is not None:
                    reminder.due_at = next_due
                reminder.snoozed_until = None
                reminder.notified_at = None
                reminder.status = ReminderStatus.PENDING
                reminder.completed_at = None
            else:
                reminder.status = ReminderStatus.COMPLETED
                reminder.completed_at = now
                reminder.snoozed_until = None

            return self.update_reminder(reminder)

    def reopen_reminder(self, reminder_id: int) -> Optional[Reminder]:
        """Restore a completed reminder back to pending."""
        with self._lock:
            reminder = self.get_reminder(reminder_id)
            if reminder is None:
                return None
            reminder.status = ReminderStatus.PENDING
            reminder.completed_at = None
            reminder.notified_at = None
            reminder.snoozed_until = None
            return self.update_reminder(reminder)

    def snooze_reminder(
        self,
        reminder_id: int,
        minutes: int,
        reference_now: Optional[datetime] = None,
    ) -> Optional[Reminder]:
        """Postpone a reminder by the specified number of minutes."""
        now = (reference_now or now_local()).replace(microsecond=0)
        mins = max(1, int(minutes))
        target = now + timedelta(minutes=mins)
        with self._lock:
            reminder = self.get_reminder(reminder_id)
            if reminder is None:
                return None
            reminder.status = ReminderStatus.PENDING
            reminder.completed_at = None
            reminder.notified_at = None
            if reminder.recurrence == Recurrence.NONE:
                reminder.due_at = target
                reminder.snoozed_until = None
            else:
                reminder.snoozed_until = target
            return self.update_reminder(reminder)

    def clear_completed(self) -> int:
        """Delete all completed reminders and return the number deleted."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM reminders WHERE status = 'completed';")
            self._conn.commit()
            return cur.rowcount

    def count_summary(self, reference_now: Optional[datetime] = None) -> tuple[int, int]:
        """Return (pending_count, overdue_count)."""
        ref = format_dt(reference_now or now_local())
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS pending_count,
                    SUM(CASE WHEN COALESCE(snoozed_until, due_at) <= ? THEN 1 ELSE 0 END) AS overdue_count
                FROM reminders
                WHERE status = 'pending';
                """,
                (ref,),
            ).fetchone()
            pending = int(row["pending_count"] or 0)
            overdue = int(row["overdue_count"] or 0)
            return pending, overdue

    def load_settings(self) -> AppSettings:
        """Load persisted application settings, falling back to defaults."""
        defaults = AppSettings()
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings;").fetchall()
        data = {row["key"]: json.loads(row["value"]) for row in rows}
        return AppSettings(
            toast_enabled=bool(data.get("toast_enabled", defaults.toast_enabled)),
            sound_enabled=bool(data.get("sound_enabled", defaults.sound_enabled)),
            popup_enabled=bool(data.get("popup_enabled", defaults.popup_enabled)),
            dnd_enabled=bool(data.get("dnd_enabled", defaults.dnd_enabled)),
            minimize_to_tray=bool(data.get("minimize_to_tray", defaults.minimize_to_tray)),
            start_minimized=bool(data.get("start_minimized", defaults.start_minimized)),
            default_snooze_minutes=max(
                1, int(data.get("default_snooze_minutes", defaults.default_snooze_minutes))
            ),
            theme=str(data.get("theme", defaults.theme)),
        )

    def save_settings(self, settings: AppSettings) -> None:
        """Persist application settings."""
        payload = {
            "toast_enabled": settings.toast_enabled,
            "sound_enabled": settings.sound_enabled,
            "popup_enabled": settings.popup_enabled,
            "dnd_enabled": settings.dnd_enabled,
            "minimize_to_tray": settings.minimize_to_tray,
            "start_minimized": settings.start_minimized,
            "default_snooze_minutes": max(1, int(settings.default_snooze_minutes)),
            "theme": settings.theme,
        }
        with self._lock:
            for key, value in payload.items():
                self._conn.execute(
                    """
                    INSERT INTO settings (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value;
                    """,
                    (key, json.dumps(value)),
                )
            self._conn.commit()
