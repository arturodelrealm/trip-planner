"""Contract suites for the document extension points. Every renderer and every storage,
test fakes included, passes the same checks, so a new format or backend is a drop-in."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.config import DocumentFormat, Settings
from app.documents.rendering import (
    DocumentRenderer,
    DocumentRenderError,
    HtmlRenderer,
    build_document_renderer,
)
from app.documents.schemas import DocumentSnapshot, SnapshotTrip, load_snapshot
from app.documents.storage import DocumentStorage, LocalDocumentStorage, StoredFileMissing
from app.itinerary.schemas import BudgetOut, ItineraryOut

ZERO = Decimal("0.00")


def snapshot(name: str = "Lisbon offsite") -> DocumentSnapshot:
    budget = Decimal("2500.00")
    return DocumentSnapshot(
        trip=SnapshotTrip(
            id=uuid.UUID(int=1),
            name=name,
            destinations=["Lisbon", "Porto"],
            starts_on=date(2030, 6, 10),
            ends_on=date(2030, 6, 13),
            travelers=3,
            budget_amount=budget,
        ),
        trip_version=4,
        snapshot_at=datetime(2030, 6, 1, 12, 0, tzinfo=UTC),
        itinerary=ItineraryOut(
            trip_version=4,
            items=[],
            issues=[],
            budget=BudgetOut(
                budget_amount=budget,
                confirmed=ZERO,
                pending=ZERO,
                unknown=ZERO,
                estimate=ZERO,
                expired_estimate=ZERO,
                outstanding_estimates=ZERO,
                projected_total=ZERO,
                budget_remaining=budget,
                projected_per_traveler=ZERO,
            ),
        ),
    )


class PlainTextRenderer:
    """A second format, as a new renderer would be added."""

    format = "txt"
    media_type = "text/plain; charset=utf-8"
    extension = "txt"

    def render(self, snapshot: DocumentSnapshot) -> bytes:
        return f"{snapshot.trip.name} v{snapshot.trip_version}".encode()


class InMemoryStorage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def write(self, key: str, content: bytes) -> None:
        self.files[key] = content

    async def read(self, key: str) -> bytes:
        try:
            return self.files[key]
        except KeyError as exc:
            raise StoredFileMissing(key) from exc


def file_names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


RENDERERS = [HtmlRenderer, PlainTextRenderer]


@pytest.mark.parametrize("make_renderer", RENDERERS, ids=lambda make: make.__name__)
def test_renderers_are_deterministic_and_identify_their_format(
    make_renderer: type[DocumentRenderer],
) -> None:
    renderer = make_renderer()

    first = renderer.render(snapshot())

    assert first and first == make_renderer().render(snapshot())
    assert renderer.format and renderer.media_type and renderer.extension.isalnum()
    assert b"Lisbon offsite" in first


@pytest.mark.parametrize("make_renderer", RENDERERS, ids=lambda make: make.__name__)
def test_renderers_read_a_stored_snapshot_back(make_renderer: type[DocumentRenderer]) -> None:
    stored = snapshot().model_dump(mode="json")

    assert make_renderer().render(load_snapshot(stored)) == make_renderer().render(snapshot())


def test_html_renderer_escapes_trip_content() -> None:
    html = HtmlRenderer().render(snapshot(name="<script>alert(1)</script>")).decode()

    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_html_renderer_reports_template_failures_as_its_own_error() -> None:
    broken = snapshot().model_copy(update={"trip": None})

    with pytest.raises(DocumentRenderError):
        HtmlRenderer().render(broken)


def test_the_configured_format_selects_the_renderer() -> None:
    renderer = build_document_renderer(Settings(document_format=DocumentFormat.HTML))

    assert isinstance(renderer, HtmlRenderer)


@pytest.fixture(params=["local", "memory"])
def storage(request: pytest.FixtureRequest, tmp_path: Path) -> DocumentStorage:
    if request.param == "local":
        return LocalDocumentStorage(tmp_path / "documents")
    return InMemoryStorage()


async def test_storage_reads_back_the_latest_write(storage: DocumentStorage) -> None:
    await storage.write("doc.html", b"first")
    await storage.write("doc.html", b"second")

    assert await storage.read("doc.html") == b"second"


async def test_storage_reports_a_missing_file(storage: DocumentStorage) -> None:
    with pytest.raises(StoredFileMissing):
        await storage.read("missing.html")


async def test_local_storage_leaves_no_temporary_files(tmp_path: Path) -> None:
    storage = LocalDocumentStorage(tmp_path)

    await storage.write("doc.html", b"content")

    assert file_names(tmp_path) == ["doc.html"]


async def test_local_storage_keeps_the_previous_file_when_a_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = LocalDocumentStorage(tmp_path)
    await storage.write("doc.html", b"complete")

    def crash(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("app.documents.storage.os.replace", crash)
    with pytest.raises(OSError, match="disk full"):
        await storage.write("doc.html", b"partial")

    assert await storage.read("doc.html") == b"complete"
    assert file_names(tmp_path) == ["doc.html"]


@pytest.mark.parametrize("key", ["../escape.html", "nested/doc.html"])
async def test_local_storage_rejects_keys_outside_its_directory(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError, match="invalid storage key"):
        await LocalDocumentStorage(tmp_path).write(key, b"x")
