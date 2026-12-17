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
COLORS = {
    "background": "#0D1420",
    "surface": "#151F2D",
    "surface_alt": "#1C293A",
    "input": "#101925",
    "border": "#2A394D",
    "text": "#EAF0F8",
    "muted": "#97A7BA",
    "accent": "#83B5FF",
    "accent_hover": "#A0C6FF",
    "accent_dark": "#213B5C",
    "danger": "#F18B8B",
    "danger_bg": "#38252D",
    "success": "#6CD6AA",
}


class ReminderApp(tk.Tk):
    """Main reminder window and application lifecycle."""

    def __init__(self) -> None:
        super().__init__()
        self.title(APP_NAME)
        self.geometry("980x700")
        self.minsize(760, 560)

        self.storage = ReminderStorage()
        self.settings: AppSettings = self.storage.load_settings()
        self.notifier = WindowsNotifier(balloon_fallback=self._show_notification_fallback)
        self.scheduler = ReminderScheduler(self.storage, self._on_due)
        self._ui_events: Queue[tuple[str, str, str]] = Queue()

        self.filter_var = tk.StringVar(value="All")
        self.search_var = tk.StringVar()
        self.pending_count_var = tk.StringVar(value="0")
        self.overdue_count_var = tk.StringVar(value="0")
        self.visible_count_var = tk.StringVar(value="0")

        self._build_window()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.refresh()
        self.after(100, self._process_ui_events)
        self.scheduler.start()

    def _build_window(self) -> None:
        self.configure(background=COLORS["background"])
        self._configure_styles()
        container = ttk.Frame(self, style="App.TFrame", padding=(28, 24, 28, 24))
        container.pack(fill=tk.BOTH, expand=True)

        header = ttk.Frame(container, style="App.TFrame")
        header.pack(fill=tk.X, pady=(0, 22))
        brand = tk.Canvas(
            header,
            width=46,
            height=46,
            background=COLORS["background"],
            highlightthickness=0,
        )
        brand.create_oval(2, 2, 44, 44, fill=COLORS["accent_dark"], outline="")
        brand.create_text(
            23,
            23,
            text="N",
            fill=COLORS["accent"],
            font=("Segoe UI", 18, "bold"),
        )
        brand.pack(side=tk.LEFT, padx=(0, 12))

        title_block = ttk.Frame(header, style="App.TFrame")
        title_block.pack(side=tk.LEFT, anchor=tk.CENTER)
        ttk.Label(title_block, text=APP_NAME, style="AppTitle.TLabel").pack(anchor=tk.W)
        ttk.Label(
            title_block,
            text="A little more focus for your day.",
            style="AppSubtitle.TLabel",
        ).pack(anchor=tk.W, pady=(2, 0))
        ttk.Label(
            header,
            text=datetime.now().strftime("%A, %B %d"),
            style="Date.TLabel",
        ).pack(side=tk.RIGHT, padx=(12, 16))
        ttk.Button(
            header,
            text="+  New reminder",
            style="Primary.TButton",
            command=self._new_reminder,
        ).pack(side=tk.RIGHT)

        cards = ttk.Frame(container, style="App.TFrame")
        cards.pack(fill=tk.X, pady=(0, 18))
        for column in range(3):
            cards.columnconfigure(column, weight=1, uniform="stats")
        self._stat_card(cards, 0, "PENDING", self.pending_count_var, COLORS["accent"])
        self._stat_card(cards, 1, "OVERDUE", self.overdue_count_var, COLORS["danger"])
        self._stat_card(cards, 2, "IN THIS VIEW", self.visible_count_var, COLORS["success"])

        panel = ttk.Frame(container, style="Panel.TFrame", padding=18)
        panel.pack(fill=tk.BOTH, expand=True)
        panel_header = ttk.Frame(panel, style="Panel.TFrame")
        panel_header.pack(fill=tk.X, pady=(0, 14))
        panel_title = ttk.Frame(panel_header, style="Panel.TFrame")
        panel_title.pack(side=tk.LEFT)
        ttk.Label(panel_title, text="Your reminders", style="PanelTitle.TLabel").pack(anchor=tk.W)
        ttk.Label(
            panel_title,
            text="Select a reminder to complete, snooze, or remove it.",
            style="PanelSubtitle.TLabel",
        ).pack(anchor=tk.W, pady=(3, 0))

        actions = ttk.Frame(panel_header, style="Panel.TFrame")
        actions.pack(side=tk.RIGHT, anchor=tk.CENTER)
        ttk.Button(
            actions,
            text="Complete",
            style="Success.TButton",
            command=self._complete_reminder,
        ).pack(side=tk.LEFT)
        ttk.Button(
            actions,
            text="Snooze",
            style="Secondary.TButton",
            command=self._snooze_reminder,
        ).pack(side=tk.LEFT, padx=(7, 0))
        ttk.Button(
            actions,
            text="Delete",
            style="Danger.TButton",
            command=self._delete_reminder,
        ).pack(side=tk.LEFT, padx=(7, 0))

        controls = ttk.Frame(panel, style="Panel.TFrame")
        controls.pack(fill=tk.X, pady=(0, 12))
        ttk.Label(controls, text="FILTER", style="ControlLabel.TLabel").pack(
            side=tk.LEFT, padx=(0, 8)
        )
        filter_box = ttk.Combobox(
            controls,
            textvariable=self.filter_var,
            values=("All", "Pending", "Upcoming", "Overdue", "Completed"),
            state="readonly",
            width=13,
            style="Filter.TCombobox",
        )
        filter_box.pack(side=tk.LEFT)
        filter_box.bind("<<ComboboxSelected>>", self.refresh)

        ttk.Label(controls, text="SEARCH", style="ControlLabel.TLabel").pack(
            side=tk.LEFT, padx=(18, 8)
        )
        search_entry = ttk.Entry(
            controls,
            textvariable=self.search_var,
            style="Field.TEntry",
        )
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.search_var.trace_add("write", self.refresh)

        table_frame = ttk.Frame(panel, style="Panel.TFrame")
        table_frame.pack(fill=tk.BOTH, expand=True)
        columns = ("due", "title", "priority", "recurrence", "status")
        self.table = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            selectmode="browse",
            style="Reminder.Treeview",
        )
        self.table.heading("due", text="Due")
        self.table.heading("title", text="Reminder")
        self.table.heading("priority", text="Priority")
        self.table.heading("recurrence", text="Repeats")
        self.table.heading("status", text="Status")
        self.table.column("due", width=155, stretch=False, anchor=tk.W)
        self.table.column("title", width=360, anchor=tk.W)
        self.table.column("priority", width=100, stretch=False, anchor=tk.CENTER)
        self.table.column("recurrence", width=120, stretch=False, anchor=tk.CENTER)
        self.table.column("status", width=110, stretch=False, anchor=tk.CENTER)
        self.table.tag_configure("overdue", foreground=COLORS["danger"])
        self.table.tag_configure("completed", foreground=COLORS["muted"])

        scrollbar = ttk.Scrollbar(
            table_frame,
            orient=tk.VERTICAL,
            command=self.table.yview,
            style="Slim.Vertical.TScrollbar",
        )
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.table.bind("<Double-1>", lambda _event: self._complete_reminder())
        self.empty_label = ttk.Label(
            table_frame,
            text="Nothing on your list just yet.\nCreate a reminder to get started.",
            style="Empty.Panel.TLabel",
            justify=tk.CENTER,
        )
        self.empty_label.place(relx=0.5, rely=0.5, anchor=tk.CENTER)

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            ".",
            font=("Segoe UI", 10),
            background=COLORS["background"],
            foreground=COLORS["text"],
        )
        style.configure("App.TFrame", background=COLORS["background"])
        style.configure("Panel.TFrame", background=COLORS["surface"])
        style.configure("Card.TFrame", background=COLORS["surface"])
        style.configure(
            "AppTitle.TLabel",
            background=COLORS["background"],
            foreground=COLORS["text"],
            font=("Segoe UI", 22, "bold"),
        )
        style.configure(
            "AppSubtitle.TLabel",
            background=COLORS["background"],
            foreground=COLORS["muted"],
            font=("Segoe UI", 10),
        )
        style.configure(
            "Date.TLabel",
            background=COLORS["background"],
            foreground=COLORS["muted"],
            font=("Segoe UI", 10),
        )
        style.configure(
            "CardCaption.TLabel",
            background=COLORS["surface"],
            foreground=COLORS["muted"],
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "CardValue.TLabel",
            background=COLORS["surface"],
            foreground=COLORS["text"],
            font=("Segoe UI", 25, "bold"),
        )
        style.configure(
            "PanelTitle.TLabel",
            background=COLORS["surface"],
            foreground=COLORS["text"],
            font=("Segoe UI", 15, "bold"),
        )
        style.configure(
            "PanelSubtitle.TLabel",
            background=COLORS["surface"],
            foreground=COLORS["muted"],
            font=("Segoe UI", 9),
        )
        style.configure(
            "ControlLabel.TLabel",
            background=COLORS["surface"],
            foreground=COLORS["muted"],
            font=("Segoe UI", 8, "bold"),
        )
        style.configure(
            "Empty.Panel.TLabel",
            background=COLORS["surface"],
            foreground=COLORS["muted"],
            font=("Segoe UI", 11),
        )
        style.configure(
            "Primary.TButton",
            background=COLORS["accent"],
            foreground=COLORS["background"],
            padding=(14, 9),
            borderwidth=0,
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Primary.TButton",
            background=[("active", COLORS["accent_hover"]), ("pressed", COLORS["accent_hover"])],
        )
        style.configure(
            "Secondary.TButton",
            background=COLORS["surface_alt"],
            foreground=COLORS["text"],
            padding=(10, 7),
            borderwidth=0,
        )
        style.map(
            "Secondary.TButton",
            background=[("active", COLORS["border"]), ("pressed", COLORS["border"])],
        )
        style.configure(
            "Success.TButton",
            background="#1D3A35",
            foreground=COLORS["success"],
            padding=(10, 7),
            borderwidth=0,
        )
        style.map("Success.TButton", background=[("active", "#285044")])
        style.configure(
            "Danger.TButton",
            background=COLORS["danger_bg"],
            foreground=COLORS["danger"],
            padding=(10, 7),
            borderwidth=0,
        )
        style.map("Danger.TButton", background=[("active", "#51323B")])
        style.configure(
            "Field.TEntry",
            fieldbackground=COLORS["input"],
            foreground=COLORS["text"],
            insertcolor=COLORS["text"],
            padding=(9, 8),
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
        )
        style.configure(
            "Filter.TCombobox",
            fieldbackground=COLORS["input"],
            background=COLORS["input"],
            foreground=COLORS["text"],
            arrowcolor=COLORS["muted"],
            padding=(7, 5),
            bordercolor=COLORS["border"],
        )
        style.map(
            "Filter.TCombobox",
            fieldbackground=[("readonly", COLORS["input"])],
            foreground=[("readonly", COLORS["text"])],
            selectbackground=[("readonly", COLORS["input"])],
            selectforeground=[("readonly", COLORS["text"])],
        )
        style.configure(
            "Reminder.Treeview",
            background=COLORS["surface"],
            fieldbackground=COLORS["surface"],
            foreground=COLORS["text"],
            rowheight=40,
            borderwidth=0,
            font=("Segoe UI", 10),
        )
        style.configure(
            "Reminder.Treeview.Heading",
            background=COLORS["surface_alt"],
            foreground=COLORS["muted"],
            padding=(12, 11),
            borderwidth=0,
            font=("Segoe UI", 8, "bold"),
        )
        style.map(
            "Reminder.Treeview",
            background=[("selected", COLORS["accent_dark"])],
            foreground=[("selected", COLORS["text"])],
        )
        style.configure(
            "Slim.Vertical.TScrollbar",
            background=COLORS["surface_alt"],
            troughcolor=COLORS["surface"],
            bordercolor=COLORS["surface"],
            arrowcolor=COLORS["muted"],
            gripcount=0,
            width=10,
        )
        self.option_add("*TCombobox*Listbox.background", COLORS["input"])
        self.option_add("*TCombobox*Listbox.foreground", COLORS["text"])
        self.option_add("*TCombobox*Listbox.selectBackground", COLORS["accent_dark"])
        self.option_add("*TCombobox*Listbox.selectForeground", COLORS["text"])

    @staticmethod
    def _stat_card(
        parent: ttk.Frame,
        column: int,
        caption: str,
        value: tk.StringVar,
        accent: str,
    ) -> None:
        card = ttk.Frame(parent, style="Card.TFrame", padding=(16, 13))
        card.grid(row=0, column=column, sticky=tk.EW, padx=(0 if column == 0 else 8, 0))
        marker = tk.Frame(card, background=accent, width=3, height=34)
        marker.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
        details = ttk.Frame(card, style="Card.TFrame")
        details.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ttk.Label(details, text=caption, style="CardCaption.TLabel").pack(anchor=tk.W)
        ttk.Label(details, textvariable=value, style="CardValue.TLabel").pack(
            anchor=tk.W, pady=(2, 0)
        )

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
        self.pending_count_var.set(str(pending))
        self.overdue_count_var.set(str(overdue))
        self.visible_count_var.set(str(len(reminders)))
        if reminders:
            self.empty_label.place_forget()
        else:
            if self.search_var.get() or self.filter_var.get() != "All":
                self.empty_label.configure(
                    text="No reminders match this view.\nTry another filter or search."
                )
            else:
                self.empty_label.configure(
                    text="Nothing on your list just yet.\nCreate a reminder to get started."
                )
            self.empty_label.place(relx=0.5, rely=0.5, anchor=tk.CENTER)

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
        self.configure(background=COLORS["background"])
        self.transient(parent)
        self.resizable(False, False)
        self.result: Reminder | None = None

        default_due = (now_local() + timedelta(hours=1)).replace(second=0, microsecond=0)
        self.title_var = tk.StringVar()
        self.due_var = tk.StringVar(value=default_due.strftime(DISPLAY_DATETIME_FORMAT))
        self.priority_var = tk.StringVar(value=Priority.NORMAL.value)
        self.recurrence_var = tk.StringVar(value=Recurrence.NONE.value)
        self.interval_var = tk.StringVar(value="60")

        form = ttk.Frame(self, padding=20, style="App.TFrame")
        form.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            form,
            text="Add a few details and we’ll keep it on your radar.",
            style="AppSubtitle.TLabel",
        ).grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 12))
        ttk.Label(form, text="Title").grid(row=1, column=0, sticky=tk.W, pady=6)
        title_entry = ttk.Entry(form, textvariable=self.title_var, width=42, style="Field.TEntry")
        title_entry.grid(row=1, column=1, sticky=tk.EW, pady=6)
        ttk.Label(form, text="Due (YYYY-MM-DD HH:MM)").grid(
            row=2, column=0, sticky=tk.W, pady=6
        )
        ttk.Entry(form, textvariable=self.due_var, style="Field.TEntry").grid(
            row=2, column=1, sticky=tk.EW, pady=6
        )
        ttk.Label(form, text="Priority").grid(row=3, column=0, sticky=tk.W, pady=6)
        ttk.Combobox(
            form,
            textvariable=self.priority_var,
            values=tuple(priority.value for priority in Priority),
            state="readonly",
            style="Filter.TCombobox",
        ).grid(row=3, column=1, sticky=tk.EW, pady=6)
        ttk.Label(form, text="Repeat").grid(row=4, column=0, sticky=tk.W, pady=6)
        recurrence_box = ttk.Combobox(
            form,
            textvariable=self.recurrence_var,
            values=tuple(recurrence.value for recurrence in Recurrence),
            state="readonly",
            style="Filter.TCombobox",
        )
        recurrence_box.grid(row=4, column=1, sticky=tk.EW, pady=6)
        ttk.Label(form, text="Interval (minutes)").grid(row=5, column=0, sticky=tk.W, pady=6)
        interval_entry = ttk.Entry(form, textvariable=self.interval_var, style="Field.TEntry")
        interval_entry.grid(row=5, column=1, sticky=tk.EW, pady=6)
        ttk.Label(form, text="Notes").grid(row=6, column=0, sticky=tk.NW, pady=6)
        self.notes_text = tk.Text(
            form,
            width=42,
            height=5,
            wrap=tk.WORD,
            background=COLORS["input"],
            foreground=COLORS["text"],
            insertbackground=COLORS["text"],
            selectbackground=COLORS["accent_dark"],
            relief=tk.FLAT,
            padx=10,
            pady=8,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
        )
        self.notes_text.grid(row=6, column=1, sticky=tk.EW, pady=6)

        buttons = ttk.Frame(form)
        buttons.grid(row=7, column=0, columnspan=2, sticky=tk.E, pady=(12, 0))
        ttk.Button(
            buttons,
            text="Cancel",
            style="Secondary.TButton",
            command=self.destroy,
        ).pack(side=tk.RIGHT)
        ttk.Button(
            buttons,
            text="Save reminder",
            style="Primary.TButton",
            command=self._save,
        ).pack(side=tk.RIGHT, padx=(0, 8))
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
