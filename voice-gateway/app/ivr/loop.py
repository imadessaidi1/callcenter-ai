import logging
import time

from app.ivr import prompts
from app.ivr.nlu import detect_intent
from app.ivr.router import prompt_for_intent
from app.media.pcmu import pcmu_payloads_to_wav

log = logging.getLogger("ivr")

class IVRLoop:
    def __init__(self, stt_client, tts_client, media):
        """
        media: objet qui fournit:
          - answer(channel_id)
          - hangup(channel_id)
          - play_tts(channel_id, text)   (à implémenter avec ton TTS + RTP/ARI)
          - record_pcms(channel_id, seconds) -> list[bytes] (payloads PCMU)
        """
        self.stt = stt_client
        self.tts = tts_client
        self.media = media

    def run(self, channel_id: str):
        log.info("IVR start channel=%s", channel_id)
        self.media.answer(channel_id)

        # boucle max 5 tours pour éviter les appels qui tournent à l'infini
        for turn in range(1, 6):
            log.info("IVR turn=%s channel=%s", turn, channel_id)

            # 1) prompt
            prompt = prompts.GREETING if turn == 1 else prompts.FALLBACK
            self.media.play_tts(channel_id, prompt)

            # 2) record 3s
            frames = self.media.record_pcms(channel_id, seconds=3.0)
            if not frames:
                log.warning("No audio frames captured")
                self.media.play_tts(channel_id, prompts.FALLBACK)
                continue

            # 3) pcmu->wav
            wav_bytes = pcmu_payloads_to_wav(frames)

            # 4) STT
            stt_res = self.stt.transcribe_wav_bytes(wav_bytes)
            # adapte ici selon ton payload STT (ex: {"text": "..."} ou autre)
            text = (
                stt_res.get("text")
                or stt_res.get("transcript")
                or stt_res.get("result")
                or ""
            )
            log.info("STT text='%s' raw=%s", text, stt_res)

            # 5) intent
            intent = detect_intent(text)
            reply = prompt_for_intent(intent)
            log.info("Intent=%s Reply='%s'", intent, reply)

            # 6) réponse
            self.media.play_tts(channel_id, reply)

            if intent == "HANGUP":
                break

            # petit délai avant de réécouter
            time.sleep(0.2)

        self.media.hangup(channel_id)
        log.info("IVR end channel=%s", channel_id)
