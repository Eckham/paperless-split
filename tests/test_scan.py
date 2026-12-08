"""Scanning: bundle logic, passes at the (simulated) device, PDF from the scanned pages."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

import pikepdf
import pytest
from PIL import Image

from app import jobs
from app.config import Settings
from app.imaging import pdf_ops
from app.models import Batch, BatchStatus, Bundle, ScanRun, ScanState, scan_begin, scan_obstacle
from app.scanner import OUTCOME_BUSY, OUTCOME_EMPTY, OUTCOME_JAM
from app.store import BatchMissing, Store
from tests.conftest import FakeDevice, scan_idents, scan_jpeg, weak_evidence


def scan_batch(store: Store, mode: str = "two_pass", **scan) -> str:
    batch = store.create("Ordner Rente 2015", mode, True)
    batch.source = "scanner"
    batch.status = BatchStatus.SCAN
    batch.scan = ScanState(**scan)
    store.save(batch)
    return batch.id


def do_scan(store: Store, settings: Settings, device: FakeDevice, sid: str, side: str) -> ScanRun:
    """One pass as the API schedules it: determine the bundle, mark the run, scan."""
    with store.edit(sid) as batch:
        scan_begin(batch, side)
        batch.scan.run = ScanRun(side=side, running=True)
    client = device.client()
    jobs.scan_side(store, settings, client, sid)
    client.close()
    return store.load(sid).scan.run


def bundle(store: Store, sid: str) -> list[tuple[int, int]]:
    return [(b.front, b.back) for b in store.load(sid).scan.bundles]


# --- Bundle logic ----------------------------------------------------------


def batch_with(mode: str, *pairs: tuple[int, int]) -> Batch:
    return Batch(
        id="0" * 12,
        name="x",
        mode=mode,
        created="2026-11-17T12:00:00+01:00",
        status=BatchStatus.SCAN,
        scan=ScanState(bundles=[Bundle(front=v, back=h) for v, h in pairs]),
    )


def test_front_sides_start_a_new_bundle_or_append() -> None:
    assert scan_begin(batch_with("two_pass"), "front") == 1
    assert scan_begin(batch_with("two_pass", (5, 0)), "front") == 1  # continue scanning, e.g. after a paper jam
    assert scan_begin(batch_with("two_pass", (0, 0)), "front") == 1  # empty bundle after "feeder empty"
    assert scan_begin(batch_with("two_pass", (5, 5)), "front") == 2
    assert scan_begin(batch_with("single", (5, 0)), "front") == 2  # one-sided: every pass is a bundle
    with pytest.raises(ValueError, match="passen nicht zusammen"):
        scan_begin(batch_with("two_pass", (5, 4)), "front")


def test_back_sides_belong_to_the_last_bundle() -> None:
    assert scan_begin(batch_with("two_pass", (5, 5), (3, 0)), "back") == 2
    assert scan_begin(batch_with("two_pass", (3, 2)), "back") == 1  # one is still missing
    with pytest.raises(ValueError, match="zuerst die Vorderseiten"):
        scan_begin(batch_with("two_pass"), "back")
    with pytest.raises(ValueError, match="schon so viele"):
        scan_begin(batch_with("two_pass", (3, 3)), "back")
    with pytest.raises(ValueError, match="einseitig"):
        scan_begin(batch_with("single", (3, 0)), "back")


def test_obstacles_before_finishing() -> None:
    assert scan_obstacle(batch_with("two_pass", (5, 5), (2, 2))) is None
    assert scan_obstacle(batch_with("single", (5, 0))) is None
    assert scan_obstacle(batch_with("two_pass", (5, 5), (0, 0))) is None  # an empty bundle is dropped on finishing
    assert "keine Seite" in str(scan_obstacle(batch_with("two_pass")))
    assert "Bündel 2 ist unvollständig: 3 Vorderseiten, 2 Rückseiten" in str(
        scan_obstacle(batch_with("two_pass", (5, 5), (3, 2)))
    )
    running = batch_with("two_pass", (5, 5))
    running.scan.run.running = True
    assert "läuft noch" in str(scan_obstacle(running))


def test_order_within_the_bundle() -> None:
    front, back = [Path("v1"), Path("v2"), Path("v3")], [Path("r3"), Path("r2"), Path("r1")]
    names = [p.name for p in jobs.scan_order(front, back, back_reversed=True)]
    assert names == ["v1", "r1", "v2", "r2", "v3", "r3"]
    names = [p.name for p in jobs.scan_order(front, back[::-1], back_reversed=False)]
    assert names == ["v1", "r1", "v2", "r2", "v3", "r3"]
    with pytest.raises(pdf_ops.PageCountError):
        jobs.scan_order(front, back[:2], back_reversed=True)


# --- PDF from JPEGs --------------------------------------------------------


def test_pdf_from_jpegs_embeds_the_images_unchanged(tmp_path: Path) -> None:
    data = [scan_jpeg(1), scan_jpeg(2, gray=True)]
    files = []
    for i, d in enumerate(data):
        files.append(tmp_path / f"{i}.jpg")
        files[-1].write_bytes(d)
    dest = tmp_path / "aus" / "scan.pdf"
    assert pdf_ops.pdf_from_jpegs(files, 100, dest) == 2
    with pikepdf.open(dest) as pdf:
        for page, raw, width in zip(pdf.pages, data, (201, 202), strict=True):
            image = page.Resources.XObject.Im0
            assert image.read_raw_bytes() == raw  # not re-encoded
            assert image.Filter == pikepdf.Name.DCTDecode
            # 100 dpi: pixels * 72 / 100 points
            assert [float(x) for x in page.mediabox] == pytest.approx([0, 0, width * 0.72, 300 * 0.72])
        assert pdf.pages[0].Resources.XObject.Im0.ColorSpace == pikepdf.Name.DeviceRGB
        assert pdf.pages[1].Resources.XObject.Im0.ColorSpace == pikepdf.Name.DeviceGray
    assert pdf_ops.page_count(dest) == 2

    # The PDF can be rendered and shows the content of the page (black bars on white)
    rendered: list[Image.Image] = []
    pdf_ops.render_pages(dest, lambda _, image: rendered.append(image), long_edge=300)
    assert len(rendered) == 2
    width, height = rendered[0].size
    assert rendered[0].getpixel((width // 2, round(height * 65 / 300)))[0] < 80
    assert rendered[0].getpixel((width // 2, round(height * 20 / 300)))[0] > 200


def test_pdf_from_jpegs_rejects_anything_else(tmp_path: Path) -> None:
    with pytest.raises(pdf_ops.PdfInputError, match="keine gescannten Seiten"):
        pdf_ops.pdf_from_jpegs([], 300, tmp_path / "leer.pdf")
    png = tmp_path / "bild.jpg"
    Image.new("RGB", (10, 10)).save(png, "PNG")
    with pytest.raises(pdf_ops.PdfInputError, match="kein JPEG"):
        pdf_ops.pdf_from_jpegs([png], 300, tmp_path / "x.pdf")
    broken = tmp_path / "kaputt.jpg"
    broken.write_bytes(b"\xff\xd8 kein Bild")
    with pytest.raises(pdf_ops.PdfInputError, match="nicht lesbar"):
        pdf_ops.pdf_from_jpegs([broken], 300, tmp_path / "x.pdf")


# --- Passes at the device --------------------------------------------------


def test_pass_saves_pages_and_thumbnails(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store, color=False, dpi=200)
    device.load_paper(1, 3, 5)
    run = do_scan(store, settings, device, sid, "front")
    assert (run.running, run.outcome, run.message) == (False, "", "")
    assert bundle(store, sid) == [(3, 0)]
    assert "Grayscale8" in device.scan_settings[0] and "<scan:XResolution>200<" in device.scan_settings[0]
    for no, ident in enumerate((1, 3, 5), start=1):
        assert store.scan_image(sid, 1, "front", no).read_bytes() == scan_jpeg(ident)
        with Image.open(store.scan_image(sid, 1, "front", no, "thumb")) as small:
            assert small.format == "JPEG" and max(small.size) <= jobs.SCAN_THUMB_PX
    assert device.cancelled == []


def test_empty_feeder_starts_no_job(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    run = do_scan(store, settings, device, sid, "front")
    assert run.outcome == OUTCOME_EMPTY and "kein Papier" in str(run.message) and not run.running
    assert device.scan_jobs == {}
    assert bundle(store, sid) == [(0, 0)]
    # The next attempt uses the same, still empty bundle
    device.load_paper(1)
    assert do_scan(store, settings, device, sid, "front").outcome == ""
    assert bundle(store, sid) == [(1, 0)]


def test_device_feeds_nothing(store: Store, settings: Settings, device: FakeDevice) -> None:
    # The feeder reports paper, but the device aborts the job itself (this is how the M277dw behaves)
    sid = scan_batch(store)
    device.adf_forced = "ScannerAdfLoaded"
    run = do_scan(store, settings, device, sid, "front")
    assert run.outcome == OUTCOME_EMPTY and "kein Blatt eingezogen" in str(run.message)


def test_busy_and_problem_before_the_start(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1)
    device.status = "Processing"
    assert do_scan(store, settings, device, sid, "front").outcome == OUTCOME_BUSY
    device.status, device.adf_forced = "Idle", "ScannerAdfHatchOpen"
    run = do_scan(store, settings, device, sid, "front")
    assert run.outcome == OUTCOME_JAM and "Klappe" in str(run.message)
    assert device.scan_jobs == {} and bundle(store, sid) == [(0, 0)]


def test_paper_jam_and_continue_scanning(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1, 3, 5, 7)
    device.jam_after = 2
    run = do_scan(store, settings, device, sid, "front")
    assert run.outcome == OUTCOME_JAM and "Papierstau" in str(run.message)
    assert bundle(store, sid) == [(2, 0)]
    device.adf_forced = None  # jam cleared, the remaining sheets are back in the feeder
    assert do_scan(store, settings, device, sid, "front").outcome == ""
    assert bundle(store, sid) == [(4, 0)]
    assert store.scan_image(sid, 1, "front", 4).read_bytes() == scan_jpeg(7)


def test_cancel_takes_effect_after_the_current_page(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1, 3, 5)

    def request_cancel(page: int) -> None:
        if page == 2:
            with store.edit(sid) as batch:
                batch.scan.run.cancel = True

    device.after_page = request_cancel
    run = do_scan(store, settings, device, sid, "front")
    assert (run.outcome, run.cancel, run.running) == (jobs.OUTCOME_CANCELLED, False, False)
    assert bundle(store, sid) == [(2, 0)]
    assert device.cancelled == [1001] and len(device.feeder) == 1


def test_page_limit(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1, 3, 5)
    run = do_scan(store, replace(settings, max_pages=2), device, sid, "front")
    assert run.outcome == jobs.OUTCOME_LIMIT and "2 Seiten" in str(run.message)
    assert bundle(store, sid) == [(2, 0)] and device.cancelled == [1001]


def test_deleted_batch_aborts_the_job(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1, 3, 5)
    device.after_page = lambda page: store.delete(sid) if page == 1 else None
    with pytest.raises(BatchMissing):
        do_scan(store, settings, device, sid, "front")
    assert device.cancelled == [1001]


def test_without_a_scheduled_run_nothing_happens(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1)
    jobs.scan_side(store, settings, device.client(), sid)
    assert device.scan_jobs == {} and bundle(store, sid) == []


def test_discard(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1, 3)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(4)
    do_scan(store, settings, device, sid, "back")
    assert bundle(store, sid) == [(2, 1)]

    jobs.discard_scan(store, sid, "back")
    assert bundle(store, sid) == [(2, 0)]
    assert not store.scan_side_dir(sid, 1, "back").exists() and store.scan_image(sid, 1, "front", 2).exists()

    jobs.discard_scan(store, sid, "bundle")
    assert bundle(store, sid) == [] and not store.scan_side_dir(sid, 1, "front").exists()
    with pytest.raises(ValueError, match="kein Bündel"):
        jobs.discard_scan(store, sid, "bundle")

    with store.edit(sid) as batch:
        batch.scan.bundles.append(Bundle(front=1))
        batch.scan.run.running = True
    with pytest.raises(ValueError, match="läuft noch"):
        jobs.discard_scan(store, sid, "bundle")


# --- From the scan to the preparation ---------------------------------------


def finish(store: Store, sid: str) -> None:
    """What the API does on "Done, analyse"."""
    with store.edit(sid) as batch:
        assert scan_obstacle(batch) is None
        batch.source_pages = [b.front + b.back for b in batch.scan.bundles]
        batch.status = BatchStatus.PREPARING


def test_two_bundles_two_sided_up_to_the_analysis(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    # Bundle 1: three sheets. After turning over, the back side of the last sheet comes first.
    device.load_paper(1, 3, 5)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(6, 4, 2)
    do_scan(store, settings, device, sid, "back")
    # Bundle 2: two sheets
    device.load_paper(7, 9)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(10, 8)
    do_scan(store, settings, device, sid, "back")
    assert bundle(store, sid) == [(3, 3), (2, 2)]

    finish(store, sid)
    jobs.prepare(store, settings, sid)
    batch = store.load(sid)
    assert batch.status == BatchStatus.ANALYZING and batch.error == ""
    assert scan_idents(store.merged(sid)) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert [s.id for s in batch.pages] == list(range(1, 11))
    assert batch.source_pages == [6, 4]
    assert not store.scan_dir(sid).exists() and not store.input_dir(sid).exists()
    assert store.image(sid, 10, "thumb").is_file() and store.image(sid, 10, "large").is_file()


def test_single_sided_concatenates_the_passes(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store, "single")
    device.load_paper(1, 2)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(3)
    do_scan(store, settings, device, sid, "front")
    assert bundle(store, sid) == [(2, 0), (1, 0)]
    finish(store, sid)
    jobs.prepare(store, settings, sid)
    assert scan_idents(store.merged(sid)) == [1, 2, 3]


def test_unequal_page_count_is_noticed_in_preparation_at_the_latest(
    store: Store, settings: Settings, device: FakeDevice
) -> None:
    sid = scan_batch(store)
    device.load_paper(1, 3)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(4)
    do_scan(store, settings, device, sid, "back")
    with store.edit(sid) as batch:
        assert "unvollständig" in str(scan_obstacle(batch))
        batch.status = BatchStatus.PREPARING  # bypassing the API's validation
    jobs.prepare(store, settings, sid)
    batch = store.load(sid)
    assert batch.status == BatchStatus.FAILED and "Vorderseiten: 2 Seiten, Rückseiten: 1 Seiten" in str(batch.error)


# --- Worker ----------------------------------------------------------------


def test_worker_scans_one_batch_at_a_time(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1, 3)
    proceed = threading.Event()
    device.after_page = lambda page: proceed.wait(5) if page == 1 else None
    worker = jobs.Worker(settings, store, scanner_factory=device.client)
    worker.start()
    try:
        with store.edit(sid) as batch:
            scan_begin(batch, "front")
            assert worker.schedule_scan(sid)
            batch.scan.run = ScanRun(side="front", running=True)
        assert worker.scan_batch() == sid
        assert not worker.schedule_scan("f" * 12)  # the scanner is taken
        proceed.set()
        for _ in range(200):
            if worker.scan_batch() is None:
                break
            threading.Event().wait(0.05)
        assert worker.scan_batch() is None
        assert bundle(store, sid) == [(2, 0)] and not store.load(sid).scan.run.running
    finally:
        proceed.set()
        worker.stop()


def test_restart_marks_a_running_scan_as_interrupted(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    with store.edit(sid) as batch:
        batch.scan.bundles.append(Bundle(front=4))
        batch.scan.run = ScanRun(side="front", running=True, cancel=True)
    worker = jobs.Worker(settings, store, scanner_factory=device.client)
    worker.start()
    worker.stop()
    run = store.load(sid).scan.run
    assert (run.running, run.cancel, run.outcome) == (False, False, jobs.OUTCOME_CANCELLED)
    assert "Neustart" in str(run.message) and bundle(store, sid) == [(4, 0)]


# --- Settings --------------------------------------------------------------


def test_scanner_settings_from_the_environment() -> None:
    without = Settings.from_env({})
    assert (without.scanner_url, without.scan_dpi, without.scan_color) == ("", 300, True)
    with_scanner = Settings.from_env({"SCANNER_URL": " http://192.0.2.31/ ", "SCAN_DPI": "200", "SCAN_COLOR": "Grau"})
    assert (with_scanner.scanner_url, with_scanner.scan_dpi, with_scanner.scan_color) == (
        "http://192.0.2.31",
        200,
        False,
    )
    with pytest.raises(ValueError, match="SCAN_DPI"):
        Settings.from_env({"SCAN_DPI": "600"})
    with pytest.raises(ValueError, match="SCAN_COLOR"):
        Settings.from_env({"SCAN_COLOR": "bunt"})


# --- Flatbed ---------------------------------------------------------------


def scan_flatbed(store: Store, settings: Settings, device: FakeDevice, sid: str, image: bytes | None = None) -> ScanRun:
    """One page from the flatbed as the API schedules it."""
    if image is not None:
        device.flatbed = image
    with store.edit(sid) as batch:
        scan_begin(batch, "front", "flatbed")
        batch.scan.run = ScanRun(side="front", source="flatbed", running=True)
    client = device.client()
    jobs.scan_side(store, settings, client, sid)
    client.close()
    return store.load(sid).scan.run


def flatbed_bundle(*pairs: tuple[int, int, bool]) -> Batch:
    batch = batch_with("two_pass")
    batch.scan.bundles = [Bundle(front=v, back=h, flatbed=g) for v, h, g in pairs]
    return batch


def test_flatbed_pages_append_to_the_last_flatbed_bundle() -> None:
    assert scan_begin(batch_with("two_pass"), "front", "flatbed") == 1
    assert scan_begin(flatbed_bundle((3, 0, True)), "front", "flatbed") == 1  # reading order continues
    after_feeder = flatbed_bundle((5, 5, False))
    assert scan_begin(after_feeder, "front", "flatbed") == 2 and after_feeder.scan.bundles[1].flatbed
    empty = flatbed_bundle((5, 5, False), (0, 0, False))  # empty bundle after "feeder empty"
    assert scan_begin(empty, "front", "flatbed") == 2 and empty.scan.bundles[1].flatbed
    with pytest.raises(ValueError, match="noch nicht vollständig"):
        scan_begin(flatbed_bundle((5, 0, False)), "front", "flatbed")
    with pytest.raises(ValueError, match="Lesereihenfolge"):
        scan_begin(flatbed_bundle((3, 0, True)), "back", "flatbed")


def test_feeder_after_a_flatbed_bundle() -> None:
    batch = flatbed_bundle((3, 0, True))
    assert batch.scan.bundles[0].is_complete("two_pass")  # a flatbed bundle needs no back sides
    assert scan_obstacle(batch) is None
    assert scan_begin(batch, "front") == 2 and not batch.scan.bundles[1].flatbed
    with pytest.raises(ValueError, match="keine Rückseiten"):
        scan_begin(flatbed_bundle((3, 0, True)), "back")
    empty = flatbed_bundle((0, 0, True))
    assert scan_begin(empty, "front") == 1 and not empty.scan.bundles[0].flatbed  # an empty bundle switches the source


def test_mixed_batch_from_feeder_and_flatbed(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1, 3)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(4, 2)
    do_scan(store, settings, device, sid, "back")
    # Two pages from the flatbed in reading order although the feeder is empty
    assert scan_flatbed(store, settings, device, sid, scan_jpeg(5)).outcome == ""
    assert scan_flatbed(store, settings, device, sid, scan_jpeg(6)).outcome == ""
    device.load_paper(7)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(8)
    do_scan(store, settings, device, sid, "back")
    batch = store.load(sid)
    assert [(b.front, b.back, b.flatbed) for b in batch.scan.bundles] == [(2, 2, False), (2, 0, True), (1, 1, False)]
    assert device.sources == ["Feeder", "Feeder", "Platen", "Platen", "Feeder", "Feeder"]
    assert jobs.scan_pages(batch)[1] == [(2, "front", 1), (2, "front", 2)]  # not interleaved

    finish(store, sid)
    jobs.prepare(store, settings, sid)
    assert store.load(sid).status == BatchStatus.ANALYZING
    assert scan_idents(store.merged(sid)) == [1, 2, 3, 4, 5, 6, 7, 8]


def test_flatbed_problems(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.status = "Processing"
    assert scan_flatbed(store, settings, device, sid).outcome == OUTCOME_BUSY
    device.status, device.flatbed = "Idle", None
    run = scan_flatbed(store, settings, device, sid)
    assert run.outcome == jobs.OUTCOME_ERROR and "Vorlagenglas" in str(run.message)
    assert bundle(store, sid) == [(0, 0)]
    # A paper jam in the feeder does not hinder the flatbed
    device.adf_forced = "ScannerAdfJam"
    assert scan_flatbed(store, settings, device, sid, scan_jpeg(1)).outcome == ""
    assert bundle(store, sid) == [(1, 0)]


def test_discard_last_flatbed_page(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    scan_flatbed(store, settings, device, sid, scan_jpeg(1))
    scan_flatbed(store, settings, device, sid, scan_jpeg(2))
    with store.edit(sid) as batch:
        batch.scan.crops = {"1/front/1": [0.1, 0.1, 0.5, 0.5], "1/front/2": [0.2, 0.2, 0.6, 0.6]}
    jobs.discard_scan(store, sid, "page")
    batch = store.load(sid)
    assert bundle(store, sid) == [(1, 0)] and batch.scan.crops == {"1/front/1": [0.1, 0.1, 0.5, 0.5]}
    assert store.scan_image(sid, 1, "front", 1).exists() and not store.scan_image(sid, 1, "front", 2).exists()
    assert not store.scan_image(sid, 1, "front", 2, "thumb").exists()
    jobs.discard_scan(store, sid, "page")
    assert bundle(store, sid) == [] and store.load(sid).scan.crops == {}

    device.load_paper(1)
    do_scan(store, settings, device, sid, "front")
    with pytest.raises(ValueError, match="Vorlagenglas"):
        jobs.discard_scan(store, sid, "page")  # that does not exist in a feeder bundle


def test_discard_takes_the_crops_along(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    device.load_paper(1, 3)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(4, 2)
    do_scan(store, settings, device, sid, "back")
    device.load_paper(5)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(6)
    do_scan(store, settings, device, sid, "back")
    crop_one = [0.1, 0.1, 0.5, 0.5]
    with store.edit(sid) as batch:
        batch.scan.crops = {"1/front/1": crop_one, "2/front/1": crop_one, "2/back/1": crop_one}
    jobs.discard_scan(store, sid, "back")
    assert store.load(sid).scan.crops == {"1/front/1": crop_one, "2/front/1": crop_one}
    jobs.discard_scan(store, sid, "bundle")
    assert store.load(sid).scan.crops == {"1/front/1": crop_one}


def test_crop_from_the_scan_view_arrives_in_the_review(store: Store, settings: Settings, device: FakeDevice) -> None:
    sid = scan_batch(store)
    # Bundle 1 two-sided: back side 1 belongs to the last sheet, i.e. to page 4 of the finished PDF
    device.load_paper(1, 3)
    do_scan(store, settings, device, sid, "front")
    device.load_paper(4, 2)
    do_scan(store, settings, device, sid, "back")
    # Bundle 2 from the flatbed: two till receipts, only the first is cropped
    scan_flatbed(store, settings, device, sid, weak_evidence())
    scan_flatbed(store, settings, device, sid, weak_evidence())
    around_field = [0.05, 0.05, 0.25, 0.2]
    with store.edit(sid) as batch:
        batch.scan.crops = {"1/back/1": [0.1, 0.1, 0.9, 0.9], "2/front/1": around_field}
    finish(store, sid)
    jobs.prepare(store, settings, sid)

    pages = store.load(sid).pages
    assert [s.crop for s in pages] == [None, None, None, [0.1, 0.1, 0.9, 0.9], around_field, None]
    # Blank is what is blank within the crop: the cropped receipt stays, the other counts as a blank page
    assert [s.removed for s in pages[4:]] == [False, True]
    assert pages[4].dark_ratio > 0.05 > settings.blank_threshold > pages[5].dark_ratio
