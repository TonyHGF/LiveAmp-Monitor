"""Check the cap file and the settings against the 10-10 table and the live stream.

A failed check is a configuration error: the configuration contradicts the
facts and will not fix itself, so no data may be processed. Each problem is written
for the experimenter: what was found, what was expected, the likely cause and the fix.
Stateless; called at start-up by the run scripts and when a stream is found by
`online.lsl.eeg_input.open_eeg`.
"""

from collections import Counter
from dataclasses import dataclass

from tools.ten_ten import ALL_NAMES, head_position

# Largest difference between a position in the cap file and `ten_ten.head_position`.
# The picker writes positions rounded to 3 decimals, as `head_position` returns them.
POSITION_TOLERANCE = 1e-3
MAX_LISTED = 8  # labels named in one message; the rest are counted


@dataclass(frozen=True)
class ConfigProblem:
    """One configuration error, in words for the experimenter.

    Attributes:
        found: What the configuration or stream has.
        expected: What it should have.
        cause: The most likely reason.
        fix: What to change, and where.
    """

    found: str
    expected: str
    cause: str
    fix: str

    def lines(self):
        """Return the problem as log lines, the first one naming it an error."""
        return [
            f"Configuration error: {self.found}",
            f"  Expected: {self.expected}",
            f"  Likely cause: {self.cause}",
            f"  Fix: {self.fix}",
        ]


@dataclass(frozen=True)
class CapConfig:
    """The cap file and how to name it in messages to the experimenter.

    Attributes:
        cap: Parsed cap file (`stream_name`, `electrodes`, optional `ignored`).
        file: How messages name the cap file, e.g. `montage.yaml`.
        picker: How messages name the electrode picker, e.g. `LiveAmp-Monitor.exe`.
        problems: Configuration errors found at start-up by `tools.cap_check`. While
            any exists nothing connects to the stream; fixing them needs a restart.
    """

    cap: dict
    file: str
    picker: str
    problems: tuple[ConfigProblem, ...] = ()


class CapMismatch(ValueError):
    """The stream does not match the cap file. `problems` holds `ConfigProblem`s."""

    def __init__(self, problems):
        self.problems = tuple(problems)
        super().__init__(" ".join(p.found for p in self.problems))


def check_cap(cap, cap_file, picker):
    """Check a parsed cap file on its own and against the 10-10 table.

    Args:
        cap: Parsed cap file: `stream_name`, `electrodes` (stream label to 10-10 name),
            optional `ignored` (stream labels) and optional `positions`.
        cap_file: How to name the cap file in messages, e.g. `montage.yaml`.
        picker: How to name the electrode picker in messages, e.g. `LiveAmp-Monitor.exe`.

    Returns:
        `ConfigProblem`s, empty if the cap file is usable.
    """
    rewrite = f"run {picker} and save, or correct {cap_file} by hand."
    if not isinstance(cap.get("stream_name"), str) or not cap["stream_name"].strip():
        return [
            ConfigProblem(
                f"{cap_file} has no stream name.",
                "`stream_name` set to the exact name of the LiveAmp LSL stream.",
                "the cap file was never saved by the picker, or was edited.",
                rewrite,
            )
        ]
    electrodes = cap.get("electrodes") or {}
    if not isinstance(electrodes, dict) or not electrodes:
        return [
            ConfigProblem(
                f"{cap_file} lists no electrodes.",
                "`electrodes`: one line per amplifier input, stream label to 10-10 name.",
                "the cap file was never saved by the picker, or was edited.",
                rewrite,
            )
        ]
    names = list(electrodes.values())
    if unknown := _unknown_names(names, cap_file, rewrite):
        return unknown  # positions of a misspelled name would only repeat the error
    return [
        *_repeated_names(names, cap_file, rewrite),
        *_ignored_overlap(electrodes, cap.get("ignored") or [], cap_file),
        *_wrong_positions(names, cap.get("positions"), cap_file, rewrite),
    ]


def check_references(cap_names, references, cap_file, picker):
    """Check that every electrode named in the settings is on the cap.

    Args:
        cap_names: The cap's 10-10 names.
        references: Where a setting lives (e.g. `session.yaml display.power_panels`)
            to the electrode names it uses.
        cap_file: How to name the cap file in messages.
        picker: How to name the electrode picker in messages.

    Returns:
        One `ConfigProblem` per setting that names electrodes not on the cap.
    """
    problems = []
    for setting, names in references.items():
        if missing := [name for name in names if name not in cap_names]:
            problems.append(
                ConfigProblem(
                    f"{setting} uses {_listed(missing)}, which the cap does not have.",
                    f"only electrodes of {cap_file}: {_listed(cap_names)}.",
                    "the cap layout changed and the setting still names the old one.",
                    f"change {setting} to electrodes of the cap, or pick the cap "
                    f"you are wearing with {picker}.",
                )
            )
    return problems


def check_stream_labels(
    stream_name, stream_labels, electrodes, ignored, cap_file, picker
):
    """Check that the stream's channels are exactly the cap's electrodes plus `ignored`.

    Args:
        stream_name: Name of the stream, for messages.
        stream_labels: Channel labels the stream reports, in stream order.
        electrodes: Stream label to 10-10 name, from the cap file.
        ignored: Stream labels that are not electrodes, from the cap file.
        cap_file: How to name the cap file in messages.
        picker: How to name the electrode picker in messages.

    Returns:
        `ConfigProblem`s, empty if every label is accounted for and none is missing.
    """
    labels = list(stream_labels)
    expected = list(electrodes) + list(ignored)
    count = f"{len(electrodes)} electrodes and {len(ignored)} ignored channels"
    problems = []
    if any(not isinstance(label, str) or not label.strip() for label in labels):
        return [
            ConfigProblem(
                f"stream {stream_name!r} has an unlabeled channel.",
                "a unique label for each input, including ignored channels.",
                "the connector did not publish a complete label list.",
                "set the channel labels in the connector and restart the stream.",
            )
        ]
    # Looking up a duplicated label by index would silently select the first column.
    duplicates = [label for label, n in Counter(labels).items() if n > 1]
    if duplicates:
        return [
            ConfigProblem(
                f"stream {stream_name!r} has duplicate labels: {_listed(duplicates)}.",
                "one distinct label for each channel.",
                "two or more channels share a label in the connector.",
                "assign unique labels in the connector and restart the stream.",
            )
        ]
    if missing := [label for label in expected if label not in labels]:
        problems.append(
            ConfigProblem(
                f"stream {stream_name!r} has no channels {_listed(missing)}; "
                f"it has {len(labels)} channels: {_listed(labels)}.",
                f"every label of {cap_file} ({count}).",
                "the cap file was made for another cap or amplifier setting, or the "
                "LiveAmp software sends fewer channels than the cap has.",
                f"check the channel setting in the LiveAmp software, or pick the cap "
                f"you are wearing with {picker} and restart.",
            )
        )
    if extra := [label for label in labels if label not in expected]:
        problems.append(
            ConfigProblem(
                f"stream {stream_name!r} has channels the cap file does not list: "
                f"{_listed(extra)}.",
                f"exactly the labels of {cap_file} ({count}); none is dropped silently.",
                "a cap with more electrodes than the cap file (e.g. a 32-channel cap "
                "with a 16-channel cap file), or extra non-EEG channels.",
                f"pick the cap you are wearing with {picker}, or list the labels that "
                f"are not electrodes under `ignored:` in {cap_file}.",
            )
        )
    return problems


def _unknown_names(names, cap_file, rewrite):
    """One problem per name that is not a 10-10 name, suggesting the right spelling."""
    problems = []
    spelling = {name.casefold(): name for name in ALL_NAMES}
    for name in names:
        if name in ALL_NAMES:
            continue
        suggestion = spelling.get(str(name).casefold())
        problems.append(
            ConfigProblem(
                f"{cap_file} names an electrode {name!r}, which is not a 10-10 name"
                + (f" (did you mean {suggestion!r}?)." if suggestion else "."),
                "10-10 names as the picker writes them, such as Fpz, FC3, Cz.",
                "a typing or capitalization error, or a name from another system.",
                rewrite,
            )
        )
    return problems


def _repeated_names(names, cap_file, rewrite):
    """A problem if one electrode is assigned to more than one input."""
    if repeated := sorted({name for name in names if names.count(name) > 1}):
        return [
            ConfigProblem(
                f"{cap_file} assigns {_listed(repeated)} to more than one input.",
                "each electrode on one amplifier input only.",
                "the cap file was edited by hand.",
                rewrite,
            )
        ]
    return []


def _ignored_overlap(electrodes, ignored, cap_file):
    """A problem if a label is both an electrode and ignored."""
    if both := [label for label in ignored if label in electrodes]:
        return [
            ConfigProblem(
                f"{cap_file} lists {_listed(both)} both as electrodes and as ignored.",
                "each stream label either under `electrodes` or under `ignored`.",
                "the cap file was edited by hand.",
                f"remove the label from one of the two lists in {cap_file}.",
            )
        ]
    return []


def _wrong_positions(names, positions, cap_file, rewrite):
    """A problem if the file's positions disagree with `ten_ten.head_position`."""
    if positions is None:
        return []
    known = [name for name in names if name in ALL_NAMES]
    wrong = [
        name
        for name in known
        if name not in positions
        or max(abs(a - b) for a, b in zip(positions[name], head_position(name)))
        > POSITION_TOLERANCE
    ]
    extra = [name for name in positions if name not in names]
    if wrong or extra:
        return [
            ConfigProblem(
                f"{cap_file} has positions that do not match its electrodes: "
                f"{_listed(wrong + extra)}.",
                "the positions the picker writes from the 10-10 table.",
                "the electrodes or positions were edited by hand.",
                rewrite,
            )
        ]
    return []


def _listed(items):
    """Name at most `MAX_LISTED` items, then count the rest."""
    items = [str(item) for item in items]
    shown = ", ".join(items[:MAX_LISTED])
    rest = len(items) - MAX_LISTED
    return f"{shown} and {rest} more" if rest > 0 else shown
