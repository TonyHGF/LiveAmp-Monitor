"""Write the monitor's outputs log: one English line per stream event, marker or issue."""


from online.check_stream.watchdog import STALL_KEY, HealthEvent

TARGET_WIDTH = 7  # wide enough for "stream" and "marker", so messages line up
ERROR_PREFIX = "E"  # issue codes E1-E5 are errors, W1-W6 warnings


def new_log_path(folder, started):
    """Name the log file of a session after its start time.

    Args:
        folder: `pathlib.Path` of the log folder. Created if missing.
        started: `datetime` the session started.

    Returns:
        Path such as `logs/2026-12-05_10-01-12.log`.
    """
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{started:%Y-%m-%d_%H-%M-%S_%f}.log"


def format_line(when, target, text):
    """Format one log line, e.g. `10:01:23  Cz       50 Hz/EEG power ratio ...`.

    Args:
        when: `datetime` of the line, local wall-clock time (for reading the log, not
            for any computation).
        target: What the line is about: a channel name, `stream` or `marker`.
        text: The message.
    """
    return f"{when:%H:%M:%S}  {target:<{TARGET_WIDTH}}  {text}"


def health_line_parts(event: HealthEvent):
    """Split a watchdog event into a log target and message.

    Returns:
        `(target, text)`, e.g. `("Cz", "Cz line/EEG ... (W1). Seen for 6 s.")` for a
        started issue or `("C4", "Back to normal after 17 s.")` for a resolved one.
    """
    target = event.key.split(":", 1)[1] if ":" in event.key else "stream"
    if event.key == STALL_KEY:
        if event.status == "started":
            return target, event.message
        return target, f"EEG samples arriving again after {event.duration_s:.0f} s."
    if event.status == "started":
        return target, f"{event.message} Seen for {event.duration_s:.0f} s."
    return target, f"Back to normal after {event.duration_s:.0f} s ({event.key})."


def severity(key):
    """Return `"error"` for E-codes and `"warning"` for W-codes, given `code:target`."""
    return "error" if key.startswith(ERROR_PREFIX) else "warning"


def append_lines(path, lines):
    """Append lines to the log file right away, so a crash loses nothing logged."""
    with path.open("a", encoding="utf-8") as file:
        file.writelines(line + "\n" for line in lines)
