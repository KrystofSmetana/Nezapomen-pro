"""Tkinter desktop interface for Nezapomen."""

from __future__ import annotations

import sqlite3
import tkinter as tk
from datetime import datetime, timedelta
from queue import Empty, Queue
from tkinter import messagebox, simpledialog, ttk

from . import APP_NAME
from .models import (
    AppSettings,
    Priority,
    Recurrence,
    Reminder,
    ReminderStatus,
    now_local,
)
from .notifier import WindowsNotifier
from .scheduler import ReminderScheduler
from .storage import ReminderStorage

DISPLAY_DATETIME_FORMAT = "%Y-%m-%d %H:%M"


class ReminderApp(tk.Tk):
    """Main reminder window and application lifecycle."""

    def __init__(self) -> None:
        super().__init__()
        self.title(APP_NAME)
        self.geometry("850x520")
        self.minsize(650, 380)

        self.storage = ReminderStorage()
        self.settings: AppSettings = self.storage.load_settings()
        self.notifier = WindowsNotifier(balloon_fallback=self._show_notification_fallback)
        self.scheduler = ReminderScheduler(self.storage, self._on_due)
        self._ui_events: Queue[tuple[str, str, str]] = Queue()

        self.filter_var = tk.StringVar(value="All")
        self.search_var = tk.StringVar()
        self.summary_var = tk.StringVar()

        self._build_window()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.refresh()
        self.after(100, self._process_ui_events)
        self.scheduler.start()

    def _build_window(self) -> None:
        toolbar = ttk.Frame(self, padding=(12, 12, 12, 6))
        toolbar.pack(fill=tk.X)

        ttk.Button(toolbar, text="New reminder", command=self._new_reminder).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="Complete", command=self._complete_reminder).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(toolbar, text="Snooze", command=self._snooze_reminder).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(toolbar, text="Delete", command=self._delete_reminder).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Label(toolbar, textvariable=self.summary_var).pack(side=tk.RIGHT)

        controls = ttk.Frame(self, padding=(12, 0, 12, 8))
        controls.pack(fill=tk.X)
        ttk.Label(controls, text="Show:").pack(side=tk.LEFT)
        filter_box = ttk.Combobox(
            controls,
            textvariable=self.filter_var,
            values=("All", "Pending", "Upcoming", "Overdue", "Completed"),
            state="readonly",
            width=12,
        )
        filter_box.pack(side=tk.LEFT, padx=(6, 16))
        filter_box.bind("<<ComboboxSelected>>", self.refresh)

        ttk.Label(controls, text="Search:").pack(side=tk.LEFT)
        search_entry = ttk.Entry(controls, textvariable=self.search_var)
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))
        self.search_var.trace_add("write", self.refresh)

        table_frame = ttk.Frame(self, padding=(12, 0, 12, 12))
        table_frame.pack(fill=tk.BOTH, expand=True)
        columns = ("due", "title", "priority", "recurrence", "status")
        self.table = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
        self.table.heading("due", text="Due")
        self.table.heading("title", text="Reminder")
        self.table.heading("priority", text="Priority")
        self.table.heading("recurrence", text="Repeats")
        self.table.heading("status", text="Status")
        self.table.column("due", width=145, stretch=False)
        self.table.column("title", width=300)
        self.table.column("priority", width=90, stretch=False)
        self.table.column("recurrence", width=100, stretch=False)
        self.table.column("status", width=100, stretch=False)
        self.table.tag_configure("overdue", foreground="#c0392b")
        self.table.tag_configure("completed", foreground="#777777")

        scrollbar = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.table.bind("<Double-1>", lambda _event: self._complete_reminder())

    def refresh(self, *_args: object) -> None:
        """Reload the visible reminders and summary counts."""
        for item_id in self.table.get_children():
            self.table.delete(item_id)

        reminders = self.storage.list_reminders(
            filter_mode=self.filter_var.get().lower(),
            search=self.search_var.get(),
        )
        now = now_local()
        for reminder in reminders:
            tags: tuple[str, ...] = ()
            if reminder.status == ReminderStatus.COMPLETED:
                tags = ("completed",)
            elif reminder.is_overdue(now):
                tags = ("overdue",)

            self.table.insert(
                "",
                tk.END,
                iid=str(reminder.id),
                values=(
                    reminder.effective_due.strftime(DISPLAY_DATETIME_FORMAT),
                    reminder.title,
                    reminder.priority.value.title(),
                    reminder.recurrence_label(),
                    reminder.status.value.title(),
                ),
                tags=tags,
            )

        pending, overdue = self.storage.count_summary(reference_now=now)
        self.summary_var.set(f"{pending} pending · {overdue} overdue")

    def _selected_reminder_id(self) -> int | None:
        selection = self.table.selection()
        if not selection:
            messagebox.showinfo(APP_NAME, "Select a reminder first.", parent=self)
            return None
        return int(selection[0])

    def _new_reminder(self) -> None:
        dialog = ReminderDialog(self)
        self.wait_window(dialog)
        if dialog.result is None:
            return
        try:
            self.storage.add_reminder(dialog.result)
        except (ValueError, sqlite3.Error) as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self)
            return
        self.scheduler.wake()
        self.refresh()

    def _complete_reminder(self) -> None:
        reminder_id = self._selected_reminder_id()
        if reminder_id is None:
            return
        try:
            self.storage.complete_reminder(reminder_id)
        except sqlite3.Error as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self)
            return
        self.refresh()
        self.scheduler.wake()

    def _snooze_reminder(self) -> None:
        reminder_id = self._selected_reminder_id()
        if reminder_id is None:
            return
        minutes = simpledialog.askinteger(
            APP_NAME,
            "Snooze for how many minutes?",
            initialvalue=self.settings.default_snooze_minutes,
            minvalue=1,
            parent=self,
        )
        if minutes is None:
            return
        try:
            self.storage.snooze_reminder(reminder_id, minutes)
        except sqlite3.Error as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self)
            return
        self.refresh()
        self.scheduler.wake()

    def _delete_reminder(self) -> None:
        reminder_id = self._selected_reminder_id()
        if reminder_id is None:
            return
        if not messagebox.askyesno(APP_NAME, "Delete this reminder?", parent=self):
            return
        try:
            self.storage.delete_reminder(reminder_id)
        except sqlite3.Error as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self)
            return
        self.refresh()

    def _on_due(self, reminder: Reminder) -> None:
        self.notifier.notify_reminder(reminder, self.settings)
        self._ui_events.put(("refresh", "", ""))

    def _show_notification_fallback(self, title: str, body: str) -> None:
        self._ui_events.put(("notification", title, body))

    def _process_ui_events(self) -> None:
        while True:
            try:
                event, title, body = self._ui_events.get_nowait()
            except Empty:
                break
            if event == "refresh":
                self.refresh()
            elif event == "notification":
                messagebox.showinfo(title, body, parent=self)
        self.after(100, self._process_ui_events)

    def _on_close(self) -> None:
        self.scheduler.stop()
        self.storage.close()
        self.destroy()


class ReminderDialog(tk.Toplevel):
    """Dialog for creating a reminder."""

    def __init__(self, parent: ReminderApp) -> None:
        super().__init__(parent)
        self.title("New reminder")
        self.transient(parent)
        self.resizable(False, False)
        self.result: Reminder | None = None

        default_due = (now_local() + timedelta(hours=1)).replace(second=0, microsecond=0)
        self.title_var = tk.StringVar()
        self.due_var = tk.StringVar(value=default_due.strftime(DISPLAY_DATETIME_FORMAT))
        self.priority_var = tk.StringVar(value=Priority.NORMAL.value)
        self.recurrence_var = tk.StringVar(value=Recurrence.NONE.value)
        self.interval_var = tk.StringVar(value="60")

        form = ttk.Frame(self, padding=12)
        form.pack(fill=tk.BOTH, expand=True)
        ttk.Label(form, text="Title").grid(row=0, column=0, sticky=tk.W, pady=4)
        title_entry = ttk.Entry(form, textvariable=self.title_var, width=42)
        title_entry.grid(row=0, column=1, sticky=tk.EW, pady=4)
        ttk.Label(form, text="Due (YYYY-MM-DD HH:MM)").grid(row=1, column=0, sticky=tk.W, pady=4)
        ttk.Entry(form, textvariable=self.due_var).grid(row=1, column=1, sticky=tk.EW, pady=4)
        ttk.Label(form, text="Priority").grid(row=2, column=0, sticky=tk.W, pady=4)
        ttk.Combobox(
            form,
            textvariable=self.priority_var,
            values=tuple(priority.value for priority in Priority),
            state="readonly",
        ).grid(row=2, column=1, sticky=tk.EW, pady=4)
        ttk.Label(form, text="Repeat").grid(row=3, column=0, sticky=tk.W, pady=4)
        recurrence_box = ttk.Combobox(
            form,
            textvariable=self.recurrence_var,
            values=tuple(recurrence.value for recurrence in Recurrence),
            state="readonly",
        )
        recurrence_box.grid(row=3, column=1, sticky=tk.EW, pady=4)
        ttk.Label(form, text="Interval (minutes)").grid(row=4, column=0, sticky=tk.W, pady=4)
        interval_entry = ttk.Entry(form, textvariable=self.interval_var)
        interval_entry.grid(row=4, column=1, sticky=tk.EW, pady=4)
        ttk.Label(form, text="Notes").grid(row=5, column=0, sticky=tk.NW, pady=4)
        self.notes_text = tk.Text(form, width=42, height=5, wrap=tk.WORD)
        self.notes_text.grid(row=5, column=1, sticky=tk.EW, pady=4)

        buttons = ttk.Frame(form)
        buttons.grid(row=6, column=0, columnspan=2, sticky=tk.E, pady=(8, 0))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Save", command=self._save).pack(side=tk.RIGHT, padx=(0, 8))
        form.columnconfigure(1, weight=1)
        recurrence_box.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._update_interval_state(interval_entry),
        )
        self._update_interval_state(interval_entry)
        self.bind("<Return>", lambda _event: self._save())
        self.bind("<Escape>", lambda _event: self.destroy())
        self.grab_set()
        title_entry.focus_set()

    def _update_interval_state(self, entry: ttk.Entry) -> None:
        state = "normal" if self.recurrence_var.get() == Recurrence.INTERVAL.value else "disabled"
        entry.configure(state=state)

    def _save(self) -> None:
        title = self.title_var.get().strip()
        if not title:
            messagebox.showerror(APP_NAME, "Enter a reminder title.", parent=self)
            return
        try:
            due_at = datetime.strptime(self.due_var.get().strip(), DISPLAY_DATETIME_FORMAT)
            interval = int(self.interval_var.get()) if self.recurrence_var.get() == "interval" else 60
            if interval < 1:
                raise ValueError("Interval must be at least one minute.")
            recurrence = Recurrence(self.recurrence_var.get())
            priority = Priority(self.priority_var.get())
        except ValueError as exc:
            messagebox.showerror(
                APP_NAME,
                f"Invalid due date or interval: {exc}",
                parent=self,
            )
            return

        self.result = Reminder(
            title=title,
            due_at=due_at,
            notes=self.notes_text.get("1.0", tk.END).strip(),
            priority=priority,
            recurrence=recurrence,
            interval_minutes=interval,
        )
        self.destroy()


def main() -> None:
    """Start the Nezapomen desktop application."""
    app = ReminderApp()
    app.mainloop()
