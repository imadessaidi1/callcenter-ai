import audioop
import io
import wave

def pcmu_payloads_to_wav(pcmu_frames: list[bytes], sample_rate: int = 8000) -> bytes:
    """
    Convertit une liste de payloads RTP PCMU (G.711 ulaw) en WAV PCM16 mono 8kHz.
    """
    ulaw = b"".join(pcmu_frames)
    pcm16 = audioop.ulaw2lin(ulaw, 2)  # 2 bytes = 16-bit
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16)
    return buf.getvalue()
