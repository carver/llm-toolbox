"""The warning for a paper.typ line that isn't one whole sentence. The paper keeps one sentence per line, so a
diff or a merge goes sentence by sentence, and two people's edits to one paragraph don't conflict: a line
that holds two sentences warns, and so does a sentence wrapped across lines.

Only prose counts, read with a small scanner of Typst's markup: not a `//` or `/* */` comment, a string, raw
text in backticks, math in `$...$`, a `<label>`, a heading, or code (the arguments of `#call(...)`, and the
rest of a line after a keyword in STATEMENTS, such as `#let` or `#show`), though a `[...]` content block
inside code is prose again. The rules lean toward silence: a sentence ends at `.`, `?` or `!` before a
capital letter, unless an abbreviation, an initial or a run-in heading (`*Setup.*`) holds the period, and a
sentence runs on only from a line of prose with no end straight onto a line that starts with prose, which
for a list item is a line indented under it."""

import re
from dataclasses import dataclass

NAME = re.compile(r"[A-Za-z_][\w-]*")
FIELD = re.compile(r"\.[A-Za-z_][\w-]*")
LABEL = re.compile(r"<[\w.:-]+>")
# After `#`, these read code to the end of the line, not one call
STATEMENTS = {
    "let",
    "set",
    "show",
    "import",
    "include",
    "context",
    "if",
    "for",
    "while",
}
BREAKS = {"linebreak", "parbreak"}  # calls that end a line as `\` does
CALL = "#"  # stands in the prose for an embedded call, raw text or math
# Stands in the prose between a content block and the code around it; no whitespace, so no sentence
# breaks across it
SEAM = "\x00"
# The frames whose text is code; "[" and no frame are markup
CODE = {"(", "{", "statement"}
OPENS = {")": "(", "}": "{"}
# The end of one sentence and the start of the next
# A quoted question (`asked "Why?" Then`) often sits inside its sentence, so only a period ends one in quotes
BREAK = re.compile(r"(?:\.[)\]\"'”’*_]*|[?!][)\]*_]*)\s+(?=[(\[\"'“‘*_]*[A-Z])")
# A period that belongs to an abbreviation, an initial or an ellipsis
NOT_AN_END = re.compile(
    r"(?:\b(?:(?i:et al|fig|figs|eq|eqs|sec|sect|tab|vs|cf|viz|approx|resp|ibid)"
    r"|Dr|Mr|Mrs|Ms|Prof|St|Jr|Sr|Ch|Thm|Def|Alg|App|Vol|Ed|Eds|Dept|Univ|Ref|Refs|Inc)"
    r"|\b[A-Za-z]|\.\.)\.$"
)
SHOWN = 80  # characters of a second sentence read for the two words a warning quotes
LONGEST = (
    8  # characters NOT_AN_END reads before the period, at most, and one more for its \b
)
ITEM = re.compile(r"(?:[-+/]|\d+\.) ")  # a list item's or a term's marker
# A run-in heading, which is no sentence: `*Setup.* We train`
RUN_IN = re.compile(rf"(?:{ITEM.pattern})?([*_])[^*_]+\1")
# A sentence's end, a list's lead-in or a line break; a citation may follow the period
ENDS = re.compile(r"(?:[.?!:][)\]\"'”’*_]*(?:\s+(?:@[\w:-]+|#))*|\\)$")
STARTS = re.compile(r"[A-Za-z0-9\"'“‘(*_@]")  # what a line of prose starts with


@dataclass
class Line:
    indent: int = 0  # the spaces it starts with
    prose: str = ""  # the line's markup text, each call, raw text or math as CALL
    starts: bool = False  # its first character is prose
    ends: bool = False  # its last is prose, or closes a call set in prose


class _Scanner:
    """Reads paper.typ line by line, keeping what stays open from one line to the next."""

    def __init__(self) -> None:
        self.frames: list[str] = []  # the open brackets, and "statement"
        self.comment = False  # inside /* */
        self.math = False  # inside $...$
        self.raw = 0  # the backticks that opened a raw block still open, or 0

    def code(self) -> bool:
        return bool(self.frames) and self.frames[-1] in CODE

    def line(self, text: str) -> Line:
        line, i, seen = Line(indent=len(text) - len(text.lstrip(" "))), 0, False
        parts: list[
            str
        ] = []  # the line's prose, joined once: a string grown by the character copies itself
        while i < len(text):
            before = len(parts)
            i, prose = self._step(text, i, parts)
            if not text[i - 1 : i].isspace() or len(parts) > before:
                line.ends = prose
                if not seen:
                    line.starts, seen = prose and len(parts) > before, True
        while self.frames and self.frames[-1] == "statement":
            self.frames.pop()
        line.prose = "".join(parts)
        return line

    def _step(self, text: str, i: int, parts: list[str]) -> tuple[int, bool]:
        """Reads what starts at text[i]: the index past it, and whether it was prose."""
        char = text[i]
        if self.comment:
            end = text.find("*/", i)
            self.comment = end < 0
            return (len(text) if end < 0 else end + 2), False
        if self.raw:
            end = text.find("`" * self.raw, i)
            if end < 0:
                return len(text), False
            end, self.raw = end + self.raw, 0
            return end, True
        if self.math:
            end = i
            while end < len(text) and text[end] != "$":
                end += 2 if text[end] == "\\" else 1
            self.math = end >= len(text)
            return min(end + 1, len(text)), True
        if text.startswith("/*", i):
            self.comment = True
            return i + 2, False
        if text.startswith("//", i) and (self.code() or text[i - 1 : i] != ":"):
            return len(text), False
        if self.code():
            end = self._code(text, i)
            if char == "[":
                parts.append(SEAM)
            # The end of a call set in prose: #n("key")
            return end, char in OPENS and not self.code()
        if char == "\\":
            parts.append(text[i : i + 2])
            return i + 2, True
        if char == "`":
            ticks = len(text) - i - len(text[i:].lstrip("`"))
            parts.append(CALL)
            self.raw = ticks if ticks != 2 else 0  # `` is empty raw text
            return i + ticks, True
        if char == "$":
            parts.append(CALL)
            self.math = True
            return i + 1, True
        if char == "#" and (name := NAME.match(text, i + 1)):
            parts.append("\\" if name.group(0) in BREAKS else CALL)
            end = name.end()
            if name.group(0) in STATEMENTS:
                self.frames.append("statement")
                return end, True
            while field := FIELD.match(text, end):
                end = field.end()
            if text[end : end + 1] == "(":
                self.frames.append("(")
                end += 1
            return end, True
        if char == "#" and text[i + 1 : i + 2] in ("(", "{"):
            parts.append(CALL)
            self.frames.append(text[i + 1])
            return i + 2, True
        if char == "[":
            self.frames.append("[")
            return i + 1, False
        if char == "]" and self.frames:
            self.frames.pop()
            if self.code():
                parts.append(SEAM)
            return i + 1, not self.code()  # the end of a call set in prose: #emph[...]
        if label := LABEL.match(text, i):
            return label.end(), False
        parts.append(char)
        return i + 1, True

    def _code(self, text: str, i: int) -> int:
        """Reads the code that starts at text[i]: the index past it. Returns to markup at a `)` that closes
        a call set in prose, or at a `[`."""
        char = text[i]
        if char == '"':
            end = i + 1
            while end < len(text) and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            return min(end + 1, len(text))
        if char in "([{":
            self.frames.append(char)
        elif OPENS.get(char) == self.frames[-1]:
            self.frames.pop()
        return i + 1


def _scan(text: str) -> list[Line]:
    scanner = _Scanner()
    return [scanner.line(line) for line in text.split("\n")]


def _second_sentences(prose: str) -> list[str]:
    """The first two words of each sentence in the line after its first, each once."""
    margin = len(prose) - len(prose.lstrip())
    # Neither a list item's number (`1. Item`) nor a run-in heading is a sentence; each is read once,
    # and no slice below grows with the line, so a very long line takes no longer per sentence
    lead_ins = {
        margin + lead_in.end()
        for lead_in in (ITEM.match(prose, margin), RUN_IN.match(prose, margin))
        if lead_in
    }
    seconds = []
    for found in BREAK.finditer(prose):
        period = found.start() + 1
        abbreviated = NOT_AN_END.search(prose, max(0, period - LONGEST - 1), period)
        if abbreviated or lead_ins & {
            found.end(),
            found.start() + len(found[0].rstrip()),
        }:
            continue
        rest = prose[found.end() : found.end() + SHOWN].split(SEAM)[0]
        seconds.append(" ".join(rest.split()[:2]))
    return list(dict.fromkeys(seconds))


def _is_sentence(line: Line) -> bool:
    """Whether the line holds a sentence's words, as a heading or a lone call doesn't."""
    prose = line.prose.strip()
    return bool(re.search("[A-Za-z]", prose)) and not prose.startswith("=")


def _runs_on(line: Line, following: Line) -> bool:
    """Whether the line's sentence goes on in the line after it."""
    if not (_is_sentence(line) and _is_sentence(following)):
        return False
    prose, after = line.prose.strip(), following.prose.lstrip()
    # A line that starts with a call is taken for a heading or a block of its own: #unnumbered[Title]
    worded = line.starts and bool(STARTS.match(prose) or ITEM.match(prose))
    open_ended = line.ends and not ENDS.search(prose)
    # A list item goes on only in a line indented under it, and no block goes on in a line indented less
    deep_enough = (
        following.indent > line.indent
        if ITEM.match(prose)
        else following.indent >= line.indent
    )
    goes_on = following.starts and STARTS.match(after) and not ITEM.match(after)
    return worded and open_ended and deep_enough and bool(goes_on)


def sentence_lines(text: str) -> list[str]:
    """A warning for each line of paper.typ's text that holds two sentences, and for each run of lines one
    sentence is wrapped across."""
    lines = _scan(text)
    found = []
    run_start = None
    for number, line in enumerate(lines, 1):
        if _is_sentence(line):
            found += [
                f'line {number}: holds two sentences; start a new line at "{words}"'
                for words in _second_sentences(line.prose)
            ]
        runs_on = number < len(lines) and _runs_on(line, lines[number])
        if runs_on and run_start is None:
            run_start = number
        elif not runs_on and run_start is not None:
            found.append(
                f"lines {run_start}-{number}: a sentence runs across lines; keep each sentence on one line"
            )
            run_start = None
    return found
