"""Scanner via eSCL (AirScan): read the state, start a job at the feeder, fetch pages one by one as JPEG.

eSCL is plain HTTP with small XML documents, it needs neither drivers nor SANE. Course of a scan:
POST /eSCL/ScanJobs (settings) → address of the job in the "Location" header → GET <job>/NextDocument per page
until the device reports 404 (feeder empty). The XML comes from your own device on the LAN and is read with the
standard library; ElementTree does not resolve external entities.
"""

from __future__ import annotations

import contextlib
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from .messages import M, Message

NS_SCAN = "http://schemas.hp.com/imaging/escl/2011/05/03"
NS_PWG = "http://www.pwg.org/schemas/2010/12/sm"
_NS = {"scan": NS_SCAN, "pwg": NS_PWG}

# A4 in three-hundredths of an inch, the unit of eSCL
A4_WIDTH = 2480
A4_HEIGHT = 3508

SOURCE_FEEDER = "feeder"
SOURCE_FLATBED = "flatbed"

FEEDER_EMPTY = "empty"
FEEDER_LOADED = "loaded"
FEEDER_JAM = "jam"
FEEDER_OPEN = "open"
FEEDER_RUNNING = "running"
FEEDER_UNKNOWN = "unknown"

_FEEDER = {
    "ScannerAdfEmpty": FEEDER_EMPTY,
    "ScannerAdfLoaded": FEEDER_LOADED,
    "ScannerAdfProcessing": FEEDER_RUNNING,
    "ScannerAdfJam": FEEDER_JAM,
    "ScannerAdfMispick": FEEDER_JAM,
    "ScannerAdfMultipickDetected": FEEDER_JAM,
    "ScannerAdfInputTrayFailed": FEEDER_JAM,
    "ScannerAdfInputTrayOverloaded": FEEDER_JAM,
    "ScannerAdfHatchOpen": FEEDER_OPEN,
}

# Kinds of errors the interface uses to pick the matching message and the matching buttons
OUTCOME_EMPTY = "empty"
OUTCOME_BUSY = "busy"
OUTCOME_JAM = "jam"
OUTCOME_UNREACHABLE = "unreachable"
OUTCOME_ERROR = "error"

MAX_RESPONSE_XML = 2 * 1024 * 1024
MAX_PAGE_BYTES = 60 * 1024 * 1024


class ScannerError(Exception):
    """The scanner did not react as expected. The message is meant for the user."""

    def __init__(self, outcome: str, message: Message) -> None:
        self.outcome = outcome
        super().__init__(message)


@dataclass(frozen=True)
class ScanSettings:
    """Settings for one scan pass."""

    color: bool = True
    dpi: int = 300
    source: str = SOURCE_FEEDER  # or SOURCE_FLATBED: one page from the flatbed


@dataclass(frozen=True)
class Capabilities:
    """What the scanner can do, as it reports in its eSCL capabilities."""

    model: str
    feeder: bool
    flatbed: bool
    resolutions: tuple[int, ...]
    color_modes: tuple[str, ...]
    capacity: int | None


@dataclass(frozen=True)
class ScannerState:
    """Current state of the scanner and its feeder."""

    ready: bool  # the device accepts a new job
    feeder: str  # one of the FEEDER_* constants
    raw: str  # state as the device names it, for logging and troubleshooting


@dataclass(frozen=True)
class JobState:
    """State of a scan job on the device."""

    condition: str  # Pending, Processing, Completed, Canceled, Aborted
    reasons: tuple[str, ...]
    pages: int


def _text(node: ET.Element | None, path: str) -> str:
    if node is None:
        return ""
    found = node.find(path, _NS)
    return (found.text or "").strip() if found is not None else ""


def settings_xml(e: ScanSettings) -> bytes:
    """Job for feeder or flatbed: A4, one-sided, one JPEG file per page."""
    color_mode = "RGB24" if e.color else "Grayscale8"
    source = "Platen" if e.source == SOURCE_FLATBED else "Feeder"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<scan:ScanSettings xmlns:scan="{NS_SCAN}" xmlns:pwg="{NS_PWG}">'
        "<pwg:Version>2.5</pwg:Version>"
        "<scan:Intent>Document</scan:Intent>"
        "<pwg:ScanRegions><pwg:ScanRegion>"
        f"<pwg:Height>{A4_HEIGHT}</pwg:Height>"
        "<pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits>"
        f"<pwg:Width>{A4_WIDTH}</pwg:Width>"
        "<pwg:XOffset>0</pwg:XOffset><pwg:YOffset>0</pwg:YOffset>"
        "</pwg:ScanRegion></pwg:ScanRegions>"
        f"<pwg:InputSource>{source}</pwg:InputSource>"
        f"<scan:ColorMode>{color_mode}</scan:ColorMode>"
        f"<scan:XResolution>{e.dpi}</scan:XResolution><scan:YResolution>{e.dpi}</scan:YResolution>"
        "<pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat>"
        "<scan:DocumentFormatExt>image/jpeg</scan:DocumentFormatExt>"
        "</scan:ScanSettings>"
    ).encode()


class ScannerClient:
    """Talks to exactly one device. Not meant for concurrent jobs (see jobs.Worker)."""

    WAIT_503_S = 2.0
    RETRIES_503 = 30

    def __init__(
        self,
        base_url: str,
        transport: httpx.BaseTransport | None = None,
        wait_for: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            # A page can take a while: the device only answers once the sheet has been fed and scanned
            timeout=httpx.Timeout(10.0, read=180.0),
            transport=transport,
            # Your own device on the LAN, often with a self-signed certificate
            verify=False,
        )
        self._wait = wait_for

    def close(self) -> None:
        """Closes the HTTP connections."""
        self._http.close()

    # --- HTTP and XML ------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            return self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as error:
            raise ScannerError(OUTCOME_UNREACHABLE, M("scanner.timeout")) from error
        except httpx.HTTPError as error:
            raise ScannerError(OUTCOME_UNREACHABLE, M("scanner.unreachable")) from error

    def _xml(self, path: str) -> ET.Element:
        reply = self._request("GET", path, timeout=10.0)
        if reply.status_code != 200:
            raise ScannerError(OUTCOME_ERROR, M("scanner.http", status=reply.status_code, path=path))
        if len(reply.content) > MAX_RESPONSE_XML:
            raise ScannerError(OUTCOME_ERROR, M("scanner.too_large"))
        try:
            return ET.fromstring(reply.content)
        except ET.ParseError as error:
            raise ScannerError(OUTCOME_ERROR, M("scanner.unreadable")) from error

    # --- Status ------------------------------------------------------------

    def capabilities(self) -> Capabilities:
        """Reads the capabilities of the device (feeder, flatbed, resolutions, colour modes)."""
        root = self._xml("/eSCL/ScannerCapabilities")
        feeder = root.find("scan:Adf/scan:AdfSimplexInputCaps", _NS)
        resolutions = sorted(
            {int(x.text) for x in (feeder.iterfind(".//scan:XResolution", _NS) if feeder is not None else []) if x.text}
        )
        color_modes = sorted(
            {x.text for x in (feeder.iterfind(".//scan:ColorMode", _NS) if feeder is not None else []) if x.text}
        )
        capacity = _text(root, "scan:Adf/scan:FeederCapacity")
        return Capabilities(
            model=_text(root, "pwg:MakeAndModel"),
            feeder=feeder is not None,
            flatbed=root.find("scan:Platen", _NS) is not None,
            resolutions=tuple(resolutions),
            color_modes=tuple(color_modes),
            capacity=int(capacity) if capacity.isdigit() else None,
        )

    def state(self) -> ScannerState:
        """Reads the current state of the device and its feeder."""
        root = self._xml("/eSCL/ScannerStatus")
        status = _text(root, "pwg:State")
        adf = _text(root, "scan:AdfState")
        return ScannerState(ready=status == "Idle", feeder=_FEEDER.get(adf, FEEDER_UNKNOWN), raw=f"{status}/{adf}")

    def job_state(self, job: str) -> JobState | None:
        """State of a job from the device's status list. None if the device does not list it (any more)."""
        root = self._xml("/eSCL/ScannerStatus")
        for info in root.iterfind("scan:Jobs/scan:JobInfo", _NS):
            if _text(info, "pwg:JobUri").rstrip("/") == job.rstrip("/"):
                pages = _text(info, "pwg:ImagesCompleted")
                return JobState(
                    condition=_text(info, "pwg:JobState"),
                    reasons=tuple(
                        g.text.strip() for g in info.iterfind("pwg:JobStateReasons/pwg:JobStateReason", _NS) if g.text
                    ),
                    pages=int(pages) if pages.isdigit() else 0,
                )
        return None

    # --- Scanning ----------------------------------------------------------

    def launch(self, scan_settings: ScanSettings) -> str:
        """Starts a job (feeder or flatbed) and returns its path (e.g. /eSCL/ScanJobs/1014)."""
        reply = self._request(
            "POST", "/eSCL/ScanJobs", content=settings_xml(scan_settings), headers={"Content-Type": "text/xml"}
        )
        if reply.status_code == 201:
            place = reply.headers.get("location", "")
            # The device often gives a full address (different port, https): only the path counts
            path = urlsplit(place).path.rstrip("/")
            if not path.startswith("/eSCL/ScanJobs/"):
                raise ScannerError(OUTCOME_ERROR, M("scanner.no_job"))
            return path
        if reply.status_code == 503:
            raise ScannerError(OUTCOME_BUSY, M("scanner.busy"))
        if reply.status_code == 409:
            # Mostly: no paper in the feeder. The state says it more precisely.
            device = self.state()
            if device.feeder == FEEDER_EMPTY:
                raise ScannerError(OUTCOME_EMPTY, M("scanner.no_paper"))
            if device.feeder in (FEEDER_JAM, FEEDER_OPEN):
                raise ScannerError(OUTCOME_JAM, feeder_message(device.feeder))
            raise ScannerError(OUTCOME_BUSY, M("scanner.not_accepting", condition=device.raw))
        raise ScannerError(OUTCOME_ERROR, M("scanner.refused", status=reply.status_code))

    def next_page(self, job: str) -> bytes | None:
        """Fetches the next page as JPEG. None if the job has ended (feeder empty, cancelled)."""
        for _ in range(self.RETRIES_503):
            reply = self._request("GET", f"{job}/NextDocument")
            if reply.status_code == 200:
                data = reply.content
                if not data.startswith(b"\xff\xd8"):
                    raise ScannerError(OUTCOME_ERROR, M("scanner.not_a_jpeg"))
                if len(data) > MAX_PAGE_BYTES:
                    raise ScannerError(OUTCOME_ERROR, M("scanner.image_too_large"))
                return data
            if reply.status_code in (404, 410):
                return None
            if reply.status_code == 503:
                # The device is still busy with the sheet
                self._wait(self.WAIT_503_S)
                continue
            raise ScannerError(OUTCOME_ERROR, M("scanner.page_http", status=reply.status_code))
        raise ScannerError(OUTCOME_BUSY, M("scanner.stays_busy"))

    def abort(self, job: str) -> None:
        """Cancels a job. Errors here do not matter: the job has usually ended already."""
        with contextlib.suppress(httpx.HTTPError):
            self._http.request("DELETE", job, timeout=10.0)


def feeder_message(feeder: str) -> Message:
    """User-facing text for a disturbed feeder."""
    if feeder == FEEDER_OPEN:
        return M("scanner.cover_open")
    return M("scanner.jam")
