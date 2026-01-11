# CallCenter AI – Documentation Complète (STT, TTS, Asterisk)

## 1. Objectif du projet
Ce projet met en place une **architecture de centre de contact vocal IA** basée sur des microservices Docker, permettant :
- la **réception d’appels** via Asterisk,
- la **transcription vocale (STT)** avec Faster‑Whisper,
- la **génération de réponses vocales (TTS)** avec Coqui‑TTS,
- une intégration future avec des outils métier (Shopify, CRM, n8n, LLM).

L’objectif est d’avoir une plateforme **modulaire, maintenable et évolutive**, exploitable par une équipe qui ne connaît pas l’historique du projet.

---

## 2. Architecture globale

```
[Asterisk]
   |
   |  (ULAW / WAV 8k)
   v
[Voice logic / Dialplan]
   |
   |--> STT API (faster-whisper) ---> Texte
   |<-- TTS API (Coqui-TTS) <------- Audio (ULAW/WAV)
```

Chaque brique est isolée dans son propre **container Docker**.

---

## 3. Vue des services Docker

| Service | Port | Rôle |
|------|------|------|
| Asterisk | SIP/RTP | Téléphonie, IVR, playback |
| STT (Whisper) | 8000 | Audio → Texte |
| TTS (Coqui) | 8001 | Texte → Audio |

---

## 4. Service STT – Faster‑Whisper

### 4.1 Rôle
Service HTTP qui reçoit un fichier audio (WAV ou ULAW) et retourne la transcription texte.

### 4.2 Bibliothèques utilisées
- **FastAPI** : exposition de l’API
- **Uvicorn** : serveur ASGI
- **faster‑whisper** : moteur STT rapide et optimisé
- **ctranslate2** : backend d’inférence optimisé CPU/GPU
- **ffmpeg** : conversion audio (ULAW → WAV 16k)
- **python‑multipart** : gestion des uploads

### 4.3 Endpoints
- `GET /health`
- `POST /transcribe`

### 4.4 Formats audio supportés
- WAV PCM mono 16 kHz
- ULAW (G.711 µ‑law) 8 kHz raw (Asterisk)

### 4.5 Commandes utiles
```bash
# Lancement
docker compose up -d --build

# Logs
docker logs -f stt-service

# Test
curl http://localhost:8000/health
```

---

## 5. Service TTS – Coqui‑TTS

### 5.1 Rôle
Service HTTP qui génère un audio vocal à partir d’un texte.

### 5.2 Bibliothèques utilisées
- **Coqui‑TTS** : moteur de synthèse vocale
- **FastAPI / Uvicorn** : API HTTP
- **numpy (1.26.x)** : manipulation audio
- **soundfile** : génération WAV PCM
- **ffmpeg** : conversion WAV → ULAW 8k

### 5.3 Endpoints
- `GET /health`
- `POST /speak`

### 5.4 Formats de sortie
- `wav16k` : WAV PCM 16 kHz
- `ulaw8k` : ULAW raw 8 kHz (Asterisk)

### 5.5 Exemple
```bash
curl -X POST http://localhost:8001/speak \
  -H "Content-Type: application/json" \
  -d '{"text":"Bonjour","out":"ulaw8k"}' \
  --output tts.ulaw
```

---

## 6. Asterisk – Service Téléphonie

### 6.1 Rôle
- Réception des appels SIP
- Lecture des messages vocaux (Playback)
- Interaction avec l’IA via STT/TTS

### 6.2 Structure des dossiers
```
asterisk/
 ├─ custom_sounds/   # Sons générés dynamiquement (TTS)
 ├─ etc/             # Config Asterisk (pjsip, extensions…)
 ├─ log/             # Logs
 ├─ templates/       # Templates de configuration
 └─ varlib/          # Données runtime
```

### 6.3 Fichiers clés
- `docker-compose.yml` : conteneur Asterisk
- `pjsip.conf.tpl` : configuration SIP
- `extensions.conf.tpl` : dialplan (IVR, Playback, logique IA)

### 6.4 Playback depuis TTS
Les fichiers générés par le TTS sont copiés dans :
```
asterisk/custom_sounds/
```

Puis joués via le dialplan :
```
Playback(custom/tts)
```

### 6.5 Commandes utiles
```bash
# Accéder à la console Asterisk
docker exec -it asterisk asterisk -rvvv

# Logs
docker logs -f asterisk
```

---

## 7. Installation complète (from scratch)

### 7.1 Prérequis
- Docker Desktop
- Windows / Linux / Mac
- Ports 8000, 8001 libres

### 7.2 Démarrage
```bash
cd stt-whisper-api && docker compose up -d --build
cd ../tts-coqui-api && docker compose up -d --build
cd ../asterisk && docker compose up -d
```

### 7.3 Vérification
```bash
curl http://localhost:8000/health
curl http://localhost:8001/health
```

---

## 8. Maintenance & Debug

### 8.1 Redémarrage
```bash
docker compose restart
```

### 8.2 Nettoyage complet
```bash
docker compose down
docker volume prune
```

### 8.3 Problèmes courants
| Problème | Cause | Solution |
|-------|------|--------|
| Audio vide | Erreur API | Vérifier logs |
| Accent anglais | Mauvais modèle TTS | Utiliser modèle FR |
| Crash STT | Modèle trop lourd | Passer à `small` |

---

## 9. Évolutions prévues
- Voice Gateway temps réel (RTP streaming)
- n8n pour orchestration métier (Shopify SAV)
- LLM (intentions, réponses dynamiques)
- Monitoring (Prometheus/Grafana)

---

## 10. Conclusion
Ce socle permet de construire un **centre de contact IA professionnel**, maîtrisé, auto‑hébergé et évolutif.
Chaque service peut être amélioré indépendamment sans casser l’ensemble.

