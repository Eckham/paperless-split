"""Compares settings of the AI split on batches whose division into documents has already been confirmed.

Per setting (model, effort, image size) the pages of the batches are judged again and the split points
compared with those in state.json after the review. The script only reads the batches: it changes no batch
and records nothing in costs.json. Every run costs real API credit, though (upper limit: --max-usd).

Usage on the server (runs in the service's image, data mounted read-only):

    docker run --rm --env-file .env -e PYTHONPATH=/src \
        -v "$PWD":/src:ro -v "$PWD/data":/data:ro -w /src \
        ghcr.io/eckham/paperless-split python tools/compare_split.py \
        claude-sonnet-5-5:medium:1000 claude-haiku-5-5:medium:1000

Without settings only the current setup runs. --all also takes batches that are not imported yet
(their division is not confirmed). --json writes all verdicts to a file for reference.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from app import jobs, llm
from app.ai.splitter import AiError, Asker, AskFn, Usage, analyze
from app.config import Settings
from app.imaging import pdf_ops
from app.messages import LANGUAGES
from app.models import REASON_BLANK, REASON_SEPARATOR, Batch, BatchStatus


@dataclass
class Deviation:
    """Difference between the AI's suggestion and the confirmed division of a batch."""

    pages: int = 0  # pages judged
    boundaries: int = 0  # confirmed split points without the start of the batch
    missed: list[int] = field(default_factory=list)  # confirmed split point the AI did not set
    too_many: list[int] = field(default_factory=list)  # set by the AI, removed in the review
    separator_differs: list[int] = field(
        default_factory=list
    )  # removed as a separator sheet but not in the review (or vice versa)


def candidates(batch: Batch) -> list[int]:
    """IDs of the pages the AI gets to see: everything except the blank pages detected beforehand.

    Matches jobs.analyze_batch: there reset_split restores the separator sheets the AI removed, blank
    pages and pages deleted by the user stay removed.
    """
    clone = batch.model_copy(deep=True)
    jobs.reset_split(clone)
    return [s.id for s in clone.pages if not s.removed]


def evaluate(batch: Batch, verdicts: dict) -> Deviation:
    """Applies the verdicts as the service does and compares with the confirmed division in `batch`."""
    ids = candidates(batch)
    suggestion = batch.model_copy(deep=True)
    jobs.reset_split(suggestion)
    jobs.apply_verdicts(suggestion, ids, verdicts)

    wanted = {s.id: s for s in batch.pages}
    result = Deviation(pages=len(ids))
    first = True
    for page in suggestion.pages:
        if page.id not in ids:
            continue
        confirmed = wanted[page.id]
        expect_separator = confirmed.removed and confirmed.removed_reason == REASON_SEPARATOR
        is_separator = page.removed and page.removed_reason == REASON_SEPARATOR
        if expect_separator != is_separator:
            result.separator_differs.append(page.id)
        if confirmed.removed or page.removed:
            continue  # a removed page carries no split point
        if first:
            first = False  # the start of the batch is always a boundary
            continue
        if confirmed.doc_start:
            result.boundaries += 1
        if confirmed.doc_start and not page.doc_start:
            result.missed.append(page.id)
        if page.doc_start and not confirmed.doc_start:
            result.too_many.append(page.id)
    return result


def load_batches(data_dir: Path, include_all: bool, only: list[str]) -> list[Batch]:
    """Loads the batches to compare: imported ones, all with `include_all`, or only the IDs in `only`."""
    batch = []
    for file in sorted((data_dir / "batches").glob("*/state.json")):
        s = Batch.model_validate_json(file.read_text(encoding="utf-8"))
        if only and s.id not in only:
            continue
        if not include_all and not only and s.status != BatchStatus.IMPORTED:
            continue
        if any(page.removed and page.removed_reason not in (REASON_BLANK, REASON_SEPARATOR) for page in s.pages):
            print(f"  Note: {s.id} has manually deleted pages, they are not judged.", file=sys.stderr)
        batch.append(s)
    return batch


def asker_for(settings: Settings, data_dir: Path, batch: Batch) -> AskFn:
    """An AskFn that judges the candidate pages of `batch` with the given settings."""
    ids = candidates(batch)
    by_id = {s.id: s for s in batch.pages}

    def image_for(position: int) -> bytes:
        page = by_id[ids[position]]
        image = data_dir / "batches" / batch.id / "large" / f"{page.id:04d}.jpg"
        return pdf_ops.ai_image(image, settings.image_px, page.rotation, page.crop, page.stretch())

    # Prompts and reasons in the language of the run (--language, otherwise DEFAULT_LANGUAGE)
    language = settings.default_language
    prompt = settings.prompt("split_prompt", language)
    return Asker(llm.create(settings), settings.effort, prompt, image_for, language)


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


def main() -> int:
    """Runs the comparison and prints the results. Returns the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("scan_settings", nargs="*", help="model:effort:image size, e.g. claude-haiku-5-5::768")
    parser.add_argument("--all", action="store_true", help="also batches that are not imported yet")
    parser.add_argument("--batch", action="append", default=[], help="only this batch ID (may be given several times)")
    parser.add_argument("--max-usd", type=float, default=1.0, help="upper limit for the whole run (default 1 $)")
    parser.add_argument("--json", type=Path, help="write all verdicts and numbers to this file")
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
    header = f"{'Setting':<34}{'Pages':>7}{'Splits':>8}{'missed':>7}{'extra':>8}{'Separ.':>9}{'USD':>9}{'ct/page':>9}"
    lines = [header, "-" * len(header)]
    for text in args.scan_settings or [""]:
        settings = with_setting(base, text)
        name = f"{settings.model}:{settings.effort}:{settings.image_px}"
        subtotal = Deviation()
        usage = Usage()
        for batch in batch_list:
            ids = candidates(batch)
            if not ids:
                continue
            if spent >= args.max_usd:
                print(f"Upper limit of {args.max_usd} $ reached, aborting.", file=sys.stderr)
                break
            try:
                verdicts, part_usage = analyze(
                    len(ids), asker_for(settings, base.data_dir, batch), settings.window, settings.overlap
                )
            except AiError as error:
                print(f"  {name} / {batch.id}: {error}", file=sys.stderr)
                continue
            usage += part_usage
            spent += settings.cost_usd(part_usage.input, part_usage.output)
            a = evaluate(batch, verdicts)
            subtotal.pages += a.pages
            subtotal.boundaries += a.boundaries
            for item in ("missed", "too_many", "separator_differs"):
                getattr(subtotal, item).extend(f"{batch.id}/{page}" for page in getattr(a, item))
            trace.append(
                {
                    "with_setting": name,
                    "batch": batch.id,
                    "name": batch.name,
                    "deviation": asdict(a),
                    "input_tokens": part_usage.input,
                    "output_tokens": part_usage.output,
                    "verdicts": {ids[p]: u.model_dump(mode="json") for p, u in sorted(verdicts.items())},
                }
            )
        usd = settings.cost_usd(usage.input, usage.output)
        per_page = 100 * usd / subtotal.pages if subtotal.pages else 0.0
        lines.append(
            f"{name:<34}{subtotal.pages:>7}{subtotal.boundaries:>8}{len(subtotal.missed):>7}{len(subtotal.too_many):>8}"
            f"{len(subtotal.separator_differs):>9}{usd:>9.4f}{per_page:>9.3f}"
        )
        print(f"done: {name} ({usd:.4f} $)", file=sys.stderr)
        for title, listing in (
            ("missed", subtotal.missed),
            ("extra", subtotal.too_many),
            ("separator differs", subtotal.separator_differs),
        ):
            if listing:
                lines.append(f"    {title}: {', '.join(listing)}")

    print("\n".join(lines))
    print(f"\nSpent: {spent:.4f} $")
    if args.json:
        args.json.write_text(json.dumps(trace, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    os.environ.setdefault("DATA_DIR", "/data")
    sys.exit(main())
