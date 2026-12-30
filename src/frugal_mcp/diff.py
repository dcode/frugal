"""Condenses a diff to the files it changes and as many of the changed lines as fit.

The counts cover the whole diff, and every file says where it is and what was left out, so the
agent can read the rest by line number.
"""

import re
from collections import Counter
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from itertools import zip_longest

from frugal_mcp.budget import clip, estimate_tokens
from frugal_mcp.files import to_lines, without_colors

LINE_WIDTH = 140

# More lines than this that belong to no file: a log that happens to contain a diff.
MAX_OTHER_TEXT = 20

# Files whose content is only shown when there is room for everything else.
LAST_RANK = 3

# How many lines of each change to show, in rounds, while the budget lasts. Seeing something of
# every change beats seeing all of the first one.
_ROUNDS = (4, 12, 40, 1_000_000)

# Lines that name something: Python, Go, Rust, TypeScript, Terraform, Ansible, shell, Markdown.
_DEFINITION = re.compile(
    r"\s*(?:(?:export|default|pub|public|private|protected|static|async|abstract) )*"
    r"(?:(?:def|class|func|fn|function|interface|type|struct|enum|trait|impl) +[\w(]"
    r"|(?:resource|data|module|variable|output|provider|ephemeral|action) +\".*\{"
    r"|(?:locals|moved|import|removed|terraform) *\{$|- name: |\w+\(\) *\{|#{2,4} \w)"
)

_COMMIT = re.compile(r"(?:commit |From )?([0-9a-f]{7,64})\b ?(.*)")
_START = re.compile(rf"diff -|Index: |--- |{_COMMIT.pattern}")
_GIT_FILE = re.compile(r"diff --(git|cc|combined) (.+)")
_HUNK = re.compile(r"(@@+) ((?:-\d+(?:,\d+)? )+)\+(\d+)(?:,(\d+))? \1 ?(.*)")
_DETAIL = re.compile(
    r"(?P<state>new|deleted) file mode|(?:rename|copy) from (?P<was>.+)"
    r"|(?:rename|copy) to (?P<name>.+)|new mode (?P<mode>\d+)|Binary files |GIT binary patch"
)
_DATE = re.compile(r"(?:Author)?Date: +(.+)")
_ISO_DATE = re.compile(r"\d{4}-\d\d-\d\d")
# How git writes dates in its log and in mailed patches.
_DATE_FORMATS = ("%a %b %d %H:%M:%S %Y %z", "%a, %d %b %Y %H:%M:%S %z")
_BINARY_DATA = re.compile(r"\S*|(?:literal|delta) \d+")
_SUBJECT = re.compile(r"(?: {4}|Subject: (?:\[PATCH[^]]*\] )?)(\S.*)")
# Lines around the hunks that say nothing more, such as the signature under a mailed patch.
_NOISE = re.compile(
    r"\s*$|index |old mode |(?:dis)?similarity index |diff -|Index: |=+$|\\ |-- $"
    r"|\d+\.\d+\.\d[\w.]*$"
)
_QUOTED = re.compile(r'"(.*)"')
# a/ and b/ by default; the others with git's setting diff.mnemonicPrefix.
_PREFIX = re.compile(r"[abciow12]/")

_UNIMPORTANT = re.compile(
    r"[.-]lock(?:\.\w+)?$|(?:^|/)go\.sum$|\.min\.\w+$|\.(?:svg|map|snap)$", re.IGNORECASE
)
_DOCS = re.compile(r"\.(?:md|rst|adoc)$|(?:^|/)docs?/", re.IGNORECASE)
# Tests, examples, pinned requirements, and the settings of tools, whose names start with a dot.
_SUPPORT = re.compile(
    r"(?:^|/)(?:\.|test_|(?:tests?|__tests__|spec|molecule|examples?)/)"
    r"|[._](?:test|spec)\.\w+$|\.txt$"
)


class _UnreadableError(Exception):
    """A hunk holds something else than its heading says, as with ``git diff --word-diff``."""


@dataclass(slots=True)
class _Change:
    """Changed lines that follow each other."""

    line: int
    """Where the change is in the new version of the file."""
    context: str
    """The function or section, as printed by the tool that made the diff."""
    lines: list[str] = field(default_factory=list)
    marks: int = 1
    """How many columns of + and - there are: one, or one for each parent of a merge."""
    order: list[int] = field(default_factory=list)
    """Indexes of the lines, the most telling ones first."""
    weight: int = 0
    shown: int = 0
    """How many lines to show, from the start of ``order``."""
    times: int = 1
    """How often this same change was made."""
    copies: list[_File] = field(default_factory=list)
    """The other files that have this same change."""

    def is_removal(self, index: int) -> bool:
        return "-" in self.lines[index][: self.marks]

    def key(self) -> tuple[str, ...]:
        """Identify the change, no matter how deep it is indented."""
        return tuple(line[: self.marks] + line[self.marks :].strip() for line in self.lines)

    def is_layout(self) -> bool:
        """Tell whether only spaces and line breaks differ."""
        sides: tuple[list[str], list[str]] = ([], [])
        for index in range(len(self.lines)):
            sides[self.is_removal(index)].append(self.essence(index))
        return "".join(sides[0]) == "".join(sides[1])

    def essence(self, index: int) -> str:
        """Return a line without its signs and spaces."""
        return "".join(self.lines[index][self.marks :].split())

    def rank_lines(self) -> None:
        """Decide in which order lines are chosen, and how much there is to learn from them.

        Definitions sum up a long change best. Brackets, and lines that were only realigned or
        moved, say the least.
        """
        sides: tuple[set[str], set[str]] = (set(), set())
        for index in range(len(self.lines)):
            sides[self.is_removal(index)].add(self.essence(index))
        in_both = sides[0] & sides[1]
        tiers: list[tuple[list[int], list[int]]] = [([], []), ([], []), ([], [])]
        for index, line in enumerate(self.lines):
            essence = self.essence(index)
            is_dull = essence in in_both or not any(map(str.isalnum, essence))
            tier = 2 if is_dull else 0 if _DEFINITION.match(line, self.marks) else 1
            tiers[tier][self.is_removal(index)].append(index)
            self.weight += 0 if is_dull else 1 if self.is_removal(index) else 2
        # New and old in turn, so that the first few lines show both.
        self.order = [
            i
            for added, removed in tiers
            for pair in zip_longest(added, removed)
            for i in pair
            if i is not None
        ]

    def heading(self) -> str:
        parts = [f"@@ {self.line}", clip(self.context, 80)]
        if self.times > 1:
            names = sorted({file.name for file in self.copies})
            parts.append(f"[x{self.times}{', also in ' if names else ''}{_first_few(names)}]")
        return " ".join(filter(None, parts))

    def render(self) -> Iterator[str]:
        yield self.heading()
        chosen = sorted(self.order[: self.shown])
        for index in chosen:
            yield clip(self.lines[index], LINE_WIDTH)
        if left := len(self.lines) - self.shown:
            is_start = chosen[-1] == len(chosen) - 1
            yield f"… {left} more lines{'' if is_start else ' around these'}"


@dataclass(slots=True)
class _File:
    """What a diff says about one file."""

    name: str
    first: int
    last: int
    commit: _Commit | None = None
    notes: list[str] = field(default_factory=list)
    added: int = 0
    removed: int = 0
    changes: list[_Change] = field(default_factory=list)
    repeated: list[_Change] = field(default_factory=list)
    """Changes that are here too, and are shown at another file."""
    layout_only: int = 0

    def rank(self) -> int:
        """Order files by how much their content says about the change; 0 says the most."""
        if "deleted" in self.notes or _UNIMPORTANT.search(self.name):
            return LAST_RANK
        return 2 if _DOCS.search(self.name) else 1 if _SUPPORT.search(self.name) else 0

    def importance(self) -> tuple[int, int]:
        """Sort key: the most telling files first, and of those the most changed."""
        return self.rank(), -_size(self)

    def heading(self) -> str:
        parts = [f"+{self.added} -{self.removed}"] if self.added or self.removed else []
        parts += self.notes
        if self.layout_only:
            parts.append(f"{self.layout_only} changes of only whitespace")
        if elsewhere := sum(1 for change in self.repeated if change.shown):
            parts.append(f"{elsewhere} changes shown at another file")
        hidden = [change for change in self.changes + self.repeated if not change.shown]
        if hidden:
            parts.append(f"{len(hidden)} changes not shown")
        return f"{self.name} {', '.join(parts)} [{self.first}-{self.last}]"


@dataclass(slots=True)
class _Commit:
    """A commit in the output of ``git log -p`` or ``git show``."""

    id: str
    first: int
    last: int = 0
    date: str = ""
    subject: str = ""
    files: list[_File] = field(default_factory=list)

    def heading(self, named: int = 0) -> str:
        """Name the commit and say how much it changes.

        Args:
            named: How many of its files are listed below.
        """
        what = f"{len(self.files)} files, {_counts(self.files)}" if self.files else "no diff"
        if named < len(self.files):
            what += f", {len(self.files) - named} not named"
        name = " ".join(filter(None, [self.id, self.date, clip(self.subject, 100)]))
        return f"commit {name} ({what}) [{self.first}-{self.last}]"


@dataclass(slots=True)
class _Diff:
    """A diff, or several from different commits."""

    lines: list[str]
    files: list[_File] = field(default_factory=list)
    commits: list[_Commit] = field(default_factory=list)
    other: list[int] = field(default_factory=list)
    """Lines that are no part of a diff."""
    warnings: list[int] = field(default_factory=list)


def condense_diff(text: str, max_tokens: int) -> str | None:
    """Pick the parts of a diff that say the most about the change.

    Args:
        text: Output of ``git diff``, ``git show``, ``git log -p``, ``diff -u`` or the like.
        max_tokens: Budget for the output.

    Returns:
        A line of totals, then each file with its changes; None if the text is not a diff, or
        one in a form that cannot be read with certainty.
    """
    try:
        diff = _parse(to_lines(without_colors(text)))
    except _UnreadableError:
        return None
    if diff is None:
        return None
    _set_apart(diff.files)
    output = list(_other_text(diff))
    budget = max_tokens - estimate_tokens("\n".join(output))
    commits, budget = _choose_commits(diff.commits, budget)
    listed = [file for file in diff.files if file.commit is None or file.commit in commits]
    files, budget = _choose_files(listed, budget)
    _choose_changes(files, budget)
    for commit in (None, *commits):
        named = [file for file in files if file.commit is commit]
        if commit:
            output.append(commit.heading(len(named)))
        for file in named:
            output.append(file.heading())
            for change in file.changes:
                output += change.render() if change.shown else ()
    if len(commits) < len(diff.commits):
        rest = diff.commits[len(commits) :]
        output.append(f"… {len(rest)} more commits [{rest[0].first}-{rest[-1].last}]")
    elif len(files) < len(diff.files) and len(commits) <= 1:
        output.append(_left_out(diff.files, files))
    return "\n".join([_totals(diff), *output])


def _totals(diff: _Diff) -> str:
    names = len({file.name for file in diff.files})
    commits = f" in {len(diff.commits)} commits" if len(diff.commits) > 1 else ""
    return (
        f"{len(diff.lines)} lines, diff of {names} files{commits}, {_counts(diff.files)} "
        "([a-b]: lines of this diff; @@ n: line of the changed file)"
    )


def _other_text(diff: _Diff) -> Iterator[str]:
    """Show what is no part of the diff, such as an error message of git."""
    if diff.warnings:
        first = diff.warnings[0]
        count = f"  [x{len(diff.warnings)}]" if len(diff.warnings) > 1 else ""
        yield f"{first + 1}: {clip(diff.lines[first], LINE_WIDTH)}{count}"
    for index in diff.other:
        yield f"{index + 1}: {clip(diff.lines[index], LINE_WIDTH)}"


def _set_apart(files: list[_File]) -> None:
    """Take out changes that need no showing: repeats, and mere layout.

    Of a repeated change, the one in the most important file stays.
    """
    seen: dict[tuple[str, ...], tuple[_File, _Change]] = {}
    for file in sorted(files, key=_File.rank):
        new = []
        for change in file.changes:
            if change.is_layout():
                file.layout_only += 1
            elif found := seen.get(change.key()):
                owner, first = found
                first.times += 1
                if owner is not file:
                    first.copies.append(file)
                    file.repeated.append(first)
            else:
                seen[change.key()] = (file, change)
                change.rank_lines()
                new.append(change)
        file.changes = new


def _choose_commits(commits: list[_Commit], budget: int) -> tuple[list[_Commit], int]:
    """Choose which commits to name: all, or the first ones, in two thirds of the budget."""
    limit = budget * 2 // 3
    spent = 0
    for index, commit in enumerate(commits):
        spent += estimate_tokens(f"{commit.heading()}\n")
        # Naming one is the least there is to say.
        if spent > limit and index:
            return commits[:index], budget - limit
    return commits, budget - spent


def _choose_files(files: list[_File], budget: int) -> tuple[list[_File], int]:
    """Choose which files to name: all of them, or the most telling in half of the budget."""
    # Until changes are chosen, headings do not say yet how many are shown at another file.
    note = ", 99 changes shown at another file"
    costs = [
        estimate_tokens(f"{file.heading()}{note if file.repeated else ''}\n") for file in files
    ]
    if sum(costs) <= budget // 2:
        return files, budget - sum(costs)
    # First the best file of each commit, then the second best of each, and so on.
    turns = _turns(files)
    ranked = sorted(range(len(files)), key=lambda i: (turns[i], files[i].importance(), i))
    chosen = set()
    spent = estimate_tokens(_left_out(files, []))
    for index in ranked:
        # Naming one is the least there is to say.
        if chosen and spent + costs[index] > budget // 2:
            break
        spent += costs[index]
        chosen.add(index)
    return [file for index, file in enumerate(files) if index in chosen], budget - spent


def _turns(files: list[_File]) -> list[int]:
    """Say for each file how many of its commit are more important; 0 for all of a plain diff."""
    if len({id(file.commit) for file in files}) == 1:
        return [0] * len(files)
    seen: Counter[int] = Counter()
    turns = [0] * len(files)
    for index in sorted(range(len(files)), key=lambda i: files[i].importance()):
        turns[index] = seen[id(files[index].commit)]
        seen[id(files[index].commit)] += 1
    return turns


def _choose_changes(files: list[_File], budget: int) -> None:
    """Choose how much of each change to show, until the budget is spent."""
    # The biggest change of each file, then the second biggest of each, and so on. Going from top
    # to bottom instead would mostly show imports, and the files that come first in the alphabet.
    # Before all that comes one change of each commit.
    ranked = [
        (turn + place > 0, file.rank(), place, -_size(file), change)
        for file, turn in zip(files, _turns(files), strict=True)
        for place, change in enumerate(sorted(file.changes, key=lambda c: -c.weight))
    ]
    ranked.sort(key=lambda item: item[:4])
    for is_last in (False, True):
        for limit in _ROUNDS:
            for _, rank, _, _, change in ranked:
                if (rank == LAST_RANK) is is_last:
                    budget = _show(change, limit, budget)


def _show(change: _Change, limit: int, budget: int) -> int:
    """Show more of a change, up to a number of lines, and return the budget that is left."""
    if change.shown >= min(limit, len(change.lines)):
        return budget
    # With the heading comes the note on how many lines are left out.
    note = f"{change.heading()}\n… 999 more lines around these\n"
    fixed = 0 if change.shown else estimate_tokens(note)
    for index in change.order[change.shown : limit]:
        cost = fixed + estimate_tokens(f"{clip(change.lines[index], LINE_WIDTH)}\n")
        if cost > budget:
            break
        budget -= cost
        fixed = 0
        change.shown += 1
    return budget


def _left_out(files: list[_File], shown: list[_File]) -> str:
    """Sum up the files that are not named."""
    names = {id(file) for file in shown}
    rest = [file for file in files if id(file) not in names]
    places = Counter(file.name.rpartition("/")[0] or "." for file in rest)
    listed = _first_few([f"{place} ({count})" for place, count in places.most_common()], 8)
    return f"… {len(rest)} more files, {_counts(rest)}, in {listed}"


def _counts(files: list[_File]) -> str:
    return f"+{sum(file.added for file in files)} -{sum(file.removed for file in files)}"


def _size(file: _File) -> int:
    return file.added + file.removed


def _first_few(names: list[str], limit: int = 3) -> str:
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more


def _parse(lines: list[str]) -> _Diff | None:
    """Read a diff, or return None if the text is something else."""
    first = next((line for line in lines if line.strip() and not _is_warning(line)), "")
    if not _START.match(first):
        return None
    diff = _Diff(lines)
    commit = None
    # Whether the lines right after "diff --git" are being read, which describe the file.
    in_header = False
    index = 0
    while index < len(lines) and len(diff.other) <= MAX_OTHER_TEXT:
        line = lines[index]
        index += 1
        if header := _GIT_FILE.fullmatch(line):
            name = _git_name(header[2]) if header[1] == "git" else _unquote(header[2])
            _add_file(diff, _File(name, index, index, commit))
            in_header = True
        elif line.startswith("--- ") and index < len(lines) and lines[index].startswith("+++ "):
            if not in_header:
                _add_file(diff, _File("", index, index, commit))
            _read_names(line[4:], lines[index][4:], diff.files[-1])
            in_header = False
            index += 1
            diff.files[-1].last = index
        elif diff.files and (hunk := _HUNK.fullmatch(line)):
            index = _read_hunk(lines, index, hunk, diff.files[-1])
            diff.files[-1].last = index
        elif in_header and (detail := _DETAIL.match(line)):
            if detail[0] == "GIT binary patch":
                while index < len(lines) and _BINARY_DATA.fullmatch(lines[index]):
                    index += 1
            _read_detail(detail, diff.files[-1])
            diff.files[-1].last = index
        elif (found := _COMMIT.fullmatch(line)) and _is_commit(lines, index):
            commit = _Commit(found[1][:10], index)
            index = _read_message(lines, index, commit)
            commit.subject = commit.subject or found[2]
            diff.commits.append(commit)
            in_header = False
        elif _is_warning(line):
            diff.warnings.append(index - 1)
        elif not _NOISE.match(line):
            diff.other.append(index - 1)
    if not diff.files or len(diff.other) > MAX_OTHER_TEXT:
        return None
    for place, commit in enumerate(diff.commits, 1):
        is_final = place == len(diff.commits)
        commit.last = len(lines) if is_final else diff.commits[place].first - 1
    return diff


def _add_file(diff: _Diff, file: _File) -> None:
    diff.files.append(file)
    if file.commit:
        file.commit.files.append(file)


def _is_warning(line: str) -> bool:
    # Git warns about each file whose line endings it would change.
    return line.startswith("warning: ")


def _is_commit(lines: list[str], index: int) -> bool:
    """Tell a commit from other text that starts with a hexadecimal number."""
    if lines[index - 1].startswith(("commit ", "From ")) or index == len(lines):
        return True
    return bool(_GIT_FILE.fullmatch(lines[index]) or _COMMIT.fullmatch(lines[index]))


def _read_message(lines: list[str], index: int, commit: _Commit) -> int:
    """Read the date and the first line of a commit's description, and return where it ends."""
    while index < len(lines) and not _GIT_FILE.fullmatch(lines[index]):
        if _COMMIT.fullmatch(lines[index]):
            break
        if not commit.date and (found := _DATE.match(lines[index])):
            commit.date = _short_date(found[1])
        elif not commit.subject and (found := _SUBJECT.match(lines[index])):
            commit.subject = found[1]
        index += 1
    return index


def _short_date(text: str) -> str:
    """Return the day as 2026-12-30, or a text such as "2 days ago" as it is."""
    if found := _ISO_DATE.match(text):
        return found[0]
    for form in _DATE_FORMATS:
        with suppress(ValueError):
            return datetime.strptime(text, form).date().isoformat()
    return clip(text, 30)


def _read_detail(detail: re.Match[str], file: _File) -> None:
    """Note what a line of a file's header says."""
    if detail["state"]:
        file.notes.append(detail["state"])
    elif detail["was"]:
        file.notes.append(f"was {_unquote(detail['was'])}")
    elif detail["name"]:
        file.name = _unquote(detail["name"])
    elif detail["mode"]:
        file.notes.append(f"mode {detail['mode']}")
    else:
        file.notes.append("binary")


def _read_names(old: str, new: str, file: _File) -> None:
    """Read the two names above the first hunk; a time may follow them after a tab."""
    names = [_unquote(name.partition("\t")[0]) for name in (old, new)]
    if file.name:
        return
    present = [name for name in names if name != "/dev/null"]
    if len(present) == 1:
        file.notes.append("new" if names[0] == "/dev/null" else "deleted")
    prefixes = {name[:2] for name in present if _PREFIX.match(name)}
    # Without prefixes, names may still start with a directory of one letter: the same in both.
    file.name = present[-1][2:] if len(prefixes) == len(present) else present[-1]


def _read_hunk(lines: list[str], index: int, hunk: re.Match[str], file: _File) -> int:
    """Read the lines of a hunk and return where it ends.

    The lengths in its heading decide that. The lines themselves cannot: a removed line that
    starts with two dashes looks like the start of the next file.

    Raises:
        _UnreadableError: The lines do not fit the heading.
    """
    marks = len(hunk[1]) - 1
    old = [int(length.partition(",")[2] or 1) for length in hunk[2].split()]
    new = int(hunk[4] or 1)
    number = int(hunk[3])
    context = hunk[5]
    change = None
    while index < len(lines) and (new > 0 or any(count > 0 for count in old)):
        line = lines[index]
        # Some tools strip the space from an unchanged empty line.
        signs = line[:marks].ljust(marks)
        if line.startswith("\\"):
            index += 1
            continue
        if signs.strip("+- "):
            raise _UnreadableError
        index += 1
        is_removal = "-" in signs
        in_old = "-" if is_removal else " "
        old = [count - (sign == in_old) for count, sign in zip(old, signs, strict=False)]
        if signs.isspace():
            change = None
        else:
            if change is None:
                change = _Change(number, context, marks=marks)
                file.changes.append(change)
                context = ""
            change.lines.append(line)
            file.removed += is_removal
            file.added += not is_removal
            if line[marks:].startswith("<<<<<<< ") and not is_removal:
                file.notes.append("merge conflict")
        new -= not is_removal
        number += not is_removal
    return index


def _git_name(names: str) -> str:
    """Take the name from ``a/name b/name``; empty if the two differ, as after a rename."""
    half = len(names) // 2
    old, new = _unquote(names[:half]), _unquote(names[half + 1 :])
    if old == new:
        return new
    return new[2:] if old[2:] == new[2:] and _PREFIX.match(old) and _PREFIX.match(new) else ""


def _unquote(name: str) -> str:
    """Decode a name that git put in quotes, with non-ASCII bytes written in octal."""
    if not (quoted := _QUOTED.fullmatch(name)):
        return name
    data = quoted[1].encode().decode("unicode_escape", "replace").encode("latin-1", "replace")
    return data.decode(errors="replace")
