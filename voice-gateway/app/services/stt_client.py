import requests

class STTClient:
    def __init__(self, base_url: str, timeout_s: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def health(self) -> dict:
        r = requests.get(f"{self.base_url}/health", timeout=self.timeout_s)
        r.raise_for_status()
        return r.json()

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> dict:
        files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
        r = requests.post(
            f"{self.base_url}/transcribe",
            files=files,
            timeout=self.timeout_s,
        )
        r.raise_for_status()
        return r.json()
