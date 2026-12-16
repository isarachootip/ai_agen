"""Signed public audio streaming router for outbound/inbound voice notes."""

from fastapi import APIRouter, HTTPException, Response, status

from app.core.config import Settings
from app.core.storage import ObjectStorage
from app.services.voice_media import verify_voice_media_token


def create_media_router(
    *,
    storage: ObjectStorage,
    settings: Settings,
) -> APIRouter:
    """Serve HMAC-signed, time-limited voice audio clips stored in S3/MinIO."""
    router = APIRouter(prefix="/media", tags=["media"])

    @router.get("/voice/{token}")
    async def get_signed_voice_media(token: str) -> Response:
        try:
            storage_key, mime_type = verify_voice_media_token(token, settings=settings)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc

        try:
            audio_bytes = await storage.download_bytes(storage_key)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Voice clip not found",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Voice clip unavailable",
            ) from exc

        return Response(
            content=audio_bytes,
            media_type=mime_type,
            headers={
                "Cache-Control": "private, max-age=300",
                "Accept-Ranges": "bytes",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router
