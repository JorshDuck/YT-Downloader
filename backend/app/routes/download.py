from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse

from app.models import ClearHistoryResponse, DownloadRequest, DownloadResponse
from app.services.task_manager import TaskManager

router = APIRouter(prefix="/api/downloads", tags=["downloads"])


def _manager(request: Request) -> TaskManager:
    return request.app.state.task_manager


@router.post("", response_model=DownloadResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_download(payload: DownloadRequest, request: Request) -> DownloadResponse:
    task = _manager(request).create(
        str(payload.url),
        payload.mode,
        payload.format_id,
        payload.scope,
        payload.playlist_start,
        payload.playlist_end,
    )
    return DownloadResponse.model_validate(task)


@router.get("", response_model=list[DownloadResponse])
async def list_downloads(request: Request) -> list[DownloadResponse]:
    return [
        DownloadResponse.model_validate(task) for task in _manager(request).list()
    ]


@router.delete("", response_model=ClearHistoryResponse)
async def clear_downloads(request: Request) -> ClearHistoryResponse:
    return ClearHistoryResponse(deleted=_manager(request).clear_finished())


@router.get("/{task_id}", response_model=DownloadResponse)
async def get_download(task_id: str, request: Request) -> DownloadResponse:
    task = _manager(request).get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Descarga no encontrada")
    return DownloadResponse.model_validate(task)


@router.delete("/{task_id}", response_model=DownloadResponse)
async def cancel_download(task_id: str, request: Request) -> DownloadResponse:
    manager = _manager(request)
    task = manager.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Descarga no encontrada")
    if not manager.cancel(task_id):
        raise HTTPException(status_code=409, detail="La descarga ya finalizó")
    return DownloadResponse.model_validate(task)


@router.get("/{task_id}/file")
async def get_download_file(
    task_id: str, request: Request, index: int = 0
) -> FileResponse:
    manager = _manager(request)
    task = manager.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Descarga no encontrada")
    filenames = task.filenames or ([task.filename] if task.filename else [])
    if index < 0 or index >= len(filenames):
        raise HTTPException(status_code=404, detail="Archivo no disponible")
    path = (manager.download_dir / filenames[index]).resolve()
    if not path.is_relative_to(manager.download_dir) or not path.is_file():
        raise HTTPException(status_code=404, detail="Archivo no disponible")
    return FileResponse(path, filename=path.name)
