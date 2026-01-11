import os
import io
import subprocess
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
import numpy as np
import soundfile as sf
from TTS.api import TTS

app = FastAPI(title="Coqui TTS API")

# Modèle configurable via variables d'environnement
# Exemple FR : tts_models/fr/css10/vits  (à valider licence/qualité)
MODEL_NAME = os.getenv("TTS_MODEL_NAME", "tts_models/en/ljspeech/tacotron2-DDC")
USE_GPU = os.getenv("TTS_USE_GPU", "false").lower() == "true"

# Cache modèles dans un volume Docker
TTS_HOME = os.getenv("TTS_HOME", "/models")
os.environ["TTS_HOME"] = TTS_HOME

tts = None

class SpeakRequest(BaseModel):
    text: str
    # - wav16k : WAV PCM 16k mono (pratique, standard)
    # - ulaw8k : RAW mulaw 8k mono (direct Asterisk .ulaw)
    out: str = "wav16k"
    # Optionnel si modèle multi-lang/multi-speaker
    language: str | None = None
    speaker: str | None = None

@app.on_event("startup")
def load_tts():
    global tts
    try:
        tts = TTS(model_name=MODEL_NAME, progress_bar=False, gpu=USE_GPU)
    except Exception as e:
        raise RuntimeError(f"Failed to load TTS model '{MODEL_NAME}': {e}")

@app.get("/health")
def health():
    return {
        "status": "ok",
        "model": MODEL_NAME,
        "gpu": USE_GPU,
        "tts_home": TTS_HOME
    }

def wav_bytes_from_audio(audio: np.ndarray, sr: int) -> bytes:
    """
    Construit un WAV PCM_16 en mémoire à partir d'un numpy float32 [-1..1].
    """
    buf = io.BytesIO()
    sf.write(buf, audio, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()

def ffmpeg_resample_to_wav16k(wav_data: bytes) -> bytes:
    """
    Convertit un WAV (sr quelconque) -> WAV PCM 16k mono.
    """
    try:
        p = subprocess.run(
            ["ffmpeg", "-y", "-i", "pipe:0", "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1"],
            input=wav_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True
        )
        return p.stdout
    except subprocess.CalledProcessError:
        raise HTTPException(status_code=500, detail="ffmpeg resample to wav16k failed")

def ffmpeg_convert_wav_to_ulaw8k(wav_data: bytes) -> bytes:
    """
    Convertit un WAV PCM -> RAW mulaw 8k mono (format .ulaw Asterisk).
    """
    try:
        p = subprocess.run(
            ["ffmpeg", "-y", "-i", "pipe:0", "-f", "mulaw", "-ar", "8000", "-ac", "1", "pipe:1"],
            input=wav_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True
        )
        return p.stdout
    except subprocess.CalledProcessError:
        raise HTTPException(status_code=500, detail="ffmpeg conversion to ulaw8k failed")

@app.post("/speak")
def speak(req: SpeakRequest):
    if not req.text or not req.text.strip():
        raise HTTPException(status_code=400, detail="text is required")

    if tts is None:
        raise HTTPException(status_code=500, detail="TTS model not loaded")

    # Génération audio
    try:
        kwargs = {}
        if req.language:
            kwargs["language"] = req.language
        if req.speaker:
            kwargs["speaker"] = req.speaker

        audio = tts.tts(req.text, **kwargs)  # numpy float32
        sr = tts.synthesizer.output_sample_rate
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"TTS generation failed: {e}")

    # WAV d'origine (sample rate du modèle)
    wav_data = wav_bytes_from_audio(np.array(audio, dtype=np.float32), sr)

    # Sortie au format demandé
    if req.out == "wav16k":
        wav16k = ffmpeg_resample_to_wav16k(wav_data)
        return Response(
            content=wav16k,
            media_type="audio/wav",
            headers={"Content-Disposition": "inline; filename=tts.wav"},
        )

    if req.out == "ulaw8k":
        ulaw = ffmpeg_convert_wav_to_ulaw8k(wav_data)
        return Response(
            content=ulaw,
            media_type="application/octet-stream",
            headers={"Content-Disposition": "inline; filename=tts.ulaw"},
        )

    raise HTTPException(status_code=400, detail="out must be 'wav16k' or 'ulaw8k'")