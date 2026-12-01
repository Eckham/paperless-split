"""Shared helpers: test PDFs from drawn pages, settings and storage in a temporary directory."""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from pathlib import Path

import httpx
import pikepdf
import pytest
from PIL import Image, ImageDraw

from app.config import Settings
from app.scanner import ScannerClient
from app.store import Store

HEIGHT = 300


def page_image(width: int, empty: bool = False) -> Image.Image:
    """One page. The width serves as its identifier (200 + number), the content is a few black bars."""
    image = Image.new("RGB", (width, HEIGHT), "white")
    if not empty:
        pen = ImageDraw.Draw(image)
        for y in range(60, 240, 30):
            pen.rectangle((40, y, width - 40, y + 10), fill="black")
    return image


def make_pdf(path: Path, idents: list[int], empty: set[int] | None = None) -> Path:
    """PDF with one page per identifier. Page k is 200 + k points wide; identifiers in `empty` stay white."""
    empty = empty or set()
    images = [page_image(200 + k, k in empty) for k in idents]
    images[0].save(path, "PDF", save_all=True, append_images=images[1:], resolution=72.0)
    return path


def idents(path: Path) -> list[int]:
    """Reads the identifiers of the pages of a PDF back out (page width minus 200)."""
    with pikepdf.open(path) as pdf:
        return [round(float(page.mediabox[2]) - float(page.mediabox[0])) - 200 for page in pdf.pages]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        paperless_api_token="token",
        anthropic_api_key="sk-test",
        allowed_origins=("https://split.example.org",),
        paperless_public_url="https://paperless.example.org",
        tag_manual="paperless-gpt",
        tag_auto="paperless-gpt-auto",
        default_tag_mode="manual",
        model="claude-sonnet-5-5",
        effort="medium",
    )


@pytest.fixture
def store(settings: Settings) -> Store:
    return Store(settings.data_dir)


def create_batch(store: Store, tmp_path: Path, front: list[int], back: list[int], empty: set[int] | None = None):
    """Batch in mode "two passes" with files in the input directory, as after an upload."""
    batch = store.create("Ordner Test", "two_pass", True)
    input_dir = store.input_dir(batch.id)
    input_dir.mkdir()
    make_pdf(input_dir / "000.pdf", front, empty)
    make_pdf(input_dir / "001.pdf", back, empty)
    return batch


# --- Scanner ---------------------------------------------------------------

SCANNER_URL = "http://scanner.test"
_NS = 'xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm"'


def scan_jpeg(ident: int, gray: bool = False) -> bytes:
    """A scanned page as JPEG. The width in pixels is the identifier (200 + number)."""
    image = page_image(200 + ident)
    buffer = io.BytesIO()
    (image.convert("L") if gray else image).save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


def weak_evidence() -> bytes:
    """A white page with a small black field at the top left, like a till receipt on the flatbed.
    The field is at 10–18 % of the width and 9–12.5 % of the height and fills less than 0.5 % of the page."""
    image = Image.new("RGB", (400, 566), "white")
    ImageDraw.Draw(image).rectangle((40, 51, 71, 70), fill="black")
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def scan_idents(path: Path) -> list[int]:
    """Identifiers of the pages of a PDF made from scanned JPEGs (width of the embedded image minus 200)."""
    with pikepdf.open(path) as pdf:
        return [int(page.Resources.XObject.Im0.Width) - 200 for page in pdf.pages]


class FakeDevice:
    """Mimics the eSCL interface of a scanner the way an HP M277dw presents it.

    With an empty feeder the real device accepts the job (201) and aborts it itself; the fake does the same.
    """

    def __init__(self) -> None:
        self.feeder: list[bytes] = []
        self.flatbed: bytes | None = scan_jpeg(90)  # what lies on the flatbed; None = the device delivers nothing
        self.sources: list[str] = []  # InputSource of the jobs started
        self.status = "Idle"
        self.adf_forced: str | None = None  # overrides the state of the feeder, e.g. "ScannerAdfJam"
        self.jam_after: int | None = None  # paper jam after this many pages of a job have been delivered
        self.replies_503 = 0  # NextDocument reports "busy" this many times first
        self.after_page: Callable[[int], None] | None = None
        self.scan_jobs: dict[int, dict] = {}
        self.cancelled: list[int] = []
        self.scan_settings: list[str] = []
        self.wait_times: list[float] = []

    def load_paper(self, *idents: int, gray: bool = False) -> None:
        self.feeder.extend(scan_jpeg(k, gray) for k in idents)

    def client(self) -> ScannerClient:
        return ScannerClient(SCANNER_URL, transport=httpx.MockTransport(self._respond), wait_for=self.wait_times.append)

    def _adf(self) -> str:
        return self.adf_forced or ("ScannerAdfLoaded" if self.feeder else "ScannerAdfEmpty")

    def _status_xml(self) -> str:
        jobs = "".join(
            f"<scan:JobInfo><pwg:JobUri>/eSCL/ScanJobs/{no}</pwg:JobUri>"
            f"<pwg:ImagesCompleted>{a['pages']}</pwg:ImagesCompleted><pwg:JobState>{a['condition']}</pwg:JobState>"
            "<pwg:JobStateReasons>"
            + "".join(f"<pwg:JobStateReason>{g}</pwg:JobStateReason>" for g in a["reasons"])
            + "</pwg:JobStateReasons></scan:JobInfo>"
            for no, a in sorted(self.scan_jobs.items(), reverse=True)
        )
        return (
            f'<?xml version="1.0" encoding="UTF-8"?><scan:ScannerStatus {_NS}><pwg:Version>2.5</pwg:Version>'
            f"<pwg:State>{self.status}</pwg:State><scan:AdfState>{self._adf()}</scan:AdfState>"
            f"<scan:Jobs>{jobs}</scan:Jobs></scan:ScannerStatus>"
        )

    def _respond(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if method == "GET" and path == "/eSCL/ScannerStatus":
            return httpx.Response(200, text=self._status_xml(), headers={"Content-Type": "text/xml"})
        if method == "GET" and path == "/eSCL/ScannerCapabilities":
            return httpx.Response(200, text=CAPABILITIES_XML, headers={"Content-Type": "text/xml"})
        if method == "POST" and path == "/eSCL/ScanJobs":
            if self.status != "Idle":
                return httpx.Response(503)
            self.scan_settings.append(request.content.decode())
            source = re.search(r"<pwg:InputSource>(\w+)<", self.scan_settings[-1]).group(1)
            self.sources.append(source)
            no = 1000 + len(self.scan_jobs) + 1
            self.scan_jobs[no] = {"condition": "Processing", "reasons": [], "pages": 0, "flatbed": source == "Platen"}
            empty = self.flatbed is None if source == "Platen" else not self.feeder
            if empty:
                self.scan_jobs[no].update(condition="Aborted", reasons=["JobCanceledAtDevice"])
            return httpx.Response(201, headers={"Location": f"http://192.0.2.31:8080/eSCL/ScanJobs/{no}"})
        hit = re.fullmatch(r"/eSCL/ScanJobs/(\d+)(/NextDocument)?", path)
        if hit and int(hit.group(1)) in self.scan_jobs:
            no = int(hit.group(1))
            job = self.scan_jobs[no]
            if method == "DELETE" and not hit.group(2):
                self.cancelled.append(no)
                if job["condition"] == "Processing":
                    job.update(condition="Canceled", reasons=["JobCanceledByUser"])
                return httpx.Response(200)
            if method == "GET" and hit.group(2):
                return self._next(job)
        return httpx.Response(404)

    def _next(self, job: dict) -> httpx.Response:
        if job["condition"] != "Processing":
            return httpx.Response(404)
        if self.replies_503:
            self.replies_503 -= 1
            return httpx.Response(503)
        if job["flatbed"]:
            # The flatbed delivers exactly one page, after that the job is finished
            if job["pages"]:
                job.update(condition="Completed", reasons=["JobCompletedSuccessfully"])
                return httpx.Response(404)
            job["pages"] = 1
            return httpx.Response(200, content=self.flatbed, headers={"Content-Type": "image/jpeg"})
        if self.jam_after is not None and job["pages"] >= self.jam_after:
            self.jam_after, self.adf_forced = None, "ScannerAdfJam"
            job.update(condition="Aborted", reasons=["JobCanceledAtDevice"])
            return httpx.Response(404)
        if not self.feeder:
            job.update(condition="Completed", reasons=["JobCompletedSuccessfully"])
            return httpx.Response(404)
        data = self.feeder.pop(0)
        job["pages"] += 1
        if self.after_page:
            self.after_page(job["pages"])
        return httpx.Response(200, content=data, headers={"Content-Type": "image/jpeg"})


CAPABILITIES_XML = (
    f'<?xml version="1.0" encoding="UTF-8"?><scan:ScannerCapabilities {_NS}><pwg:Version>2.5</pwg:Version>'
    "<pwg:MakeAndModel>HP Color LaserJet MFP M277dw</pwg:MakeAndModel>"
    "<scan:Platen><scan:PlatenInputCaps><scan:SettingProfiles><scan:SettingProfile>"
    "<scan:SupportedResolutions><scan:DiscreteResolutions><scan:DiscreteResolution>"
    "<scan:XResolution>1200</scan:XResolution><scan:YResolution>1200</scan:YResolution>"
    "</scan:DiscreteResolution></scan:DiscreteResolutions></scan:SupportedResolutions>"
    "</scan:SettingProfile></scan:SettingProfiles></scan:PlatenInputCaps></scan:Platen>"
    "<scan:Adf><scan:AdfSimplexInputCaps><scan:SettingProfiles><scan:SettingProfile><scan:ColorModes>"
    "<scan:ColorMode>RGB24</scan:ColorMode><scan:ColorMode>Grayscale8</scan:ColorMode></scan:ColorModes>"
    "<scan:SupportedResolutions><scan:DiscreteResolutions>"
    + "".join(
        f"<scan:DiscreteResolution><scan:XResolution>{d}</scan:XResolution><scan:YResolution>{d}</scan:YResolution>"
        "</scan:DiscreteResolution>"
        for d in (75, 200, 300)
    )
    + "</scan:DiscreteResolutions></scan:SupportedResolutions></scan:SettingProfile></scan:SettingProfiles>"
    "</scan:AdfSimplexInputCaps><scan:FeederCapacity>50</scan:FeederCapacity></scan:Adf></scan:ScannerCapabilities>"
)


@pytest.fixture
def device() -> FakeDevice:
    return FakeDevice()
