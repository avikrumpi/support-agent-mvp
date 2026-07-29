from fastapi import APIRouter, UploadFile

from app.observability import TRANSCRIPTION_LATENCY, logger, timed
from app.schemas import TranscriptionOut
from app.services.language_service import detect_language
from app.services.llm_provider import transcribe_audio

router = APIRouter(prefix="/api/voice", tags=["voice"])


@router.post("/transcribe", response_model=TranscriptionOut)
async def transcribe(file: UploadFile) -> TranscriptionOut:
    audio_bytes = await file.read()

    with timed(TRANSCRIPTION_LATENCY):
        result = await transcribe_audio(audio_bytes, file.filename or "audio.webm")

    logger.info(
        "voice_transcribed",
        extra={"provider": result.provider, "latency_ms": result.latency_ms, "chars": len(result.text)},
    )

    return TranscriptionOut(
        text=result.text,
        detected_language=detect_language(result.text),
        provider=result.provider,
        latency_ms=result.latency_ms,
    )
