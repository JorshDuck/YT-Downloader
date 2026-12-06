from fastapi import APIRouter, HTTPException

from app.models import InfoRequest, VideoInfoResponse
from app.services.ytdlp_service import VideoInfoError, get_video_info

router = APIRouter(prefix="/api", tags=["info"])


@router.post("/info", response_model=VideoInfoResponse)
def get_info(payload: InfoRequest) -> dict:
    try:
        return get_video_info(str(payload.url))
    except VideoInfoError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
