"""Windows toast notifications and sound alert dispatcher."""

from __future__ import annotations

import base64
import logging
import subprocess
import sys
import xml.sax.saxutils as saxutils
from pathlib import Path
from typing import Callable, Optional

from .assets import ensure_sounds
from .models import AppSettings, Priority, Reminder

logger = logging.getLogger(__name__)

# Built-in Windows PowerShell AppUserModelID works on Windows 10/11 without Start Menu registration.
WINDOWS_POWERSHELL_AUMID = (
    r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
)


def build_toast_powershell_script(
    title: str,
    body: str,
    attribution: str = "Nezapomen",
    aumid: str = WINDOWS_POWERSHELL_AUMID,
) -> str:
    """Build a self-contained PowerShell script that displays a Windows 10/11 Toast."""
    safe_title = saxutils.escape(title.strip() or "Reminder")
    safe_body = saxutils.escape(body.strip())
    safe_attr = saxutils.escape(attribution.strip())
    safe_aumid = aumid.replace("'", "''")

    xml_text = (
        "<toast scenario='reminder'>"
        "<visual><binding template='ToastGeneric'>"
        f"<text>{safe_title}</text>"
        f"<text>{safe_body}</text>"
        f"<text placement='attribution'>{safe_attr}</text>"
        "</binding></visual>"
        "<audio silent='true'/>"
        "</toast>"
    )
    b64_xml = base64.b64encode(xml_text.encode("utf-8")).decode("ascii")

    return (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null; "
        f"$xmlStr = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{b64_xml}')); "
        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
        "$xml.LoadXml($xmlStr); "
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{safe_aumid}').Show($toast);"
    )


class WindowsNotifier:
    """Dispatches Windows toast notifications, sound chimes, and tray balloon fallbacks."""

    def __init__(
        self,
        assets_dir: Optional[Path] = None,
        balloon_fallback: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self._normal_wav, self._urgent_wav = ensure_sounds(assets_dir)
        self._balloon_fallback = balloon_fallback

    def set_balloon_fallback(self, callback: Optional[Callable[[str, str], None]]) -> None:
        """Register or update a system tray balloon fallback callback."""
        self._balloon_fallback = callback

    def play_sound(self, priority: Priority = Priority.NORMAL) -> bool:
        """Play the notification chime asynchronously on Windows."""
        if sys.platform != "win32":
            return False
        try:
            import winsound

            wav_path = self._urgent_wav if priority == Priority.URGENT else self._normal_wav
            if wav_path.exists():
                winsound.PlaySound(
                    str(wav_path),
                    winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
                )
            else:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            return True
        except Exception:
            logger.exception("Failed to play reminder sound")
            return False

    def show_toast(self, title: str, body: str, attribution: str = "Nezapomen") -> bool:
        """Display a Windows 10/11 desktop toast notification.

        Falls back to the tray balloon callback if WinRT toast dispatch fails.
        """
        if sys.platform != "win32":
            return False

        script = build_toast_powershell_script(title=title, body=body, attribution=attribution)
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-EncodedCommand",
                    encoded,
                ],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=creation_flags,
            )
            if proc.returncode == 0:
                return True
            logger.warning("WinRT toast returned %s: %s", proc.returncode, proc.stderr.strip())
        except Exception:
            logger.exception("WinRT toast dispatch failed")

        if self._balloon_fallback is not None:
            try:
                self._balloon_fallback(title, body)
                return True
            except Exception:
                logger.exception("Balloon fallback failed")
        return False

    def notify_reminder(self, reminder: Reminder, settings: AppSettings) -> None:
        """Send toast and/or sound alert for a due reminder according to settings."""
        if settings.dnd_enabled:
            return

        prefix = "[URGENT] " if reminder.priority == Priority.URGENT else ""
        title = f"{prefix}{reminder.title}"
        due_str = reminder.due_at.strftime("%H:%M · %Y-%m-%d")
        body_parts = [f"Due {due_str}"]
        if reminder.notes:
            body_parts.append(reminder.notes)
        body = "\n".join(body_parts)

        if settings.sound_enabled and reminder.sound_enabled:
            self.play_sound(reminder.priority)

        if settings.toast_enabled:
            self.show_toast(title=title, body=body, attribution=f"Nezapomen · {reminder.recurrence_label()}")
