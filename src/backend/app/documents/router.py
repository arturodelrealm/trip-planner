import uuid
from pathlib import PurePath
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status

from app.core.clock import ClockDep
from app.core.db import SessionDep
from app.core.errors import ErrorResponse
from app.documents import queries, service
from app.documents.schemas import DocumentOut
from app.documents.storage import DocumentStorage
from app.trips.constants import TripRole
from app.trips.dependencies import TripAccess, require_trip_role

router = APIRouter(prefix="/trips/{trip_id}/documents", tags=["documents"])

ViewerAccess = Annotated[TripAccess, Depends(require_trip_role(TripRole.VIEWER))]
EditorAccess = Annotated[TripAccess, Depends(require_trip_role(TripRole.EDITOR))]


def get_document_storage(request: Request) -> DocumentStorage:
    storage: DocumentStorage = request.app.state.document_storage
    return storage


StorageDep = Annotated[DocumentStorage, Depends(get_document_storage)]


def _errors(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {code: {"model": ErrorResponse} for code in codes}


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    responses=_errors(401, 403, 404)
    | {200: {"model": DocumentOut, "description": "A document of this trip state already exists."}},
)
async def request_document(
    response: Response, access: EditorAccess, session: SessionDep, clock: ClockDep
) -> DocumentOut:
    """Accepted, not ready: the document's status shows when its file can be downloaded."""
    document, created = await service.request_document(
        session, trip_id=access.trip_id, actor_id=access.user.id, clock=clock
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return DocumentOut.model_validate(document)


@router.get("", responses=_errors(401, 404))
async def list_documents(access: ViewerAccess, session: SessionDep) -> list[DocumentOut]:
    """Every document of the trip, newest first; older ones stay available as history."""
    return [
        DocumentOut.model_validate(document)
        for document in await queries.list_documents(session, access.trip_id)
    ]


@router.get("/{document_id}", responses=_errors(401, 404))
async def get_document(
    document_id: uuid.UUID, access: ViewerAccess, session: SessionDep
) -> DocumentOut:
    return DocumentOut.model_validate(
        await queries.get_document(session, access.trip_id, document_id)
    )


@router.post(
    "/{document_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
    responses=_errors(401, 403, 404, 409),
)
async def retry_document(
    document_id: uuid.UUID, access: EditorAccess, session: SessionDep, clock: ClockDep
) -> DocumentOut:
    return DocumentOut.model_validate(
        await service.retry_document(
            session, trip_id=access.trip_id, document_id=document_id, clock=clock
        )
    )


@router.get(
    "/{document_id}/file",
    response_class=Response,
    responses=_errors(401, 404, 409) | {200: {"description": "The verified document file."}},
)
async def download_document(
    document_id: uuid.UUID,
    access: ViewerAccess,
    session: SessionDep,
    storage: StorageDep,
    clock: ClockDep,
) -> Response:
    """Served only after its size and hash match the record; otherwise 409 and the document
    is marked failed so it can be generated again."""
    document, content = await service.read_document_file(
        session, trip_id=access.trip_id, document_id=document_id, storage=storage, clock=clock
    )
    extension = PurePath(document.storage_key or "").suffix
    return Response(
        content,
        media_type=document.media_type,
        headers={
            "Content-Disposition": (
                f'attachment; filename="trip-v{document.trip_version}-{document.id}{extension}"'
            ),
            "ETag": f'"{document.sha256}"',
            "Cache-Control": "private, no-store",
        },
    )
