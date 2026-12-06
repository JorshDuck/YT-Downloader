from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routes import download, info
from app.services.task_manager import TaskManager


@asynccontextmanager
async def lifespan(app: FastAPI):
    download_path = settings.download_path
    download_path.mkdir(parents=True, exist_ok=True)
    manager = TaskManager(download_path, settings.MAX_CONCURRENT_DOWNLOADS)
    app.state.task_manager = manager
    try:
        yield
    finally:
        await manager.shutdown()


app = FastAPI(
    title="YT Downloader API",
    description="API to download video & audio with yt-dlp",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", tags=["health"])
def root():
    return {
        "status": "ok",
        "service": "yt-downloader-api",
        "version": app.version,
    }


@app.get("/api/health", tags=["health"])
def health():
    return {
        "status": "healthy",
        "download_dir": str(settings.download_path),
    }


app.include_router(info.router)
app.include_router(download.router)