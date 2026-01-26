import os
import asyncio
import json
import time
import uuid
import subprocess
import re
import audioop
from pathlib import Path
from urllib.parse import urlencode
from typing import Any, Dict, Optional, List, Tuple

import aiohttp
from fastapi import FastAPI
from fastapi.responses import JSONResponse
import uvicorn

# ====== ENV ======
ARI_BASE_URL = os.getenv("ARI_BASE_URL", "http://asterisk:8088")
ARI_USER = os.getenv("ARI_USER", "ariuser")
ARI_PASS = os.getenv("ARI_PASS", "aripass")
ARI_APP = os.getenv("ARI_APP", "voicegw")

RTP_HOST = os.getenv("RTP_HOST", "0.0.0.0")
RTP_PORT = int(os.getenv("RTP_PORT", "40000"))
RTP_FORMAT = os.getenv("RTP_FORMAT", "ulaw").lower()

STT_URL = os.getenv("STT_URL", "http://stt-service:8000/transcribe")
STT_STREAM_URL = os.getenv("STT_STREAM_URL", "ws://stt-service:8000/ws/transcribe")
STT_STREAM_ENABLED = os.getenv("STT_STREAM_ENABLED", "true").lower() == "true"
TTS_URL = os.getenv("TTS_URL", "http://tts-service:8001/speak")
TTS_LANG = os.getenv("TTS_LANG", "fr-FR")
TTS_VOICE = os.getenv("TTS_VOICE", "")

AST_SOUNDS_DIR = os.getenv("AST_SOUNDS_DIR", "/var/lib/asterisk/sounds")
AST_RECORDINGS_DIR = os.getenv("AST_RECORDINGS_DIR", "/var/spool/asterisk/recording")

# Config dialogue (JSON)
DIALOG_CONFIG_PATH = os.getenv("DIALOG_CONFIG_PATH", "/app/dialog_config.json")
DIALOG_CONFIG_RELOAD_SEC = int(os.getenv("DIALOG_CONFIG_RELOAD_SEC", "2"))

SOUNDS_SUBDIR = "ccai"
SOUNDS_PATH = Path(AST_SOUNDS_DIR) / SOUNDS_SUBDIR
SOUNDS_PATH.mkdir(parents=True, exist_ok=True)

RECORDINGS_PATH = Path(AST_RECORDINGS_DIR)
RECORDINGS_PATH.mkdir(parents=True, exist_ok=True)

# IVR tuning
IVR_MAX_DURATION_SEC = int(os.getenv("IVR_MAX_DURATION_SEC", "15"))
IVR_MAX_SILENCE_SEC = int(os.getenv("IVR_MAX_SILENCE_SEC", "3"))
IVR_RECORD_TIMEOUT_SEC = int(os.getenv("IVR_RECORD_TIMEOUT_SEC", "25"))
IVR_LOOP_LIMIT = int(os.getenv("IVR_LOOP_LIMIT", "50"))

EXTERNAL_MEDIA_ENABLED = os.getenv("EXTERNAL_MEDIA_ENABLED", "false").lower() == "true"
STREAM_SILENCE_SEC = float(os.getenv("STREAM_SILENCE_SEC", "1.0"))
STREAM_MIN_SPEECH_SEC = float(os.getenv("STREAM_MIN_SPEECH_SEC", "0.6"))
STREAM_PARTIAL_SEC = float(os.getenv("STREAM_PARTIAL_SEC", "1.0"))
STREAM_RMS_THRESHOLD = int(os.getenv("STREAM_RMS_THRESHOLD", "400"))

# ====== STATE ======
state = {
    "ari_connected": False,
    "ari_last_error": None,
    "last_ari_event_ts": None,
    "ari_ws_url": None,
}

rtp_stats = {"packets": 0, "bytes": 0}
_rtp_transport = None
_tasks: list[asyncio.Task] = []
_rtp_queue: asyncio.Queue[tuple[float, bytes]] = asyncio.Queue()
_stream_call_id: str | None = None

_recording_waiters: dict[str, asyncio.Future] = {}
_playback_waiters: dict[str, asyncio.Future] = {}
_call_tasks: dict[str, asyncio.Task] = {}

# Context par appel
call_context: dict[str, Dict[str, Any]] = {}

# ====== CONFIG LOADER (hot reload) ======
_dialog_config: Dict[str, Any] = {}
_dialog_config_mtime: float = 0.0
_dialog_config_last_load_err: Optional[str] = None


def load_dialog_config(force: bool = False) -> Dict[str, Any]:
    global _dialog_config, _dialog_config_mtime, _dialog_config_last_load_err

    p = Path(DIALOG_CONFIG_PATH)
    if not p.exists():
        _dialog_config_last_load_err = f"Config not found: {p}"
        return _dialog_config

    m = p.stat().st_mtime
    if (not force) and _dialog_config and m == _dialog_config_mtime:
        return _dialog_config

    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
        _dialog_config = cfg
        _dialog_config_mtime = m
        _dialog_config_last_load_err = None
        return _dialog_config
    except Exception as e:
        _dialog_config_last_load_err = repr(e)
        return _dialog_config


async def dialog_config_reloader():
    while True:
        load_dialog_config(force=False)
        await asyncio.sleep(max(1, DIALOG_CONFIG_RELOAD_SEC))


def cfg_get(path: str, default=None):
    cfg = _dialog_config or {}
    cur = cfg
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def normalize_text(text: str) -> str:
    t = (text or "").strip().lower()

    reps = cfg_get("nlp.normalize_replacements", []) or []
    for pair in reps:
        try:
            a, b = pair
            t = t.replace(str(a), str(b))
        except Exception:
            pass

    t = re.sub(r"\s+", " ", t).strip()
    return t


def match_any(text: str, keywords: List[str]) -> bool:
    t = normalize_text(text)
    return any((k or "").lower() in t for k in (keywords or []))


def match_all(text: str, keywords: List[str]) -> bool:
    t = normalize_text(text)
    return all((k or "").lower() in t for k in (keywords or []))


def match_regex_any(text: str, patterns: List[str]) -> bool:
    t = normalize_text(text)
    for p in patterns or []:
        try:
            if re.search(p, t, flags=re.IGNORECASE):
                return True
        except re.error:
            continue
    return False


def intent_score(intent: Dict[str, Any], text: str) -> Tuple[int, int]:
    pri = int(intent.get("priority", 0))
    strength = 0

    kws_any = intent.get("keywords_any", []) or []
    kws_all = intent.get("keywords_all", []) or []
    reg_any = intent.get("regex_any", []) or []

    t = normalize_text(text)

    if kws_any:
        for k in kws_any:
            if (k or "").lower() in t:
                strength += 1

    if kws_all:
        if match_all(t, kws_all):
            strength += 10
        else:
            return (-1, -1)

    if reg_any and match_regex_any(t, reg_any):
        strength += 2

    if strength <= 0:
        return (-1, -1)

    return (pri, strength)


def detect_intent(text: str) -> Optional[Dict[str, Any]]:
    intents = cfg_get("intents", []) or []
    best = None
    best_key = (-1, -1)

    for it in intents:
        pri, strength = intent_score(it, text)
        if pri < 0:
            continue
        key = (pri, strength)
        if key > best_key:
            best_key = key
            best = it

    return best


def get_flow(intent_name: str) -> Dict[str, Any]:
    flows = cfg_get("flows", {}) or {}
    if intent_name in flows:
        return flows[intent_name]
    return flows.get("default", {})


def get_step(flow: Dict[str, Any], step_name: str) -> Dict[str, Any]:
    steps = flow.get("steps", {}) or {}
    return steps.get(step_name, {})


def apply_set(ctx: Dict[str, Any], to_set: Dict[str, Any]):
    for k, v in (to_set or {}).items():
        ctx["slots"][k] = v


def slots_match(ctx: Dict[str, Any], when_slots: Dict[str, Any]) -> bool:
    if not when_slots:
        return True
    slots = ctx.get("slots") or {}
    for k, expected in when_slots.items():
        if slots.get(k) != expected:
            return False
    return True


def extract_text_from_stt(stt_result: Dict[str, Any]) -> str:
    return stt_result.get("text") or stt_result.get("transcript") or stt_result.get("result") or ""


def render(text: str, ctx: Dict[str, Any]) -> str:
    out = text or ""
    for k, v in (ctx.get("slots") or {}).items():
        out = out.replace("{" + k + "}", str(v))
    return out


def ensure_ctx(channel_id: str) -> Dict[str, Any]:
    if channel_id not in call_context:
        call_context[channel_id] = {
            "intent": "default",
            "step": "start",
            "slots": {},
            "repeat": 0,
            "history": [],
            "ticket": {
                "created": False,
                "payload": {}
            }
        }
    return call_context[channel_id]


def set_intent_if_flow_exists(ctx: Dict[str, Any], intent_name: str):
    flows = cfg_get("flows", {}) or {}
    if intent_name in flows:
        ctx["intent"] = intent_name


def auto_extract_slots_from_synonyms(ctx: Dict[str, Any], user_text: str):
    """
    Si un mot du texte correspond à un groupe de synonymes global, on set un slot.
    Ex: si texte contient "wifi" => slots.access="wifi" si pas déjà défini.
    """
    t = normalize_text(user_text)
    syn = cfg_get("global_synonyms", {}) or {}

    # mapping simple: si groupe connu, on set slot correspondant
    # (Tu peux enrichir facilement dans le futur)
    slot_map = {
        "wifi": ("access", "wifi"),
        "ethernet": ("access", "ethernet"),
        "mobile": ("access", "mobile"),

        "invoice": ("domain", "invoice"),
        "password": ("domain", "password"),
        "incident": ("domain", "incident"),
        "appointment": ("domain", "appointment")
    }

    for key, (slot_name, slot_value) in slot_map.items():
        if slot_name in (ctx.get("slots") or {}):
            continue
        variants = syn.get(key, []) or []
        if any(v.lower() in t for v in variants):
            ctx["slots"][slot_name] = slot_value

    # yes/no hints
    if "answer" not in ctx["slots"]:
        yes_vars = syn.get("yes", []) or []
        no_vars = syn.get("no", []) or []
        if any(v.lower() in t for v in yes_vars):
            ctx["slots"]["answer"] = "yes"
        elif any(v.lower() in t for v in no_vars):
            ctx["slots"]["answer"] = "no"


def route_step(flow: Dict[str, Any], ctx: Dict[str, Any], user_text: str, step: Dict[str, Any]) -> Optional[str]:
    routes = step.get("routes", []) or []
    for r in routes:
        if not slots_match(ctx, r.get("when_slots", {}) or {}):
            continue
        if "when_text_any" in r and not match_any(user_text, r.get("when_text_any") or []):
            continue
        if "when_text_all" in r and not match_all(user_text, r.get("when_text_all") or []):
            continue
        if "when_regex_any" in r and not match_regex_any(user_text, r.get("when_regex_any") or []):
            continue
        nxt = r.get("next")
        if nxt:
            return nxt
    return step.get("fallback_next")


def make_ticket_payload(channel_id: str, ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Payload JSON “résumé ticket” prêt à envoyer à un backend.
    """
    now = int(time.time())
    slots = ctx.get("slots") or {}
    hist = ctx.get("history") or []

    last_user = ""
    for h in reversed(hist):
        if "user" in h:
            last_user = h["user"]
            break

    payload = {
        "source": "voice-gateway",
        "channel_id": channel_id,
        "created_at": now,
        "domain": ctx.get("intent", "default"),
        "slots": slots,
        "last_user_text": last_user,
        "history": hist[-10:]  # on limite
    }
    return payload


async def maybe_send_ticket(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not bool(cfg_get("webhook.enabled", False)):
        return None

    url = cfg_get("webhook.url")
    timeout_sec = int(cfg_get("webhook.timeout_sec", 3))
    if not url:
        return None

    try:
        timeout = aiohttp.ClientTimeout(total=timeout_sec)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload) as resp:
                txt = await resp.text()
                if resp.status >= 400:
                    print(f"[WEBHOOK] HTTP {resp.status} body={txt[:500]}")
                    return {"ok": False, "status": resp.status, "body": txt[:500]}
                try:
                    return {"ok": True, "status": resp.status, "body": txt[:500]}
                except Exception:
                    return {"ok": True, "status": resp.status, "body": txt[:500]}
    except Exception as e:
        print("[WEBHOOK] failed:", repr(e))
        return {"ok": False, "error": repr(e)}


async def run_engine_turn(channel_id: str, user_text: str) -> Dict[str, Any]:
    ctx = ensure_ctx(channel_id)
    ctx["history"].append({"ts": time.time(), "user": user_text})

    auto_extract_slots_from_synonyms(ctx, user_text)

    # (A) intent detection global
    it = detect_intent(user_text)
    if it:
        action = it.get("action")
        reply = it.get("reply")
        next_step = it.get("next_step")
        name = it.get("name", "")

        if name:
            set_intent_if_flow_exists(ctx, name)

        if next_step:
            ctx["step"] = next_step

        if action == "hangup":
            return {"reply": reply or "Au revoir.", "action": "hangup"}

        if reply:
            return {"reply": reply, "action": "say"}

    # (B) continue flow
    flow = get_flow(ctx["intent"])
    step = get_step(flow, ctx["step"])

    if not step:
        return {"reply": flow.get("fallback", "Je n'ai pas compris."), "action": "say"}

    stype = step.get("type", "say")

    if stype == "intent_router":
        return {"reply": step.get("fallback", flow.get("fallback", "Je n'ai pas compris.")), "action": "say"}

    if stype == "router":
        nxt = route_step(flow, ctx, user_text, step)
        if nxt:
            ctx["step"] = nxt
            next_step = get_step(flow, ctx["step"])
            if next_step.get("type") == "choice":
                return {"reply": next_step.get("question", flow.get("fallback", "")), "action": "say"}
            if next_step.get("type") in ("say", "ticket"):
                # répondre immédiatement
                text = next_step.get("text", flow.get("fallback", ""))
                if next_step.get("type") == "ticket":
                    payload = make_ticket_payload(channel_id, ctx)
                    ctx["ticket"]["payload"] = payload
                    ctx["ticket"]["created"] = True
                    hook = await maybe_send_ticket(payload)
                    if hook is not None:
                        ctx["ticket"]["webhook"] = hook
                ctx["step"] = next_step.get("next", ctx["step"])
                return {"reply": text, "action": "say"}
            return {"reply": flow.get("fallback", "Je n'ai pas compris."), "action": "say"}

        return {"reply": flow.get("fallback", "Je n'ai pas compris."), "action": "say"}

    if stype == "say":
        ctx["step"] = step.get("next", ctx["step"])
        return {"reply": step.get("text", flow.get("fallback", "Je n'ai pas compris.")), "action": "say"}

    if stype == "ticket":
        payload = make_ticket_payload(channel_id, ctx)
        ctx["ticket"]["payload"] = payload
        ctx["ticket"]["created"] = True
        hook = await maybe_send_ticket(payload)
        if hook is not None:
            ctx["ticket"]["webhook"] = hook
        ctx["step"] = step.get("next", ctx["step"])
        return {"reply": step.get("text", flow.get("fallback", "")), "action": "say"}

    if stype == "choice":
        choices = step.get("choices", []) or []
        for ch in choices:
            if match_any(user_text, ch.get("match_any", []) or []):
                apply_set(ctx, ch.get("set", {}) or {})
                ctx["repeat"] = 0
                ctx["step"] = ch.get("next", ctx["step"])

                next_step = get_step(flow, ctx["step"])
                if next_step.get("type") == "choice":
                    return {"reply": next_step.get("question", flow.get("fallback", "")), "action": "say"}
                if next_step.get("type") in ("say", "ticket"):
                    text = next_step.get("text", flow.get("fallback", ""))
                    if next_step.get("type") == "ticket":
                        payload = make_ticket_payload(channel_id, ctx)
                        ctx["ticket"]["payload"] = payload
                        ctx["ticket"]["created"] = True
                        hook = await maybe_send_ticket(payload)
                        if hook is not None:
                            ctx["ticket"]["webhook"] = hook
                    ctx["step"] = next_step.get("next", ctx["step"])
                    return {"reply": text, "action": "say"}
                return {"reply": flow.get("fallback", "D'accord."), "action": "say"}

        ctx["repeat"] = int(ctx.get("repeat", 0)) + 1
        repeat_limit = int(flow.get("repeat_limit", cfg_get("flows.default.repeat_limit", 2)))

        if ctx["repeat"] > repeat_limit:
            ctx["repeat"] = 0
            ctx["intent"] = "default"
            ctx["step"] = "start"
            return {"reply": "Reprenons depuis le début. Est-ce une facture, un mot de passe, une panne, ou un rendez-vous ?", "action": "say"}

        return {"reply": step.get("fallback", flow.get("fallback", "Je n'ai pas compris.")), "action": "say"}

    return {"reply": flow.get("fallback", "Je n'ai pas compris."), "action": "say"}


# ====== RTP SNIFFER (debug) ======
class RTPStatsProtocol(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        global _rtp_transport
        _rtp_transport = transport
        sockname = transport.get_extra_info("sockname")
        print(f"[RTP] Listening on {sockname[0]}:{sockname[1]}/udp")

    def datagram_received(self, data, addr):
        rtp_stats["packets"] += 1
        rtp_stats["bytes"] += len(data)
        if rtp_stats["packets"] % 50 == 0:
            print(f"[RTP] packets={rtp_stats['packets']} bytes={rtp_stats['bytes']} last_from={addr}")
        payload = extract_rtp_payload(data)
        if payload:
            _rtp_queue.put_nowait((time.time(), payload))


async def start_rtp_listener():
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: RTPStatsProtocol(),
        local_addr=(RTP_HOST, RTP_PORT),
    )
    return transport


# ====== ARI HELPERS ======
def build_ari_ws_url() -> str:
    ws_base = (
        ARI_BASE_URL.replace("http://", "ws://")
        .replace("https://", "wss://")
        .rstrip("/")
    )
    qs = urlencode({"app": ARI_APP, "api_key": f"{ARI_USER}:{ARI_PASS}"})
    return f"{ws_base}/ari/events?{qs}"


async def ari_post(path: str, params=None):
    url = f"{ARI_BASE_URL.rstrip('/')}{path}"
    auth = aiohttp.BasicAuth(ARI_USER, ARI_PASS)
    async with aiohttp.ClientSession(auth=auth) as session:
        async with session.post(url, params=params) as resp:
            txt = await resp.text()
            if resp.status >= 400:
                raise RuntimeError(f"ARI POST {path} {resp.status}: {txt}")
            return txt


async def ari_delete(path: str, params=None):
    url = f"{ARI_BASE_URL.rstrip('/')}{path}"
    auth = aiohttp.BasicAuth(ARI_USER, ARI_PASS)
    async with aiohttp.ClientSession(auth=auth) as session:
        async with session.delete(url, params=params) as resp:
            txt = await resp.text()
            if resp.status >= 400:
                raise RuntimeError(f"ARI DELETE {path} {resp.status}: {txt}")
            return txt


# ====== AUDIO HELPERS ======
def run_ffmpeg_convert_to_pcm16_8k_mono(in_wav: str, out_wav: str) -> None:
    cmd = ["ffmpeg", "-y", "-i", in_wav, "-ar", "8000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", out_wav]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {p.stderr.strip()}")


def run_ffmpeg_convert_for_stt(in_wav: str, out_wav: str, sr: int = 16000) -> None:
    cmd = ["ffmpeg", "-y", "-i", in_wav, "-ar", str(sr), "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", out_wav]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg(stt) failed: {p.stderr.strip()}")


def save_tts_and_convert(tts_wav_bytes: bytes, base_name: str | None = None) -> str:
    if base_name is None:
        base_name = f"tts_{uuid.uuid4().hex}"

    tmp_in = SOUNDS_PATH / f"{base_name}_in.wav"
    out_wav = SOUNDS_PATH / f"{base_name}.wav"

    tmp_in.write_bytes(tts_wav_bytes)
    run_ffmpeg_convert_to_pcm16_8k_mono(str(tmp_in), str(out_wav))
    try:
        tmp_in.unlink(missing_ok=True)
    except Exception:
        pass
    return f"{SOUNDS_SUBDIR}/{base_name}"


async def tts_generate_wav_bytes(text: str) -> bytes:
    payload = {"text": text, "lang": TTS_LANG}
    if TTS_VOICE:
        payload["voice"] = TTS_VOICE

    async with aiohttp.ClientSession() as session:
        async with session.post(TTS_URL, json=payload) as resp:
            if resp.status >= 400:
                txt = await resp.text()
                raise RuntimeError(f"TTS failed {resp.status}: {txt}")
            return await resp.read()


async def stt_transcribe_wav(wav_path: Path) -> dict:
    stt_field_name = cfg_get("stt.field_name", os.getenv("STT_FIELD_NAME", "audio"))
    stt_target_sr = int(cfg_get("stt.target_sr", os.getenv("STT_TARGET_SR", "16000")))

    converted = Path(str(wav_path.with_suffix("")) + f"_stt_{stt_target_sr}.wav")
    run_ffmpeg_convert_for_stt(str(wav_path), str(converted), sr=stt_target_sr)

    data = aiohttp.FormData()
    data.add_field(
        stt_field_name,
        converted.read_bytes(),
        filename=converted.name,
        content_type="audio/wav"
    )

    async with aiohttp.ClientSession() as session:
        async with session.post(STT_URL, data=data) as resp:
            body = await resp.text()
            if resp.status >= 400:
                print(f"[STT] HTTP {resp.status} body={body[:800]}")
                raise RuntimeError(f"STT failed {resp.status}: {body[:200]}")
            try:
                return json.loads(body)
            except Exception:
                print(f"[STT] Non-JSON response: {body[:800]}")
                raise RuntimeError("STT returned non-JSON response")


async def ari_create_bridge(name: str) -> str:
    params = {"type": "mixing", "name": name}
    txt = await ari_post("/ari/bridges", params=params)
    try:
        return json.loads(txt).get("id", name)
    except Exception:
        return name


async def ari_add_channel_to_bridge(bridge_id: str, channel_id: str) -> None:
    params = {"channel": channel_id}
    await ari_post(f"/ari/bridges/{bridge_id}/addChannel", params=params)


async def ari_external_media(bridge_id: str) -> str:
    params = {
        "app": ARI_APP,
        "external_host": f"{RTP_HOST}:{RTP_PORT}",
        "format": RTP_FORMAT,
    }
    txt = await ari_post("/ari/channels/externalMedia", params=params)
    try:
        ch_id = json.loads(txt).get("id")
    except Exception:
        ch_id = None
    if ch_id:
        await ari_add_channel_to_bridge(bridge_id, ch_id)
        return ch_id
    raise RuntimeError("Failed to create external media channel")


def extract_rtp_payload(packet: bytes) -> bytes:
    if len(packet) < 12:
        return b""
    v = packet[0] >> 6
    if v != 2:
        return b""
    padding = (packet[0] >> 5) & 0x01
    extension = (packet[0] >> 4) & 0x01
    csrc_count = packet[0] & 0x0F
    header_len = 12 + (csrc_count * 4)
    if len(packet) < header_len:
        return b""
    if extension:
        if len(packet) < header_len + 4:
            return b""
        ext_len = int.from_bytes(packet[header_len + 2:header_len + 4], "big") * 4
        header_len += 4 + ext_len
    if len(packet) <= header_len:
        return b""
    payload = packet[header_len:]
    if padding:
        pad_len = payload[-1]
        if 0 < pad_len < len(payload):
            payload = payload[:-pad_len]
    return payload


async def stream_transcribe_turn() -> str:
    if not STT_STREAM_ENABLED:
        return ""
    buffer_duration = 0.0
    last_voice_ts = None
    speech_started = False
    last_text = ""
    last_partial_emit = time.time()

    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(
            STT_STREAM_URL,
            heartbeat=15,
        ) as ws:
            while True:
                now = time.time()
                try:
                    ts, payload = await asyncio.wait_for(_rtp_queue.get(), timeout=STREAM_SILENCE_SEC)
                except asyncio.TimeoutError:
                    ts = now
                    payload = b""

                if payload:
                    if RTP_FORMAT == "ulaw":
                        pcm = audioop.ulaw2lin(payload, 2)
                    else:
                        pcm = payload

                    rms = audioop.rms(pcm, 2)
                    duration = len(payload) / 8000.0
                    buffer_duration += duration
                    if rms >= STREAM_RMS_THRESHOLD:
                        last_voice_ts = ts
                        speech_started = True

                    await ws.send_bytes(payload)

                if speech_started:
                    if last_voice_ts and (ts - last_voice_ts) >= STREAM_SILENCE_SEC and buffer_duration >= STREAM_MIN_SPEECH_SEC:
                        await ws.send_str(json.dumps({"event": "end"}))
                        break

                if (now - last_partial_emit) >= STREAM_PARTIAL_SEC:
                    last_partial_emit = now

                try:
                    msg = await ws.receive(timeout=0.05)
                except asyncio.TimeoutError:
                    msg = None

                if msg is None:
                    continue
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        data = {}
                    text = data.get("text", "")
                    if text:
                        last_text = text
                    if data.get("is_final"):
                        return last_text.strip()
                elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    break

            while True:
                msg = await ws.receive()
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        data = {}
                    text = data.get("text", "")
                    if text:
                        last_text = text
                    if data.get("is_final"):
                        break
                elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    break

    return last_text.strip()


# ====== ARI PRIMITIVES ======
async def ari_play_sound(channel_id: str, sound_name_no_ext: str, wait: bool = True) -> None:
    params = {"media": f"sound:{sound_name_no_ext}"}
    txt = await ari_post(f"/ari/channels/{channel_id}/play", params=params)

    playback_id = None
    try:
        playback = json.loads(txt)
        playback_id = playback.get("id")
    except Exception:
        playback_id = None

    if not wait or not playback_id:
        return

    fut = asyncio.get_running_loop().create_future()
    _playback_waiters[playback_id] = fut
    try:
        await asyncio.wait_for(fut, timeout=30)
    finally:
        _playback_waiters.pop(playback_id, None)


async def ari_say(channel_id: str, text: str, wait: bool = True) -> None:
    wav_bytes = await tts_generate_wav_bytes(text)
    sound_name = save_tts_and_convert(wav_bytes)
    await ari_play_sound(channel_id, sound_name, wait=wait)


async def ari_record(channel_id: str, name: str) -> Path:
    params = {
        "name": name,
        "format": "wav",
        "maxDurationSeconds": str(IVR_MAX_DURATION_SEC),
        "maxSilenceSeconds": str(IVR_MAX_SILENCE_SEC),
        "beep": "false",
        "ifExists": "overwrite",
    }

    fut = asyncio.get_running_loop().create_future()
    _recording_waiters[name] = fut

    await ari_post(f"/ari/channels/{channel_id}/record", params=params)

    try:
        await asyncio.wait_for(fut, timeout=IVR_RECORD_TIMEOUT_SEC)
    finally:
        _recording_waiters.pop(name, None)

    return RECORDINGS_PATH / f"{name}.wav"


async def ari_answer(channel_id: str) -> None:
    await ari_post(f"/ari/channels/{channel_id}/answer")


async def ari_hangup(channel_id: str) -> None:
    try:
        await ari_delete(f"/ari/channels/{channel_id}")
    except Exception:
        pass


# ====== IVR LOOP ======
async def ivr_loop(channel_id: str, caller_name: str):
    print(f"[IVR] start channel={channel_id} name={caller_name}")
    try:
        await ari_answer(channel_id)

        load_dialog_config(force=True)
        start_prompt = cfg_get("flows.default.start_prompt", "Bienvenue. Parlez après le bip, puis faites une pause.")
        await ari_say(channel_id, start_prompt, wait=True)

        ensure_ctx(channel_id)

        for i in range(IVR_LOOP_LIMIT):
            if EXTERNAL_MEDIA_ENABLED:
                user_text = await stream_transcribe_turn()
            else:
                rec_name = f"ccai_{channel_id}_{i}_{uuid.uuid4().hex[:8]}"
                wav_path = await ari_record(channel_id, rec_name)

                if not wav_path.exists():
                    print(f"[IVR] recording file not found: {wav_path}")
                    await ari_say(channel_id, "Je ne trouve pas l'enregistrement. Vérifiez le volume recording.", wait=True)
                    continue

                try:
                    stt_result = await stt_transcribe_wav(wav_path)
                except Exception as e:
                    print("[IVR] STT error:", repr(e))
                    await ari_say(channel_id, "Désolé, je n'arrive pas à transcrire. Réessayez.", wait=True)
                    continue

                user_text = extract_text_from_stt(stt_result)

            if not user_text:
                await ari_say(channel_id, "Je n'ai pas entendu. Pouvez-vous répéter ?", wait=True)
                continue

            print(f"[IVR] STT => {user_text!r}")

            res = await run_engine_turn(channel_id, user_text)
            ctx = ensure_ctx(channel_id)
            reply = render(res.get("reply", ""), ctx)

            if res.get("action") == "hangup":
                await ari_say(channel_id, reply or "Au revoir.", wait=True)
                await ari_hangup(channel_id)
                return

            if reply:
                await ari_say(channel_id, reply, wait=True)
            else:
                await ari_say(channel_id, cfg_get("flows.default.fallback", "Je n'ai pas compris."), wait=True)

        await ari_say(channel_id, "Fin de la session. Au revoir.", wait=True)
        await ari_hangup(channel_id)

    except asyncio.CancelledError:
        raise
    except Exception as e:
        print("[IVR] fatal:", repr(e))
        try:
            await ari_hangup(channel_id)
        except Exception:
            pass
    finally:
        call_context.pop(channel_id, None)
        print(f"[IVR] end channel={channel_id}")


# ====== ARI EVENT LOOP ======
async def ari_event_loop_forever():
    ws_url = build_ari_ws_url()
    state["ari_ws_url"] = ws_url

    backoff = 1
    while True:
        try:
            print(f"[ARI] Connecting to {ws_url}")
            async with aiohttp.ClientSession() as session:
                async with session.ws_connect(ws_url, heartbeat=30) as ws:
                    print("[ARI] WS CONNECTED ✅")
                    state["ari_connected"] = True
                    state["ari_last_error"] = None
                    backoff = 1

                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue

                        state["last_ari_event_ts"] = time.time()
                        evt = json.loads(msg.data)
                        etype = evt.get("type")

                        if etype == "StasisStart":
                            ch = evt.get("channel", {})
                            channel_id = ch.get("id")
                            name = ch.get("name", "")
                            if name.startswith("UnicastRTP/"):
                                continue
                            print(f"[ARI] StasisStart caller={channel_id} name={name}")
                            if channel_id and channel_id not in _call_tasks:
                                if EXTERNAL_MEDIA_ENABLED:
                                    bridge_id = await ari_create_bridge(f"ccai-{channel_id}")
                                    await ari_add_channel_to_bridge(bridge_id, channel_id)
                                    try:
                                        global _stream_call_id
                                        _stream_call_id = channel_id
                                        await ari_external_media(bridge_id)
                                    except Exception as e:
                                        print("[ARI] ExternalMedia failed:", repr(e))
                                _call_tasks[channel_id] = asyncio.create_task(ivr_loop(channel_id, name))

                        elif etype == "RecordingFinished":
                            rec = evt.get("recording", {})
                            rec_name = rec.get("name")
                            fut = _recording_waiters.get(rec_name)
                            if fut and not fut.done():
                                fut.set_result(rec)

                        elif etype == "PlaybackFinished":
                            pb = evt.get("playback", {})
                            pb_id = pb.get("id")
                            fut = _playback_waiters.get(pb_id)
                            if fut and not fut.done():
                                fut.set_result(pb)

                        elif etype in ("ChannelDestroyed", "ChannelHangupRequest"):
                            ch = evt.get("channel", {})
                            channel_id = ch.get("id")
                            if channel_id in _call_tasks:
                                t = _call_tasks.pop(channel_id)
                                t.cancel()

        except Exception as e:
            err = repr(e)
            print(f"[ARI] WS FAILED ❌ {err}")
            state["ari_connected"] = False
            state["ari_last_error"] = err

        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30)


# ====== FASTAPI ======
async def lifespan(app: FastAPI):
    try:
        load_dialog_config(force=True)
        await start_rtp_listener()
        _tasks.append(asyncio.create_task(ari_event_loop_forever()))
        _tasks.append(asyncio.create_task(dialog_config_reloader()))
        yield
    finally:
        for t in _tasks:
            t.cancel()
        await asyncio.gather(*_tasks, return_exceptions=True)

        for _, t in list(_call_tasks.items()):
            t.cancel()
        await asyncio.gather(*_call_tasks.values(), return_exceptions=True)
        _call_tasks.clear()

        global _rtp_transport
        if _rtp_transport is not None:
            _rtp_transport.close()
            _rtp_transport = None


app = FastAPI(title="Voice Gateway (ARI) - Dialog V3", lifespan=lifespan)


@app.get("/health")
def health():
    return JSONResponse({
        "status": "ok",
        "ari_connected": state["ari_connected"],
        "ari_last_error": state["ari_last_error"],
        "last_ari_event_ts": state["last_ari_event_ts"],
        "ari_ws_url": state["ari_ws_url"],
        "rtp": {"host": RTP_HOST, "port": RTP_PORT, "format": RTP_FORMAT},
        "stt_url": STT_URL,
        "stt_stream_url": STT_STREAM_URL,
        "external_media_enabled": EXTERNAL_MEDIA_ENABLED,
        "tts_url": TTS_URL,
        "dialog_config_path": DIALOG_CONFIG_PATH,
        "dialog_config_mtime": _dialog_config_mtime,
        "dialog_config_last_load_err": _dialog_config_last_load_err,
        "webhook_enabled": bool(cfg_get("webhook.enabled", False)),
        "webhook_url": cfg_get("webhook.url", None),
        "active_calls": len(_call_tasks),
        "recordings_dir": str(RECORDINGS_PATH),
        "sounds_dir": str(SOUNDS_PATH)
    })


@app.get("/debug/call/{channel_id}")
def debug_call(channel_id: str):
    ctx = call_context.get(channel_id)
    if not ctx:
        return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
    return JSONResponse({"ok": True, "context": ctx})


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=9100)
