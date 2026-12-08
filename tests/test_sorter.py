from __future__ import annotations

import pytest

from app.ai.sorter import (
    REASON_BACKWARD,
    ROTATION,
    Move,
    Ordering,
    PageProfile,
    ProfileResult,
    Sorter,
    backward_sections,
    batch_rotation,
    blocks,
    describe,
    evidence,
    moved_pages,
    page_number,
    reverse_sections,
    sheet_numbers,
    slot_in,
    sort_pages,
)
from app.ai.splitter import AiError, ResponseTruncated, Usage
from tests.test_llm_anthropic import FakeClient, _reply, provider


def profile(page: int, top_edge: str = "top", empty: bool = False, **fields) -> PageProfile:
    values = {
        "sender": "",
        "document_type": "",
        "date": "",
        "identifiers": "",
        "page_label": "",
        "role": "unclear",
        "opening_words": "",
        "closing_words": "",
        "starts_mid_text": False,
        "ends_mid_text": False,
    }
    return PageProfile(page=page, top_edge=top_edge, blank_or_separator=empty, **{**values, **fields})


class Reader:
    """Fake ReadFn: remembers the calls. upside_down: positions that are not upright at the first read."""

    def __init__(
        self,
        header: dict[int, str] | None = None,
        empty: set[int] | None = None,
        kept: bool = False,
        rotated: dict[int, str] | None = None,
    ) -> None:
        self.calls: list[tuple[list[int], dict[int, int]]] = []
        self.header = header or {}
        self.empty = empty or set()
        self.kept = kept  # the page is not upright after rotating either
        self.rotated = rotated or {}  # orientation of single positions at the second read (otherwise "top")

    def __call__(self, positions: list[int], extra: dict[int, int]) -> tuple[ProfileResult, Usage]:
        self.calls.append((positions, dict(extra)))
        pages = []
        for p in positions:
            direction = self.header.get(p, "top") if (p not in extra or self.kept) else self.rotated.get(p, "top")
            pages.append(
                profile(p + 1, direction, empty=p in self.empty, opening_words="rotated" if p in extra else "erst")
            )
        return ProfileResult(pages=pages), Usage(1000, 100)


def folder(pages: list[int] | None, moves: dict[int, str] | None = None):
    seen: list[list[PageProfile]] = []

    def arrange(profiles: list[PageProfile]) -> tuple[Ordering, Usage]:
        seen.append(profiles)
        sequence = pages if pages is not None else [b.page for b in profiles]
        listing = [Move(page=s, reason=g) for s, g in (moves or {}).items()]
        return Ordering(pages=sequence, moves=listing), Usage(500, 50)

    arrange.seen = seen
    return arrange


# --- Building blocks -------------------------------------------------------


def test_profiles_in_small_windows() -> None:
    read = Reader()
    sort_pages(20, read, folder(None), size=20)
    assert [len(positions) for positions, _ in read.calls] == [8, 8, 4]


def test_reading_windows_concurrently_gives_the_same() -> None:
    read = Reader(header={3: "bottom", 17: "left"})
    progress: list[int] = []
    result = sort_pages(
        20, read, folder(None), size=20, after_window=lambda n, v: progress.append(n) or True, concurrency=4
    )
    # The order of the calls is open, their content is not; progress counts in the order of the windows
    assert sorted(len(positions) for positions, _ in read.calls) == [2, 4, 8, 8]
    assert progress == [8, 16, 20, 20]
    assert result.rotations == {3: 180, 17: 90}
    assert sorted(result.page_profiles) == list(range(20))
    assert result.usage.input == 4500


def test_error_while_reading_concurrently_aborts() -> None:
    def read(positions: list[int], extra: dict[int, int]) -> tuple[ProfileResult, Usage]:
        raise AiError("Die Anthropic-API ist nicht erreichbar.")

    with pytest.raises(AiError, match="nicht erreichbar"):
        sort_pages(20, read, folder(None), size=20, concurrency=4)


def test_truncated_window_is_halved() -> None:
    asked: list[list[int]] = []

    def read(positions: list[int], extra: dict[int, int]) -> tuple[ProfileResult, Usage]:
        asked.append(positions)
        if len(positions) > 2:
            raise ResponseTruncated("truncated")
        return ProfileResult(pages=[profile(p + 1) for p in positions]), Usage(100, 10)

    result = sort_pages(5, read, folder(None), size=20)
    assert asked == [[0, 1, 2, 3, 4], [0, 1], [2, 3, 4], [2], [3, 4]]
    assert sorted(result.page_profiles) == [0, 1, 2, 3, 4]
    assert result.usage.input == 300 + 500  # three successful read requests and the ordering


def test_truncated_single_page_is_an_error() -> None:
    def read(positions: list[int], extra: dict[int, int]) -> tuple[ProfileResult, Usage]:
        raise ResponseTruncated("Die Antwort der KI wurde abgeschnitten.")

    with pytest.raises(AiError, match="abgeschnitten"):
        sort_pages(2, read, folder(None), size=20)


def test_blocks_without_overlap() -> None:
    assert blocks([], 3) == []
    assert blocks([0, 1, 2, 3, 4], 2) == [[0, 1], [2, 3], [4]]
    assert blocks([5, 9], 20) == [[5, 9]]


def test_rotation_puts_the_top_edge_on_top() -> None:
    # Clockwise: upside down = half turn, top edge on the left = quarter turn to the right
    assert ROTATION == {"top": 0, "right": 270, "bottom": 180, "left": 90}


def test_slot_in_leaves_remaining_pages_behind_their_page() -> None:
    # 2 was behind 1, 6 behind 5: both move along
    assert slot_in([1, 2, 3, 4, 5, 6], [5, 1, 3, 4]) == [5, 6, 1, 2, 3, 4]
    # what lay before the first sorted page stays at the beginning; several stay together
    assert slot_in([9, 8, 1, 7, 6, 2], [2, 1]) == [9, 8, 2, 1, 7, 6]
    assert slot_in([1, 2], []) == [1, 2]


def test_moved_pages_names_only_the_pages_that_moved() -> None:
    assert moved_pages([1, 2, 3, 4], [1, 2, 3, 4]) == set()
    assert moved_pages([], []) == set()
    # one page moves forward: only it counts as moved, not the three it passed
    assert moved_pages([1, 2, 3, 4], [4, 1, 2, 3]) == {4}
    assert moved_pages([1, 2, 3, 4, 5], [1, 3, 4, 2, 5]) == {2}
    # Back side before front side on every sheet: one page per pair
    assert len(moved_pages([2, 1, 4, 3, 6, 5], [1, 2, 3, 4, 5, 6])) == 3


def test_moved_pages_prefers_the_named_pages() -> None:
    # With a swap it is open which of the two moved
    assert moved_pages([1, 2, 3], [2, 1, 3], preferred={1}) == {1}
    assert moved_pages([1, 2, 3], [2, 1, 3], preferred={2}) == {2}
    # The preference never makes the set larger
    assert moved_pages([1, 2, 3, 4], [4, 1, 2, 3], preferred={1, 2, 3}) == {4}


def test_describe_leaves_out_empty_values() -> None:
    text = describe(
        [
            profile(
                1, role="first_page", sender="Stadtwerke", identifiers="Rechnung 4711", opening_words="Sehr geehrte"
            ),
            profile(2, role="continuation", page_label="Seite 2 von 2", opening_words="und zwar", starts_mid_text=True),
        ]
    )
    first, second = text.split("\n")
    assert first == (
        "Seite 1 | Rolle: first_page | Absender: Stadtwerke | Kennzeichen: Rechnung 4711 | beginnt mit „Sehr geehrte“"
    )
    assert (
        second == "Seite 2 | Rolle: continuation | Seitenangabe: Seite 2 von 2 | beginnt mitten im Text mit „und zwar“"
    )


# --- Sections lying backward ------------------------------------------------


def test_page_number_reads_the_printed_numbering() -> None:
    details = ("- 14 -", "– 3 –", "-36-", "Seite 2 von 3", "2/3", "Blatt 7")
    assert [page_number(t) for t in details] == [14, 3, 36, 2, 2, 7]
    assert page_number("") is None and page_number("Seite II") is None


def test_evidence_between_two_sheets_needs_a_step_of_one() -> None:
    def b(front: str, back: str, same_sheet: bool = False) -> int:
        return evidence(profile(1, page_label=front), profile(2, page_label=back), same_sheet)

    assert (b("Seite 3", "Seite 4"), b("- 48 -", "- 47 -")) == (1, -1)
    # Nothing hangs on a page 1: "2, 1" occurs in a correct batch at the boundary of two two-page letters
    assert (b("Seite 2 von 2", "Seite 1 von 2"), b("1", "2")) == (0, 0)
    # Jumps say nothing (missing sheets, next document), nor do missing labels
    assert (b("61", "42"), b("9", "7"), b("", "3"), b("3", "3")) == (0, 0, 0, 0)


def test_evidence_on_the_same_sheet() -> None:
    def b(front: str, back: str) -> int:
        return evidence(profile(1, page_label=front), profile(2, page_label=back), True)

    # Front and back side of a sheet: every direction counts, also at page 1
    assert (b("1", "2"), b("2", "1"), b("62", "61")) == (1, -1, -1)
    # without page numbers the role: the first page of a letter is the front side
    first, back_pages = profile(1, role="first_page"), profile(2, role="back_side")
    assert (evidence(first, back_pages, True), evidence(back_pages, first, True)) == (1, -1)
    assert evidence(profile(1, role="attachment"), profile(2, role="first_page"), True) == -1
    assert evidence(first, profile(2, role="first_page"), True) == 0
    # between two sheets the role says nothing: in a correct batch a first page lies at the back there too
    assert evidence(back_pages, first, False) == 0


def test_backward_sections_need_three_pieces_of_evidence() -> None:
    assert backward_sections([]) == []
    assert backward_sections([1, 1, 0, 1]) == []
    # one flipped sheet or two spots reverse nothing
    assert backward_sections([1, -1, 1, 1]) == []
    assert backward_sections([-1, -1, 0, 0]) == []
    # from three spots on the whole batch
    assert backward_sections([-1, -1, -1]) == [(0, 3)]
    assert backward_sections([0, -1, 0, -1, -1, 0]) == [(0, 6)]


def test_backward_section_outvotes_single_evidence() -> None:
    # A misread page number in the middle of the section does not interrupt it
    assert backward_sections([-1, -1, -1, 1, -1, -1, -1]) == [(0, 7)]


def test_backward_sections_next_to_forward_ones() -> None:
    # front correct, back backward: pages without evidence before the section stay
    assert backward_sections([1, 1, 1, 0, 0, -1, -1, -1, 0]) == [(5, 9)]
    # front backward, back correct: pages without evidence behind the section belong to it (cover sheet without
    # a page number), up to the first page that recognisably lies forward
    assert backward_sections([-1, -1, -1, 0, 0, 1, 1, 1]) == [(0, 4)]
    # two sections with a correctly lying piece in between
    assert backward_sections([-1, -1, -1, 0, 1, 1, 1, 1, 0, -1, -1, -1]) == [(0, 3), (9, 12)]


def test_reverse_sections_reverses_every_section_in_place() -> None:
    assert reverse_sections("abcdef", [(1, 3)]) == list("adcbef")
    assert reverse_sections([1, 2, 3], []) == [1, 2, 3]
    assert reverse_sections([1, 2, 3, 4, 5], [(0, 1), (3, 4)]) == [2, 1, 3, 5, 4]


def counting_reader(details: dict[int, str]):
    def read(positions: list[int], extra: dict[int, int]) -> tuple[ProfileResult, Usage]:
        pages = [profile(p + 1, page_label=details.get(p, ""), empty=p not in details) for p in positions]
        return ProfileResult(pages=pages), Usage(1000, 100)

    return read


def test_sort_pages_reverses_a_backward_batch() -> None:
    # Two booklets, both backward: the AI gets the batch already reversed and leaves it as it is
    details = dict(enumerate(["- 4 -", "- 3 -", "- 2 -", "", "- 3 -", "- 2 -", ""]))
    arrange = folder(None)
    result = sort_pages(7, counting_reader(details), arrange, size=20)
    assert result.backward == [(0, 6)]
    assert [b.page for b in arrange.seen[0]] == [7, 6, 5, 4, 3, 2, 1]
    assert result.order == [6, 5, 4, 3, 2, 1, 0]
    assert all(g == REASON_BACKWARD for g in result.reasons.values()) and len(result.reasons) == 7


def test_sort_pages_lets_the_ai_have_the_last_word() -> None:
    # The AI moves one more page after the reversal: its reason applies to that page
    details = dict(enumerate(["- 5 -", "- 4 -", "- 3 -", "- 2 -", ""]))
    arrange = folder([5, 4, 3, 1, 2], {1: "Anlage gehört ans Ende"})
    result = sort_pages(5, counting_reader(details), arrange, size=20)
    assert result.order == [4, 3, 2, 0, 1]
    assert result.reasons[0] == "Anlage gehört ans Ende" and result.reasons[1] == REASON_BACKWARD


def test_sort_pages_reverses_only_the_backward_section() -> None:
    # One booklet lies correctly, the next one backward; the blank page (position 4) stays behind its page
    details = {0: "1", 1: "2", 2: "3", 3: "4", 5: "9", 6: "8", 7: "7", 8: "6"}
    arrange = folder(None)
    result = sort_pages(9, counting_reader(details), arrange, size=20)
    assert result.backward == [(5, 8)]
    assert result.order == [0, 1, 2, 3, 4, 8, 7, 6, 5]
    assert sorted(result.reasons) == [5, 6, 7, 8]


def test_sort_pages_uses_the_sheets_as_evidence() -> None:
    # Three two-sided letters without page numbers, back side in front on every sheet: the batch lies backward
    def read(positions: list[int], extra: dict[int, int]) -> tuple[ProfileResult, Usage]:
        pages = [profile(p + 1, role="first_page" if p % 2 else "back_side") for p in positions]
        return ProfileResult(pages=pages), Usage()

    sheets = {0: 1, 1: 1, 2: 2, 3: 2, 4: 3, 5: 3}
    assert sort_pages(6, read, folder(None), size=20, sheets=sheets).order == [5, 4, 3, 2, 1, 0]
    # without sheets (two passes) the roles say nothing
    assert sort_pages(6, read, folder(None), size=20).order == [0, 1, 2, 3, 4, 5]


# --- Control flow ----------------------------------------------------------


def test_sort_pages_reads_rotates_and_orders() -> None:
    read = Reader(header={1: "bottom", 2: "left"})
    arrange = folder([2, 1, 3], {2: "Rückseite lag vor der Vorderseite"})
    progress: list[int] = []
    result = sort_pages(3, read, arrange, size=2, after_window=lambda n, v: progress.append(n) or True)

    # first all pages in windows, then the rotated ones once more, with their rotation
    assert read.calls == [([0, 1], {}), ([2], {}), ([1, 2], {1: 180, 2: 90})]
    assert result.rotations == {1: 180, 2: 90}
    # the ordering uses the profiles of the rotated pages
    assert [b.opening_words for b in arrange.seen[0]] == ["erst", "rotated", "rotated"]
    assert result.order == [1, 0, 2]
    assert result.reasons == {1: "Rückseite lag vor der Vorderseite"}
    assert (result.usage.input, result.usage.output) == (3500, 350)
    assert progress == [2, 3, 3]


def test_sort_pages_does_not_rotate_if_the_second_answer_disagrees() -> None:
    read = Reader(header={0: "bottom"}, kept=True)
    result = sort_pages(2, read, folder(None), size=20)
    assert len(read.calls) == 2
    assert result.rotations == {}
    assert result.page_profiles[0].opening_words == "erst"  # the first profile stays
    assert result.order == [0, 1]


def test_batch_rotation_needs_a_clear_majority() -> None:
    assert batch_rotation([180, 180, 180, 0]) == 180
    assert batch_rotation([180, 180, 0]) == 180
    assert batch_rotation([180, 0, 0]) == 0
    assert batch_rotation([180, 180]) == 0  # too few pages to say anything about the batch
    assert batch_rotation([180, 180, 90, 90, 0]) == 0
    assert batch_rotation([0, 0, 0]) == 0 and batch_rotation([]) == 0


def test_in_an_upside_down_batch_an_unclear_page_follows_the_batch() -> None:
    # The AI considers position 3 upright, but rotated as well: it cannot tell the orientation
    read = Reader(header={0: "bottom", 1: "bottom", 2: "bottom"})
    result = sort_pages(4, read, folder(None), size=20)
    assert read.calls[1] == ([0, 1, 2, 3], {0: 180, 1: 180, 2: 180, 3: 180})
    assert result.rotations == {0: 180, 1: 180, 2: 180, 3: 180}

    # If it recognises the rotated page as upside down, the page really was upright
    read = Reader(header={0: "bottom", 1: "bottom", 2: "bottom"}, rotated={3: "bottom"})
    result = sort_pages(4, read, folder(None), size=20)
    assert result.rotations == {0: 180, 1: 180, 2: 180}
    assert result.page_profiles[3].opening_words == "erst"


def test_blank_pages_are_neither_rotated_nor_ordered() -> None:
    read = Reader(header={1: "bottom"}, empty={1})
    arrange = folder([3, 1])
    result = sort_pages(3, read, arrange, size=20)
    assert len(read.calls) == 1 and result.rotations == {}
    assert [b.page for b in arrange.seen[0]] == [1, 3]
    # The blank page was behind the first one and stays there
    assert result.order == [2, 0, 1]


def test_one_page_with_content_needs_no_order() -> None:
    arrange = folder(None)
    assert sort_pages(0, Reader(), arrange, 20).order == []
    assert sort_pages(2, Reader(empty={0}), arrange, 20).order == [0, 1]
    assert arrange.seen == []


@pytest.mark.parametrize("sequence", [[1, 2], [1, 2, 2], [1, 2, 4], [1, 2, 3, 4]])
def test_sort_pages_requires_every_page_exactly_once(sequence: list[int]) -> None:
    with pytest.raises(AiError, match="fehlen oder doppelt"):
        sort_pages(3, Reader(), folder(sequence), 20)


def test_sort_pages_requires_one_profile_per_page() -> None:
    def read(positions: list[int], extra: dict[int, int]) -> tuple[ProfileResult, Usage]:
        return ProfileResult(pages=[profile(1)]), Usage()

    with pytest.raises(AiError, match="genau einen Steckbrief"):
        sort_pages(2, read, folder(None), 20)


def test_sort_pages_aborts_at_the_cost_limit() -> None:
    read = Reader()
    with pytest.raises(AiError, match="Kostengrenze"):
        sort_pages(6, read, folder(None), size=2, after_window=lambda n, v: v.input < 2000)
    assert len(read.calls) == 2


# --- Sorter against the Anthropic provider with a fake client -------------------


def _sorter(client: FakeClient, images: list[tuple[int, int]]) -> Sorter:
    def image_for(position: int, extra: int) -> bytes:
        images.append((position, extra))
        return b"jpeg"

    return Sorter(provider(client, "claude-haiku-5-5"), "high", "STECKBRIEF", "REIHENFOLGE", image_for)


def test_sorter_asks_for_profiles_with_images() -> None:
    result = ProfileResult(pages=[profile(3), profile(5)])
    client = FakeClient(_reply(parsed=result))
    images: list[tuple[int, int]] = []
    received, usage = _sorter(client, images).read([2, 4], {4: 180})
    assert received is result and (usage.input, usage.output) == (1234, 56)
    assert images == [(2, 0), (4, 180)]

    request = client.calls[0]
    assert (request["model"], request["system"]) == ("claude-haiku-5-5", "STECKBRIEF")
    assert request["output_format"] is ProfileResult
    assert request["output_config"] == {"effort": "high"}  # reading uses the configured effort
    content = request["messages"][0]["content"]
    assert [b["type"] for b in content] == ["text", "image", "text", "image", "text"]
    assert (content[0]["text"], content[2]["text"]) == ("Seite 3", "Seite 5")
    assert "3, 5" in content[-1]["text"]


def test_sorter_asks_for_the_order_with_text_only() -> None:
    sequence = Ordering(pages=[2, 1], moves=[])
    client = FakeClient(_reply(parsed=sequence))
    images: list[tuple[int, int]] = []
    profiles = [profile(1, role="continuation", page_label="2 von 2"), profile(2, role="first_page", sender="Bank")]
    assert _sorter(client, images).arrange(profiles)[0] == sequence
    assert images == []

    request = client.calls[0]
    assert (request["system"], request["output_format"]) == ("REIHENFOLGE", Ordering)
    # more output and more time than for a window of profiles
    assert request["max_tokens"] == 32000 and client.options == [{"timeout": 600.0}]
    (block,) = request["messages"][0]["content"]
    assert block["type"] == "text"
    assert "2 Seiten mit Inhalt" in block["text"]
    assert "Seite 1 | Rolle: continuation | Seitenangabe: 2 von 2" in block["text"]
    assert "Seite 2 | Rolle: first_page | Absender: Bank" in block["text"]


def test_sorter_names_sheets_if_they_are_known() -> None:
    assert sheet_numbers([2, 1, 3, 6, 5]) == {0: 1, 1: 1, 2: 2, 3: 3, 4: 3}
    client = FakeClient(_reply(parsed=Ordering(pages=[2, 1, 3], moves=[])))
    sorter = Sorter(
        provider(client, "claude-haiku-5-5"), "high", "S", "R", lambda p, z: b"jpeg", sheets={0: 1, 1: 1, 2: 2}
    )
    sorter.arrange([profile(1), profile(2), profile(3)])
    text = client.calls[0]["messages"][0]["content"][0]["text"]
    assert "Vorder- und Rückseite desselben Blatts" in text
    assert "Seite 1 (Blatt 1) |" in text and "Seite 3 (Blatt 2) |" in text

    # without sheets not a word about them
    without = FakeClient(_reply(parsed=Ordering(pages=[1, 2], moves=[])))
    _sorter(without, []).arrange([profile(1), profile(2)])
    assert "Blatt" not in without.calls[0]["messages"][0]["content"][0]["text"]


def test_sorter_renumbers_the_pages_for_the_ai() -> None:
    # After the reversal the pages come with descending numbers: the AI sees them as 1, 2, 3 in the current
    # order, the sheets in the order of their occurrence, and the answer is translated back
    moves = [Move(page=2, reason="Briefkopf"), Move(page=9, reason="?")]
    reply = Ordering(pages=[2, 1, 3], moves=moves)
    client = FakeClient(_reply(parsed=reply))
    sorter = Sorter(
        provider(client, "claude-haiku-5-5"), "high", "S", "R", lambda p, z: b"jpeg", sheets={3: 2, 5: 3, 6: 4, 7: 4}
    )
    sequence, _ = sorter.arrange([profile(8, sender="A"), profile(7, sender="B"), profile(4, sender="C")])
    text = client.calls[0]["messages"][0]["content"][0]["text"]
    assert "Seite 1 (Blatt 1) | Rolle: unclear | Absender: A" in text
    assert "Seite 2 (Blatt 1) | Rolle: unclear | Absender: B" in text
    assert "Seite 3 (Blatt 2) | Rolle: unclear | Absender: C" in text
    assert sequence.pages == [7, 8, 4]
    assert [(u.page, u.reason) for u in sequence.moves] == [(7, "Briefkopf")]

    # An invented number becomes a page that does not exist: the check of the order then trips
    client = FakeClient(_reply(parsed=Ordering(pages=[1, 4], moves=[])))
    assert _sorter(client, []).arrange([profile(4), profile(2)])[0].pages == [4, 0]


def test_ordering_is_retried_with_less_effort() -> None:
    # Every answer is truncated: the sorter goes down the levels from the configured effort and
    # then gives up
    client = FakeClient(_reply(stop_reason="max_tokens"))
    with pytest.raises(AiError, match="abgeschnitten"):
        _sorter(client, []).arrange([profile(1), profile(2)])
    assert [a["output_config"]["effort"] for a in client.calls] == ["high", "medium", "low"]

    # A large batch starts one level lower right away: with "high" the output limit was not enough
    client = FakeClient(_reply(stop_reason="max_tokens"))
    with pytest.raises(AiError, match="abgeschnitten"):
        _sorter(client, []).arrange([profile(n) for n in range(1, 42)])
    assert [a["output_config"]["effort"] for a in client.calls] == ["medium", "low"]

    # If the second request succeeds, its answer counts
    sequence = Ordering(pages=[1, 2], moves=[])
    client = FakeClient()
    replies = [_reply(stop_reason="max_tokens"), _reply(parsed=sequence)]
    client.beta.messages.parse = lambda **kwargs: client.calls.append(kwargs) or replies[len(client.calls) - 1]
    assert _sorter(client, []).arrange([profile(1), profile(2)])[0] == sequence
    assert [a["output_config"]["effort"] for a in client.calls] == ["high", "medium"]


def test_truncated_answers_say_what_helps() -> None:
    truncated = FakeClient(_reply(stop_reason="max_tokens"))
    with pytest.raises(ResponseTruncated, match="Bereich ohne sie") as reading:
        _sorter(truncated, []).read([0], {})
    with pytest.raises(ResponseTruncated, match="kleineren Bereich") as arranging:
        _sorter(truncated, []).arrange([profile(1), profile(2)])
    assert "SPLIT_WINDOW" not in str(reading.value) + str(arranging.value)
