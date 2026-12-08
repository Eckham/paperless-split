"""Measures the AI sort on batches whose division into documents has already been confirmed.

An imported batch is in reading order and its documents are confirmed. The script deliberately disturbs the
pages, lets the sort run and counts how many documents are contiguous and in the right order again afterwards
and how many pages are upright. It only reads the batches: it changes no batch and records nothing in
costs.json. Every run costs real API credit, though (upper limit: --max-usd).

Disturbances:
    correct      nothing changed (shows whether the AI leaves a correct batch alone)
    pairs        on every sheet the back side before the front side
    upside_down  all pages are upside down
    misfed       both together (only the sheets flipped, their order stays)
    backward     the whole batch in reversed order, page by page: this is how a bundle arrives that lay the
                 wrong way round in the feeder of a duplex scanner (last sheet first, back side in front)
    flipped      backward and upside_down: the bundle lay the wrong way round and bottom edge first
    scattered    about every tenth page lies at a random other position (fixed random seed: --seed)

Usage on the server (runs in the service's image, data mounted read-only):

    docker run --rm --env-file .env -e PYTHONPATH=/src \
        -v "$PWD":/src:ro -v "$PWD/data":/data:ro -w /src \
        ghcr.io/eckham/paperless-split python tools/compare_sort.py --disturbance misfed --disturbance scattered

Settings as for tools/compare_split.py as model:effort:image size; without them the current setup runs.
--all also takes batches that are not imported yet (their order is not confirmed).
"""

from __future__ import annotations

import argparse
import itertools
import json
import logging
import os
import random
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from app import llm
from app.ai.sorter import READ_CONCURRENCY, Sorter, moved_pages, sheet_numbers, sort_pages
from app.ai.splitter import AiError, Usage
from app.config import Settings
from app.imaging import pdf_ops
from app.messages import LANGUAGES
from app.models import Batch, BatchStatus, group_pages

DISTURBANCES = ("correct", "pairs", "upside_down", "misfed", "backward", "flipped", "scattered")


@dataclass
class Measurement:
    """What the sort made of a disturbed batch."""

    pages: int = 0
    documents: int = 0  # confirmed documents with more than one page
    documents_correct: int = 0  # of those, contiguous and in reading order
    disturbed: int = 0  # pages the disturbance moved out of place
    relocated: int = 0  # pages the AI moved
    wrong: list[str] = field(default_factory=list)  # documents that are not right (first page)
    rotation_wrong: list[int] = field(default_factory=list)  # pages that are not upright afterwards


def documents(batch: Batch) -> list[list[int]]:
    """The confirmed documents as page IDs in reading order, without deleted pages."""
    groups = [[s.id for s in group if not s.removed] for group in group_pages(batch.pages)]
    return [g for g in groups if g]


def disturb(ids: list[int], kind: str, seed: int = 1) -> tuple[list[int], dict[int, int]]:
    """Disturbs the pages. Returns the disturbed order and the clockwise rotation per page."""
    if kind not in DISTURBANCES:
        raise ValueError(f"Unknown disturbance {kind!r}, possible are {', '.join(DISTURBANCES)}")
    sequence = list(ids)
    if kind in ("pairs", "misfed"):
        # Sheet n carries the pages 2n-1 and 2n: if both follow each other in the batch, they swap places
        i = 0
        while i + 1 < len(sequence):
            if (sequence[i] + 1) // 2 == (sequence[i + 1] + 1) // 2:
                sequence[i], sequence[i + 1] = sequence[i + 1], sequence[i]
                i += 2
            else:
                i += 1
    if kind in ("backward", "flipped"):
        sequence.reverse()
    if kind == "scattered" and len(sequence) > 2:
        rng = random.Random(seed)
        for page in rng.sample(sequence, max(1, len(sequence) // 10)):
            sequence.remove(page)
            sequence.insert(rng.randrange(len(sequence) + 1), page)
    turn = dict.fromkeys(sequence, 180) if kind in ("upside_down", "misfed", "flipped") else {}
    return sequence, turn


def evaluate(
    wanted: list[list[int]], disturbed: list[int], result: list[int], rotation_left: dict[int, int]
) -> Measurement:
    """Compares the sorted order with the confirmed documents.

    A document is right if its pages follow each other directly and in reading order. Where it lies in the
    batch does not count: the order of the documents among themselves is irrelevant for Paperless.
    rotation_left names per page the rotation still missing after the sort (0 = upright).
    """
    slot = {page: i for i, page in enumerate(result)}
    right_way_up = [page for doc in wanted for page in doc]
    measurement = Measurement(pages=len(result))
    measurement.disturbed = len(moved_pages(right_way_up, disturbed))
    measurement.relocated = len(moved_pages(disturbed, result))
    for doc in wanted:
        if len(doc) < 2:
            continue
        measurement.documents += 1
        if all(slot[b] == slot[a] + 1 for a, b in itertools.pairwise(doc)):
            measurement.documents_correct += 1
        else:
            measurement.wrong.append(f"{doc[0]} ({len(doc)} S.)")
    measurement.rotation_wrong = sorted(page for page, degrees in rotation_left.items() if degrees % 360)
    return measurement


def load_batches(data_dir: Path, include_all: bool, only: list[str]) -> list[Batch]:
    """Loads the batches to compare: imported ones, all with `include_all`, or only the IDs in `only`."""
    batch = []
    for file in sorted((data_dir / "batches").glob("*/state.json")):
        s = Batch.model_validate_json(file.read_text(encoding="utf-8"))
        if only and s.id not in only:
            continue
        if not include_all and not only and s.status != BatchStatus.IMPORTED:
            continue
        batch.append(s)
    return batch


def with_setting(base: Settings, text: str) -> Settings:
    """Parses "model:effort:image size"; empty or missing parts keep the current setup."""
    parts = [*text.split(":"), "", ""][:3]
    model = parts[0] or base.model
    # Prices from PRICE_*_USD_PER_MTOK belong to the configured model; another model uses its known price
    keep_price = model == base.model
    return replace(
        base,
        model=model,
        effort=parts[1] or base.effort,
        image_px=int(parts[2]) if parts[2] else base.image_px,
        price_input=base.price_input if keep_price else None,
        price_output=base.price_output if keep_price else None,
    )


def measure(
    settings: Settings, data_dir: Path, batch: Batch, kind: str, seed: int, read_effort: str = ""
) -> tuple[Measurement, Usage, dict]:
    """Disturbs the batch, sorts it and evaluates the result."""
    wanted = documents(batch)
    disturbed, disturbed_rotation = disturb([page for doc in wanted for page in doc], kind, seed)
    by_id = {s.id: s for s in batch.pages}

    def image_for(position: int, extra: int) -> bytes:
        page = by_id[disturbed[position]]
        image_kind = "large_raw" if page.skew and not page.deskew else "large"
        image = data_dir / "batches" / batch.id / image_kind / f"{page.id:04d}.jpg"
        turn = (page.rotation + disturbed_rotation.get(page.id, 0) + extra) % 360
        return pdf_ops.ai_image(image, settings.image_px, turn, page.crop, page.stretch())

    sheets = sheet_numbers(disturbed) if batch.source == "inbox" else {}
    sorter = Sorter(
        llm.create(settings),
        settings.effort,
        settings.prompt("sort_profile_prompt", settings.default_language),
        settings.prompt("sort_order_prompt", settings.default_language),
        image_for,
        effort_read=read_effort,
        sheets=sheets,
        language=settings.default_language,
    )
    result = sort_pages(
        len(disturbed),
        sorter.read,
        sorter.arrange,
        settings.window,
        concurrency=min(READ_CONCURRENCY, llm.concurrency(settings)),
        sheets=sheets,
    )
    new = [disturbed[position] for position in result.order]
    rotation_left = {
        page: (disturbed_rotation.get(page, 0) + result.rotations.get(position, 0)) % 360
        for position, page in enumerate(disturbed)
    }
    details = {
        "disturbed": disturbed,
        "result": new,
        "reasons": {disturbed[p]: str(g) for p, g in result.reasons.items()},
        "backward": [[disturbed[first], disturbed[last]] for first, last in result.backward],
        "first_edges": {disturbed[p]: direction for p, direction in sorted(result.first_edges.items())},
        "page_profiles": {disturbed[p]: b.model_dump(mode="json") for p, b in sorted(result.page_profiles.items())},
    }
    return evaluate(wanted, disturbed, new, rotation_left), result.usage, details


def main() -> int:
    """Runs the comparison and prints the results. Returns the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("scan_settings", nargs="*", help="model:effort:image size, e.g. claude-haiku-5-5::768")
    parser.add_argument(
        "--disturbance", action="append", default=[], choices=DISTURBANCES, help="may be given several times"
    )
    parser.add_argument("--all", action="store_true", help="also batches that are not imported yet")
    parser.add_argument("--batch", action="append", default=[], help="only this batch ID (may be given several times)")
    parser.add_argument("--read-effort", default="", help="effort only for reading the profiles")
    parser.add_argument("--seed", type=int, default=1, help='random seed for "scattered"')
    parser.add_argument("--max-usd", type=float, default=1.0, help="upper limit for the whole run (default 1 $)")
    parser.add_argument("--json", type=Path, help="write orders, reasons and profiles to this file")
    parser.add_argument("--language", choices=LANGUAGES, help="prompts of this language (default: DEFAULT_LANGUAGE)")
    args = parser.parse_args()

    base = Settings.from_env()
    if args.language:
        base = replace(base, default_language=args.language)
    if not base.ai_ready:
        print(str(llm.not_configured(base)), file=sys.stderr)
        return 2
    batch_list = load_batches(base.data_dir, args.all, args.batch)
    if not batch_list:
        print("No matching batches found.", file=sys.stderr)
        return 2

    spent = 0.0
    trace = []
    header = (
        f"{'Setting':<30}{'Disturb.':<11}{'Pages':>7}{'dist.':>8}{'moved':>8}"
        f"{'Docs':>6}{'correct':>8}{'rot. wrong':>13}{'USD':>9}{'ct/page':>9}"
    )
    lines = [header, "-" * len(header)]
    for text in args.scan_settings or [""]:
        settings = with_setting(base, text)
        name = f"{settings.model}:{settings.effort}:{settings.image_px}"
        if args.read_effort:
            name += f" L={args.read_effort}"
        for kind in args.disturbance or ["misfed", "scattered", "correct"]:
            subtotal = Measurement()
            usage = Usage()
            rotation_wrong: list[str] = []
            for batch in batch_list:
                if spent >= args.max_usd:
                    print(f"Upper limit of {args.max_usd} $ reached, aborting.", file=sys.stderr)
                    break
                try:
                    begin = time.monotonic()
                    m, part_usage, details = measure(settings, base.data_dir, batch, kind, args.seed, args.read_effort)
                    duration = time.monotonic() - begin
                except AiError as error:
                    print(f"  {name} / {kind} / {batch.id}: {error}", file=sys.stderr)
                    continue
                usage += part_usage
                spent += settings.cost_usd(part_usage.input, part_usage.output)
                for item in ("pages", "documents", "documents_correct", "disturbed", "relocated"):
                    setattr(subtotal, item, getattr(subtotal, item) + getattr(m, item))
                subtotal.wrong.extend(f"{batch.id}/{entry}" for entry in m.wrong)
                rotation_wrong.extend(f"{batch.id}/{page}" for page in m.rotation_wrong)
                trace.append(
                    {
                        "with_setting": name,
                        "disturbance": kind,
                        "batch": batch.id,
                        "name": batch.name,
                        "measurement": asdict(m),
                        "input_tokens": part_usage.input,
                        "output_tokens": part_usage.output,
                        **details,
                    }
                )
                print(
                    f"  {batch.id} {kind}: {m.documents_correct}/{m.documents} documents, "
                    f"{len(m.rotation_wrong)} rotated wrongly, {m.pages} pages in {duration:.0f} s",
                    file=sys.stderr,
                )
            usd = settings.cost_usd(usage.input, usage.output)
            per_page = 100 * usd / subtotal.pages if subtotal.pages else 0.0
            lines.append(
                f"{name:<30}{kind:<11}{subtotal.pages:>7}{subtotal.disturbed:>8}{subtotal.relocated:>8}"
                f"{subtotal.documents:>6}{subtotal.documents_correct:>8}{len(rotation_wrong):>13}{usd:>9.4f}{per_page:>9.3f}"
            )
            if subtotal.wrong:
                lines.append(f"    documents not right (batch/first page): {', '.join(subtotal.wrong)}")
            if rotation_wrong:
                lines.append(f"    not upright (batch/page): {', '.join(rotation_wrong)}")

    print("\n".join(lines))
    print(f"\nSpent: {spent:.4f} $")
    if args.json:
        args.json.write_text(json.dumps(trace, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    # Log every request with its token counts: this shows which request hits a limit
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S", stream=sys.stderr)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    os.environ.setdefault("DATA_DIR", "/data")
    sys.exit(main())
