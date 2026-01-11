import requests

class TTSClient:
    def __init__(self, base_url: str, timeout_s: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def health(self) -> dict:
        r = requests.get(f"{self.base_url}/health", timeout=self.timeout_s)
        r.raise_for_status()
        return r.json()

    def speak_wav_bytes(self, text: str) -> bytes:
        r = requests.post(
            f"{self.base_url}/speak",
            json={"text": text},
            timeout=self.timeout_s,
        )
        r.raise_for_status()
        return r.content
