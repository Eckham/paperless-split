"""AI sort: puts the pages of a batch into reading order by their content and turns them upright.

Three steps. First the AI reads a profile per page from the image (in windows, like the AI split): orientation,
sender, date, identifiers, page label, beginning and end of the text. Pages that are not upright are read once
more, rotated. Then the service reverses, without AI, the sections that recognisably lie backward according to
the profiles (bundle put into the feeder the wrong way round: last sheet first, back side in front). Finally one
request, with only the text of all profiles, determines the order in detail.

The control flow is separate from the API (ReadFn, ArrangeFn), so it can be tested without a network; the
requests go through a provider (app/llm). Positions are 0-based, page numbers towards the AI are always
position + 1.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Hashable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel

from ..llm.base import AiError, Provider, ResponseTruncated, TextPart, Usage
from ..messages import DEFAULT, M, Text
from .ai_texts import ai_text
from .splitter import page_images

TopEdge = Literal["top", "right", "bottom", "left"]
Role = Literal["first_page", "continuation", "back_side", "attachment", "unclear"]

# Clockwise rotation that turns a page upright, depending on where its top edge lies in the image
ROTATION: dict[str, int] = {"top": 0, "right": 270, "bottom": 180, "left": 90}

REASON_MAX = 200
# Profiles need no context between the pages but a lot of output per page: prefer small windows,
# otherwise the answer breaks off at the output limit
WINDOW_MAX = 8
# The order of a large batch is a long answer with a lot of thinking: more output, more time
ORDER_MAX_TOKENS = 32000
ORDER_TIMEOUT_S = 600.0
# If the ordering answer is truncated, one level less thinking helps: the levels come from the provider
# (Provider.effort_levels).
# For large batches the ordering request gets at most this effort: with "high", Haiku 5.5 used the whole output
# limit for thinking on 89 pages and delivered nothing, with "medium" the right order came back.
# Small batches are ordered with the configured effort; "high" was a little more accurate there (measured 2026-11-28).
ORDER_EFFORT_MAX = "medium"
ORDER_FULL_UP_TO = 40  # pages
# Sections lying backward (see backward_sections). A section is only reversed if the evidence for it exceeds
# the evidence against it by more than this value, i.e. from three spots on: a single flipped sheet or one
# misread page number reverses nothing.
REVERSE_THRESHOLD = 2.5
REASON_BACKWARD = M("ai.backward")
PAGE_COUNT = re.compile(r"\d{1,4}")
AFTER_FIRST = ("continuation", "back_side", "attachment")  # roles that lie behind a first page
# The service reads this many windows side by side: a large batch would otherwise take many minutes.
# A provider may allow fewer (Provider.concurrency).
READ_CONCURRENCY = 4
# What the user can do when an answer ends at the output limit (appended to the message of ask_model)
HINT_READ = M("ai.hint_read")
HINT_ORDER = M("ai.hint_order")


class PageProfile(BaseModel):
    """What the AI has read on a page. Empty values are empty strings."""

    page: int
    top_edge: TopEdge  # where the top edge of the page lies in the image shown
    blank_or_separator: bool
    sender: str
    document_type: str
    date: str
    identifiers: str  # invoice, customer, contract, file numbers
    page_label: str  # as printed, e.g. "Seite 2 von 3"
    role: Role
    opening_words: str  # first words of the text
    closing_words: str  # last words of the text
    starts_mid_text: bool
    ends_mid_text: bool


class ProfileResult(BaseModel):
    """The AI's answer when reading a window: one profile per page."""

    pages: list[PageProfile]


class Move(BaseModel):
    """A page the AI moved, with a short reason."""

    page: int
    reason: str


class Ordering(BaseModel):
    """The AI's answer for the reading order of the whole range."""

    pages: list[int]  # all page numbers in reading order
    moves: list[Move]  # a short reason per moved page


# Reads the profiles of a window. extra: position -> additional rotation the page is shown with
ReadFn = Callable[[list[int], dict[int, int]], tuple[ProfileResult, Usage]]
# Determines the order from the profiles (in their current order)
ArrangeFn = Callable[[list[PageProfile]], tuple[Ordering, Usage]]


@dataclass
class SortResult:
    """Result for the positions 0..count-1."""

    order: list[int]  # all positions in the new order
    rotations: dict[int, int] = field(default_factory=dict)  # position -> clockwise rotation (only ≠ 0)
    reasons: dict[int, Text] = field(default_factory=dict)  # position -> reason for the move according to the AI
    page_profiles: dict[int, PageProfile] = field(default_factory=dict)
    first_edges: dict[int, str] = field(default_factory=dict)  # top edge per position at the first read (for reference)
    # Sections the service reversed before the ordering request: first and last position as they lay
    # before
    backward: list[tuple[int, int]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


def blocks(positions: Sequence[int], size: int) -> list[list[int]]:
    """Splits the positions into windows of at most `size` pages, without overlap."""
    return [list(positions[i : i + size]) for i in range(0, len(positions), size)]


def _check_profiles(positions: Sequence[int], result: ProfileResult) -> dict[int, PageProfile]:
    profiles = {s.page - 1: s for s in result.pages}
    if len(profiles) != len(result.pages) or set(profiles) != set(positions):
        raise AiError(M("ai.profiles_missing"))
    return profiles


def check_order(expected: Sequence[int], pages: Sequence[int]) -> list[int]:
    """The AI's order must name every expected page number exactly once."""
    if len(pages) != len(set(pages)) or set(pages) != set(expected):
        raise AiError(M("ai.order_invalid"))
    return list(pages)


def slot_in[T: Hashable](old: Sequence[T], was_sorted: Sequence[T]) -> list[T]:
    """Inserts the pages that were not sorted into the new order.

    `old` is the previous order of all pages, `was_sorted` the new order of a part of them. Every remaining
    page (deleted, blank, separator sheet) stays behind the sorted page it was behind before; whatever lay
    before the first sorted page stays at the beginning.
    """
    sorted_set = set(was_sorted)
    attached: dict[T | None, list[T]] = {}
    last: T | None = None
    for page in old:
        if page in sorted_set:
            last = page
        else:
            attached.setdefault(last, []).append(page)
    result = list(attached.get(None, []))
    for page in was_sorted:
        result.append(page)
        result.extend(attached.get(page, []))
    return result


def moved_pages[T: Hashable](old: Sequence[T], new: Sequence[T], preferred: Collection[T] = ()) -> set[T]:
    """The smallest set of pages that must have changed place for `old` to become `new`.

    Everything outside a longest subsequence of `new` that was already in this order in `old`. That way, for
    a page that moved forward, only that page counts as moved and not all the pages it passed.
    If there are several such subsequences (for instance when two pages swap), the pages from `preferred`
    count as the moved ones.
    """
    slot = {page: i for i, page in enumerate(old)}
    sequence = [slot[page] for page in new]
    if not sequence:
        return set()
    # Value of a subsequence: first its length, then how many non-preferred pages stay in place within it
    own = [(1, 0 if page in preferred else 1) for page in new]
    value = list(own)
    preceding = [-1] * len(sequence)
    for i in range(len(sequence)):
        for j in range(i):
            candidate = (value[j][0] + own[i][0], value[j][1] + own[i][1])
            if sequence[j] < sequence[i] and candidate > value[i]:
                value[i], preceding[i] = candidate, j
    i = max(range(len(sequence)), key=lambda k: value[k])
    kept: set[int] = set()
    while i >= 0:
        kept.add(i)
        i = preceding[i]
    return {page for k, page in enumerate(new) if k not in kept}


def page_number(page_label: str) -> int | None:
    """The page number from a page label as printed: "- 14 -", "Seite 2 von 3", "2/3". None if it is missing."""
    hit = PAGE_COUNT.search(page_label)
    return int(hit.group()) if hit else None


def evidence(front: PageProfile, back: PageProfile, same_sheet: bool) -> int:
    """What two pages that now lie one after the other say about the direction of the batch.

    1: they are in reading order. -1: they lie backward. 0: it cannot be told.

    On the same sheet (duplex scanner) any direction of the page numbers counts, without page numbers the role:
    the first page of a letter is the front side. Between two sheets only a step of exactly one counts, and not
    even that if it involves a page 1: "2, 1" occurs in a correct batch at every boundary between two
    two-page letters, "1, 2" in one lying backward.
    """
    a, b = page_number(front.page_label), page_number(back.page_label)
    if a is not None and b is not None:
        if same_sheet:
            return (b > a) - (b < a)
        if b - a == 1 and a >= 2:
            return 1
        if a - b == 1 and b >= 2:
            return -1
        return 0
    if same_sheet:
        if front.role == "first_page" and back.role in AFTER_FIRST:
            return 1
        if front.role in AFTER_FIRST and back.role == "first_page":
            return -1
    return 0


def backward_sections(evidences: Sequence[int]) -> list[tuple[int, int]]:
    """The sections of a batch that lie backward, as (first, last page), both inclusive.

    evidences[i] is the evidence between page i and page i + 1 (see evidence). We look for the division into
    forward and backward sections that fits the evidence best; every backward section has to earn its place
    with more than REVERSE_THRESHOLD of evidence. Single pieces of evidence against it (a misread page number)
    therefore do not interrupt a long section.

    Pages without evidence at the edge of a section: behind the last piece of evidence they belong to it, up to
    the next page that recognisably lies forward (the first page of a document often has no page number and
    lies at the back of a backward section). Before the first piece of evidence they only belong to it if
    nothing at all lies forward before them: then the batch lies backward from the start.
    """
    count = len(evidences) + 1
    if count < 2:
        return []
    # Best value up to every page, depending on whether it lies forward (0) or backward (1), and where it comes from.
    # A piece of evidence only counts if both pages lie the same way; where the direction changes, it is void. Every
    # piece weighs double (it supports one reading and speaks against the other), hence the price of a section too.
    price = 2 * REVERSE_THRESHOLD
    value = [0.0, -price]
    came_from: list[tuple[int, int]] = []
    for b in evidences:
        before_page = (value[0] + b, 0) if value[0] + b >= value[1] else (value[1], 1)
        back_pages = (value[1] - b, 1) if value[1] - b >= value[0] - price else (value[0] - price, 0)
        value = [before_page[0], back_pages[0]]
        came_from.append((before_page[1], back_pages[1]))
    direction = [0] * count
    direction[-1] = 1 if value[1] > value[0] else 0
    for i in range(count - 2, -1, -1):
        direction[i] = came_from[i][direction[i + 1]]

    sections: list[tuple[int, int]] = []
    i = 0
    while i < count:
        if not direction[i]:
            i += 1
            continue
        end = i
        while end + 1 < count and direction[end + 1]:
            end += 1
        # The section certainly reaches from the first to the last spot with backward evidence
        spots = [k for k in range(i, end) if evidences[k] < 0]
        if not spots:  # cannot happen: without evidence no section earns its price
            i = end + 1
            continue
        first, last = spots[0], spots[-1] + 1
        while last + 1 < count and evidences[last] == 0 and (last + 1 == count - 1 or evidences[last + 1] <= 0):
            last += 1
        if not any(evidences[:first]):
            first = 0
        sections.append((first, last))
        i = max(end, last) + 1
    return sections


def reverse_sections[T](sequence: Sequence[T], sections: Sequence[tuple[int, int]]) -> list[T]:
    """The sequence in which every section (first, last spot) lies in reversed order in its place."""
    new = list(sequence)
    for first, last in sections:
        new[first : last + 1] = reversed(new[first : last + 1])
    return new


def batch_rotation(rotations: Sequence[int]) -> int:
    """The rotation almost all pages need (at least two thirds of at least three pages), otherwise 0."""
    needed = [degrees for degrees in rotations if degrees]
    if len(rotations) < 3 or not needed:
        return 0
    most_common = max(set(needed), key=needed.count)
    return most_common if 3 * needed.count(most_common) >= 2 * len(rotations) else 0


def sort_pages(
    count: int,
    read: ReadFn,
    arrange: ArrangeFn,
    size: int,
    after_window: Callable[[int, Usage], bool] | None = None,
    concurrency: int = 1,
    sheets: dict[int, int] | None = None,
) -> SortResult:
    """Reads all pages, rotates and orders them. Changes nothing itself, only returns the result.

    after_window(pages_read, usage_so_far) reports progress and can abort by returning False (cost limit).
    concurrency: this many windows are read side by side (the profiles do not depend on each other); read must
    then be callable from several threads. sheets: position -> sheet for batches from a duplex scanner
    (see sheet_numbers). Raises AiError if an answer of the AI is unusable.
    """
    result = SortResult(order=list(range(count)))
    if count == 0:
        return result

    def read_window(window: list[int], extra: dict[int, int]) -> tuple[dict[int, PageProfile], Usage]:
        """Read one window.

        If the answer is truncated (densely printed pages, a lot of thinking), halve the window and ask both
        halves separately, down to a single page if necessary.
        """
        try:
            reply, usage = read(window, extra)
        except ResponseTruncated:
            if len(window) < 2:
                raise
            middle = len(window) // 2
            front, usage = read_window(window[:middle], extra)
            back, part_usage = read_window(window[middle:], extra)
            usage += part_usage
            return {**front, **back}, usage
        return _check_profiles(window, reply), usage

    def read_all(positions: list[int], extra: dict[int, int], read_count: int) -> dict[int, PageProfile]:
        profiles: dict[int, PageProfile] = {}
        all_windows = blocks(positions, min(size, WINDOW_MAX))
        pool = ThreadPoolExecutor(max_workers=concurrency) if concurrency > 1 and len(all_windows) > 1 else None
        replies = (
            pool.map(lambda f: read_window(f, extra), all_windows)
            if pool
            else (read_window(f, extra) for f in all_windows)
        )
        try:
            for window, (read_items, part_usage) in zip(all_windows, replies, strict=True):
                result.usage += part_usage
                profiles.update(read_items)
                read_count = min(count, read_count + len(window))
                if after_window and not after_window(read_count, result.usage):
                    raise AiError(M("ai.cost_limit_sort"))
        finally:
            if pool:
                pool.shutdown(wait=False, cancel_futures=True)  # after an error do not request anything new
        return profiles

    profiles = read_all(list(range(count)), {}, 0)
    result.first_edges = {p: b.top_edge for p, b in profiles.items()}

    # Read pages that are not upright once more, rotated: only then is their profile reliable.
    # If the page is not upright after that, the first answer was uncertain: it stays as it was.
    own_items = {p: ROTATION[b.top_edge] for p, b in profiles.items() if not b.blank_or_separator}
    rotated = {p: degrees for p, degrees in own_items.items() if degrees}
    # If the batch was put into the feeder the wrong way round, all pages are wrong in the same way. Pages the AI
    # nevertheless considers upright (handwriting, forms without running text) are read rotated as well: if it
    # considers the page upright that way too, it cannot tell the orientation, and the batch's orientation applies.
    common = batch_rotation(list(own_items.values()))
    if common:
        rotated.update({p: common for p, degrees in own_items.items() if not degrees})
    if rotated:
        for position, profile in read_all(sorted(rotated), rotated, count).items():
            if profile.top_edge == "top":
                profiles[position] = profile
                result.rotations[position] = rotated[position]
    result.page_profiles = profiles

    # Blank pages and separator sheets have no content to order by: they stay behind their page
    content = [p for p in range(count) if not profiles[p].blank_or_separator]
    if len(content) > 1:
        # Sections that recognisably lie backward are reversed by the service itself: this is mechanical work on which
        # the AI spent the whole output limit thinking for large batches, or only swapped the pages of each sheet.
        # The AI then gets the batch almost right and only orders the details.
        sheet = sheets or {}
        evidences = [
            evidence(profiles[a], profiles[b], a in sheet and sheet[a] == sheet.get(b)) for a, b in pairwise(content)
        ]
        sections = backward_sections(evidences)
        result.backward = [(content[first], content[last]) for first, last in sections]
        reply, part_usage = arrange([profiles[p] for p in reverse_sections(content, sections)])
        result.usage += part_usage
        new = [s - 1 for s in check_order([p + 1 for p in content], reply.pages)]
        result.order = slot_in(list(range(count)), new)
        result.reasons = {u.page - 1: u.reason.strip()[:REASON_MAX] for u in reply.moves if u.reason.strip()}
        for first, last in sections:
            for position in content[first : last + 1]:
                result.reasons.setdefault(position, REASON_BACKWARD)
    return result


def sheet_numbers(ids: Sequence[int]) -> dict[int, int]:
    """Position -> sheet for a batch from a duplex scanner: pages 2n-1 and 2n of the file are one sheet.

    ids are the page numbers of the file (Page.id) in the current order.
    """
    return {position: (page + 1) // 2 for position, page in enumerate(ids)}


def describe(profiles: Sequence[PageProfile], sheets: dict[int, int] | None = None, language: str = DEFAULT) -> str:
    """The profiles as text for the second request, one line per page, empty values left out.

    sheets: position -> sheet number, if it is known which pages are on the same sheet.
    """

    def t(key: str, **values) -> str:
        return ai_text(language, key, **values)

    lines: list[str] = []
    for b in profiles:
        sheet = (sheets or {}).get(b.page - 1)
        header = t("profile_page", n=b.page) + (t("profile_sheet", sheet=sheet) if sheet else "")
        parts = [header, f"{t('role')}: {b.role}"]
        for name, value in (
            ("sender", b.sender),
            ("document_type", b.document_type),
            ("date", b.date),
            ("identifiers", b.identifiers),
            ("page_label", b.page_label),
        ):
            if value.strip():
                parts.append(f"{t(name)}: {value.strip()}")
        if b.opening_words.strip():
            parts.append(t("starts_mid" if b.starts_mid_text else "starts", text=b.opening_words.strip()))
        if b.closing_words.strip():
            parts.append(t("ends_mid" if b.ends_mid_text else "ends", text=b.closing_words.strip()))
        lines.append(" | ".join(parts))
    return "\n".join(lines)


class Sorter:
    """ReadFn and ArrangeFn against an AI provider. image_for(position, extra_rotation) returns a page as JPEG."""

    def __init__(
        self,
        provider: Provider,
        effort: str,
        prompt_profile: str,
        prompt_order: str,
        image_for: Callable[[int, int], bytes],
        effort_read: str = "",
        sheets: dict[int, int] | None = None,
        language: str = DEFAULT,
    ) -> None:
        self._provider = provider
        self._language = language
        self._effort = effort
        self._effort_read = effort_read or effort
        self._sheets = sheets or {}
        self._prompt_profile = prompt_profile
        self._prompt_order = prompt_order
        self._image_for = image_for

    def read(self, positions: list[int], extra: dict[int, int]) -> tuple[ProfileResult, Usage]:
        """ReadFn: reads the profiles of the pages at `positions`, shown with the extra rotation in `extra`."""
        parts = page_images(
            positions, lambda position: self._image_for(position, extra.get(position, 0)), self._language
        )
        numbers = ", ".join(str(p + 1) for p in positions)
        parts.append(TextPart(ai_text(self._language, "page_profiles", numbers=numbers)))
        return self._provider.ask(
            self._prompt_profile,
            parts,
            ProfileResult,
            f"AI sort, profiles {positions[0] + 1}-{positions[-1] + 1} ({len(positions)} pages)",
            effort=self._effort_read,
            # This only reaches the user if a single page was already too much (sort_pages halves before that)
            hint=HINT_READ,
        )

    def arrange(self, profiles: list[PageProfile]) -> tuple[Ordering, Usage]:
        """ArrangeFn: asks the AI for the reading order of the pages described by `profiles`."""
        # The AI gets the pages numbered from 1 as they lie now: after reversing a section the numbers would
        # otherwise run downwards and read like a hint at the right order.
        # For the same reason the sheets are numbered in the order in which they occur.
        real_ones = {number: b.page for number, b in enumerate(profiles, start=1)}
        numbered = [b.model_copy(update={"page": number}) for number, b in enumerate(profiles, start=1)]
        ongoing: dict[int, int] = {}
        sheets: dict[int, int] = {}
        for number, b in enumerate(profiles, start=1):
            sheet = self._sheets.get(b.page - 1)
            if sheet:
                sheets[number - 1] = ongoing.setdefault(sheet, len(ongoing) + 1)
        hint = ai_text(self._language, "sheet_hint") + "\n\n" if sheets else ""
        text = ai_text(
            self._language,
            "arrange",
            count=len(profiles),
            hint=hint,
            profiles=describe(numbered, sheets, self._language),
        )
        # For a large batch the thinking can use up the output limit: then retry with less effort.
        # An effort the provider does not list (or none at all) is asked once, as configured.
        levels = self._provider.effort_levels
        tiers = [self._effort]
        if self._effort in levels:
            highest = levels.index(self._effort)
            if len(profiles) > ORDER_FULL_UP_TO and ORDER_EFFORT_MAX in levels:
                highest = min(highest, levels.index(ORDER_EFFORT_MAX))
            tiers = list(reversed(levels[: highest + 1]))
        for no, effort in enumerate(tiers):
            try:
                reply, usage = self._provider.ask(
                    self._prompt_order,
                    [TextPart(text)],
                    Ordering,
                    f"AI sort, order of {len(profiles)} pages (effort {effort or 'default'})",
                    effort=effort,
                    max_tokens=ORDER_MAX_TOKENS,
                    timeout=max(ORDER_TIMEOUT_S, self._provider.timeout),
                    hint=HINT_ORDER,
                )
            except ResponseTruncated:
                if no == len(tiers) - 1:
                    raise
                continue
            # back to the caller's numbers; an invented number becomes 0, which does not exist as a page
            return (
                Ordering(
                    pages=[real_ones.get(s, 0) for s in reply.pages],
                    moves=[Move(page=real_ones[u.page], reason=u.reason) for u in reply.moves if u.page in real_ones],
                ),
                usage,
            )
        raise AssertionError("unreachable")
