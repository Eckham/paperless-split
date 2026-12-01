from __future__ import annotations

import xml.etree.ElementTree as ET

import httpx
import pytest

from app.scanner import (
    FEEDER_EMPTY,
    FEEDER_JAM,
    FEEDER_LOADED,
    NS_PWG,
    NS_SCAN,
    OUTCOME_BUSY,
    OUTCOME_EMPTY,
    OUTCOME_ERROR,
    OUTCOME_JAM,
    OUTCOME_UNREACHABLE,
    ScannerClient,
    ScannerError,
    ScanSettings,
    settings_xml,
)
from tests.conftest import SCANNER_URL, FakeDevice


def test_settings_xml() -> None:
    root = ET.fromstring(settings_xml(ScanSettings(color=False, dpi=200)))
    assert root.tag == f"{{{NS_SCAN}}}ScanSettings"
    assert root.findtext(f"{{{NS_PWG}}}InputSource") == "Feeder"
    assert root.findtext(f"{{{NS_SCAN}}}ColorMode") == "Grayscale8"
    assert root.findtext(f"{{{NS_SCAN}}}XResolution") == root.findtext(f"{{{NS_SCAN}}}YResolution") == "200"
    assert root.findtext(f"{{{NS_PWG}}}DocumentFormat") == "image/jpeg"
    region = root.find(f"{{{NS_PWG}}}ScanRegions/{{{NS_PWG}}}ScanRegion")
    assert (region.findtext(f"{{{NS_PWG}}}Width"), region.findtext(f"{{{NS_PWG}}}Height")) == ("2480", "3508")
    assert b"RGB24" in settings_xml(ScanSettings())
    assert b"<pwg:InputSource>Platen</pwg:InputSource>" in settings_xml(ScanSettings(source="flatbed"))


def test_capabilities_only_from_the_feeder(device: FakeDevice) -> None:
    f = device.client().capabilities()
    assert f.model == "HP Color LaserJet MFP M277dw"
    assert f.feeder and f.flatbed and f.capacity == 50
    assert f.resolutions == (75, 200, 300)  # only the flatbed can do 1200 dpi
    assert f.color_modes == ("Grayscale8", "RGB24")


def test_state(device: FakeDevice) -> None:
    client = device.client()
    assert client.state().feeder == FEEDER_EMPTY and client.state().ready
    device.load_paper(1)
    assert client.state().feeder == FEEDER_LOADED
    device.adf_forced, device.status = "ScannerAdfJam", "Processing"
    condition = client.state()
    assert condition.feeder == FEEDER_JAM and not condition.ready
    assert condition.raw == "Processing/ScannerAdfJam"


def test_scan_delivers_pages_until_the_feeder_is_empty(device: FakeDevice) -> None:
    device.load_paper(1, 2, 3)
    client = device.client()
    job = client.launch(ScanSettings())
    assert job == "/eSCL/ScanJobs/1001"  # only the path, even if the device names port 8080
    pages = []
    while (data := client.next_page(job)) is not None:
        pages.append(data)
    assert len(pages) == 3 and all(s.startswith(b"\xff\xd8") for s in pages)
    state = client.job_state(job)
    assert (state.condition, state.reasons, state.pages) == ("Completed", ("JobCompletedSuccessfully",), 3)
    assert client.job_state("/eSCL/ScanJobs/77") is None


def test_503_while_fetching_is_waited_out(device: FakeDevice) -> None:
    device.load_paper(1)
    device.replies_503 = 2
    client = device.client()
    job = client.launch(ScanSettings())
    assert client.next_page(job) is not None
    assert device.wait_times == [ScannerClient.WAIT_503_S] * 2


def test_permanently_busy_while_fetching(device: FakeDevice) -> None:
    device.load_paper(1)
    client = device.client()
    job = client.launch(ScanSettings())
    device.replies_503 = 10_000
    with pytest.raises(ScannerError) as error:
        client.next_page(job)
    assert error.value.outcome == OUTCOME_BUSY


def test_busy_device_rejects_the_job(device: FakeDevice) -> None:
    device.status = "Processing"
    with pytest.raises(ScannerError) as error:
        device.client().launch(ScanSettings())
    assert error.value.outcome == OUTCOME_BUSY


def test_cancel(device: FakeDevice) -> None:
    device.load_paper(1, 2)
    client = device.client()
    job = client.launch(ScanSettings())
    client.next_page(job)
    client.abort(job)
    assert device.cancelled == [1001]
    assert client.next_page(job) is None
    assert client.job_state(job).condition == "Canceled"


def _client(reply) -> ScannerClient:
    return ScannerClient(SCANNER_URL, transport=httpx.MockTransport(reply), wait_for=lambda _: None)


def test_409_is_explained_by_the_state() -> None:
    def respond(adf: str):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                return httpx.Response(409)
            return httpx.Response(
                200,
                text=f'<s:ScannerStatus xmlns:s="{NS_SCAN}" xmlns:p="{NS_PWG}"><p:State>Idle</p:State>'
                f"<s:AdfState>{adf}</s:AdfState></s:ScannerStatus>",
            )

        return handler

    cases = (
        ("ScannerAdfEmpty", OUTCOME_EMPTY),
        ("ScannerAdfHatchOpen", OUTCOME_JAM),
        ("ScannerAdfLoaded", OUTCOME_BUSY),
    )
    for adf, kind in cases:
        with pytest.raises(ScannerError) as error:
            _client(respond(adf)).launch(ScanSettings())
        assert error.value.outcome == kind


def test_unexpected_responses() -> None:
    with pytest.raises(ScannerError) as error:
        _client(lambda _: httpx.Response(201)).launch(ScanSettings())  # without Location
    assert error.value.outcome == OUTCOME_ERROR
    with pytest.raises(ScannerError) as error:
        _client(lambda _: httpx.Response(200, content=b"%PDF-1.4")).next_page("/eSCL/ScanJobs/1")
    assert error.value.outcome == OUTCOME_ERROR
    with pytest.raises(ScannerError) as error:
        _client(lambda _: httpx.Response(200, text="<kaputt")).state()
    assert error.value.outcome == OUTCOME_ERROR
    with pytest.raises(ScannerError) as error:
        _client(lambda _: httpx.Response(500)).next_page("/eSCL/ScanJobs/1")
    assert error.value.outcome == OUTCOME_ERROR


def test_unreachable() -> None:
    def excluded(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("aus", request=request)

    def too_slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("langsam", request=request)

    for handler in (excluded, too_slow):
        with pytest.raises(ScannerError) as error:
            _client(handler).state()
        assert error.value.outcome == OUTCOME_UNREACHABLE
    _client(excluded).abort("/eSCL/ScanJobs/1")  # errors while cancelling stay silent


def test_flatbed_delivers_exactly_one_page(device: FakeDevice) -> None:
    client = device.client()
    job = client.launch(ScanSettings(source="flatbed"))  # the feeder is empty, which does not matter here
    assert device.sources == ["Platen"]
    assert client.next_page(job) == device.flatbed
    assert client.next_page(job) is None
    assert client.job_state(job).condition == "Completed"
