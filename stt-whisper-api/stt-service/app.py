import os
import tempfile
import shutil
import subprocess
import audioop
import json
import time
import wave
from pathlib import Path
from typing import Tuple

from fastapi import FastAPI, UploadFile, File, Query, HTTPException, WebSocket, WebSocketDisconnect
from faster_whisper import WhisperModel

app = FastAPI(title="Faster-Whisper STT API")

MODEL_SIZE = os.getenv("WHISPER_MODEL", "small")
DEVICE = os.getenv("WHISPER_DEVICE", "cpu")  # cpu | cuda
COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")  # cpu:int8 | cuda:float16
BEAM_SIZE = int(os.getenv("WHISPER_BEAM_SIZE", "1"))
VAD_FILTER = os.getenv("WHISPER_VAD_FILTER", "true").lower() == "true"
DOWNLOAD_ROOT = os.getenv("WHISPER_DOWNLOAD_ROOT", "/models")
STREAM_PARTIAL_SEC = float(os.getenv("WHISPER_STREAM_PARTIAL_SEC", "1.0"))
STREAM_TARGET_SR = int(os.getenv("WHISPER_STREAM_TARGET_SR", "16000"))
STREAM_SAMPLE_RATE = int(os.getenv("WHISPER_STREAM_SAMPLE_RATE", "8000"))

model = WhisperModel(
    MODEL_SIZE,
    device=DEVICE,
    compute_type=COMPUTE_TYPE,
    download_root=DOWNLOAD_ROOT,
)

@app.get("/health")
def health():
    return {
        "status": "ok",
        "model": MODEL_SIZE,
        "device": DEVICE,
        "compute_type": COMPUTE_TYPE,
        "download_root": DOWNLOAD_ROOT,
    }

def convert_ulaw_to_wav_16k(input_path: str) -> str:
    """
    Convertit un fichier raw µ-law (G.711 PCMU) 8kHz mono en WAV PCM 16kHz mono.
    Retourne le chemin du WAV généré.
    """
    wav_path = input_path + ".wav"
    cmd = [
        "ffmpeg", "-y",
        "-f", "mulaw",      # format d'entrée raw
        "-ar", "8000",      # téléphonie standard
        "-ac", "1",         # mono
        "-i", input_path,
        "-ac", "1",
        "-ar", "16000",     # Whisper préfère 16kHz
        wav_path
    ]
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        raise HTTPException(status_code=400, detail="ffmpeg failed to convert ulaw to wav. Check ulaw format (mulaw 8k mono).")
    return wav_path


def write_pcm_to_wav(pcm_bytes: bytes, sample_rate: int, target_sr: int) -> Tuple[str, int]:
    if sample_rate != target_sr:
        pcm_bytes, _ = audioop.ratecv(pcm_bytes, 2, 1, sample_rate, target_sr, None)
        sample_rate = target_sr

    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp_path = tmp.name
    tmp.close()

    with wave.open(tmp_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)

    return tmp_path, sample_rate


def transcribe_wav_path(wav_path: str, language: str | None = None) -> dict:
    segments, info = model.transcribe(
        wav_path,
        language=language,
        vad_filter=VAD_FILTER,
        beam_size=BEAM_SIZE,
    )
    text = " ".join(seg.text.strip() for seg in segments).strip()
    return {
        "text": text,
        "language": info.language,
        "language_probability": info.language_probability,
        "duration": info.duration,
    }

@app.post("/transcribe")
async def transcribe(
    audio: UploadFile = File(...),
    language: str | None = Query(default=None, description="Force language: 'fr' or 'en'"),
):
    # Détermine une extension (important pour .ulaw)
    filename = audio.filename or "audio"
    suffix = os.path.splitext(filename)[1].lower()

    # Sauvegarde temporaire
    with tempfile.NamedTemporaryFile(suffix=suffix or ".bin", delete=False) as tmp:
        tmp_path = tmp.name
        with tmp as f:
            shutil.copyfileobj(audio.file, f)

    # Si .ulaw (raw), conversion en wav 16k mono
    try:
        if suffix == ".ulaw":
            tmp_path = convert_ulaw_to_wav_16k(tmp_path)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Conversion error: {e}")

    # Transcription
    try:
        return transcribe_wav_path(tmp_path, language=language)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Transcription error: {e}")


@app.websocket("/ws/transcribe")
async def ws_transcribe(websocket: WebSocket):
    await websocket.accept()
    buffer = bytearray()
    last_emit = time.time()
    language = websocket.query_params.get("language")

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break

            if "bytes" in message:
                buffer.extend(message["bytes"])

            if "text" in message:
                try:
                    payload = json.loads(message["text"])
                except json.JSONDecodeError:
                    payload = {}
                if payload.get("event") == "end":
                    break

            now = time.time()
            if (now - last_emit) >= STREAM_PARTIAL_SEC and buffer:
                last_emit = now
                pcm_bytes = audioop.ulaw2lin(buffer, 2)
                wav_path, _ = write_pcm_to_wav(pcm_bytes, STREAM_SAMPLE_RATE, STREAM_TARGET_SR)
                try:
                    result = transcribe_wav_path(wav_path, language=language)
                    await websocket.send_json({"text": result["text"], "is_final": False})
                finally:
                    Path(wav_path).unlink(missing_ok=True)

        if buffer:
            pcm_bytes = audioop.ulaw2lin(buffer, 2)
            wav_path, _ = write_pcm_to_wav(pcm_bytes, STREAM_SAMPLE_RATE, STREAM_TARGET_SR)
            try:
                result = transcribe_wav_path(wav_path, language=language)
                await websocket.send_json({"text": result["text"], "is_final": True})
            finally:
                Path(wav_path).unlink(missing_ok=True)
    except WebSocketDisconnect:
        return
