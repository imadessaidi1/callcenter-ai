import os
import tempfile
import shutil
import subprocess
from fastapi import FastAPI, UploadFile, File, Query, HTTPException
from faster_whisper import WhisperModel

app = FastAPI(title="Faster-Whisper STT API")

MODEL_SIZE = os.getenv("WHISPER_MODEL", "small")
DEVICE = os.getenv("WHISPER_DEVICE", "cpu")  # cpu | cuda
COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")  # cpu:int8 | cuda:float16
BEAM_SIZE = int(os.getenv("WHISPER_BEAM_SIZE", "1"))
VAD_FILTER = os.getenv("WHISPER_VAD_FILTER", "true").lower() == "true"
DOWNLOAD_ROOT = os.getenv("WHISPER_DOWNLOAD_ROOT", "/models")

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
        segments, info = model.transcribe(
            tmp_path,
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
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Transcription error: {e}")
