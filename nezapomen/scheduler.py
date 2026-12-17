"""Background reminder scheduler."""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Callable, Optional

from .models import Reminder, now_local
from .storage import ReminderStorage

logger = logging.getLogger(__name__)


class ReminderScheduler:
    """Polls storage on a background thread and dispatches due reminders."""

    def __init__(
        self,
        storage: ReminderStorage,
        on_due: Callable[[Reminder], None],
        poll_interval: float = 1.0,
        now_provider: Callable[[], datetime] = now_local,
    ) -> None:
        self._storage = storage
        self._on_due = on_due
        self._poll_interval = max(0.2, float(poll_interval))
        self._now_provider = now_provider
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the background scheduler thread if not already running."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._wake_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="NezapomenScheduler",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """Signal the scheduler thread to stop and wait briefly for exit."""
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def wake(self) -> None:
        """Trigger an immediate check cycle (e.g., after adding/editing a reminder)."""
        self._wake_event.set()

    def check_once(self) -> list[Reminder]:
        """Check for due reminders once, dispatch callbacks, and update trigger state.

        Returns the list of reminders that were triggered.
        """
        now = self._now_provider()
        due_items = self._storage.get_due_reminders(reference_now=now)
        triggered: list[Reminder] = []

        for item in due_items:
            if item.id is None:
                continue
            # Snapshot pre-advance details so the UI/notification shows the exact due time
            # and recurrence context that just fired.
            fired_snapshot = Reminder(
                id=item.id,
                title=item.title,
                notes=item.notes,
                due_at=item.effective_due,
                snoozed_until=item.snoozed_until,
                priority=item.priority,
                recurrence=item.recurrence,
                interval_minutes=item.interval_minutes,
                sound_enabled=item.sound_enabled,
                status=item.status,
                notified_at=item.notified_at,
                completed_at=item.completed_at,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
            self._storage.mark_triggered(item.id, reference_now=now)
            try:
                self._on_due(fired_snapshot)
            except Exception:
                logger.exception("Error handling due reminder id=%s", item.id)
            triggered.append(fired_snapshot)

        return triggered

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.check_once()
            except Exception:
                logger.exception("Scheduler check cycle failed")
            self._wake_event.wait(timeout=self._poll_interval)
            self._wake_event.clear()
