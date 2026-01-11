FROM python:3.11-slim

# ffmpeg: pour lire mp3/ogg etc.
# patchelf: pour corriger le flag execstack sur la lib ctranslate2
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    patchelf \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt

# Install deps
RUN pip install --no-cache-dir -r /app/requirements.txt

# ---- FIX ctranslate2 execstack (important) ----
# On supprime le flag "executable stack" sur la lib fournie par ctranslate2
RUN patchelf --clear-execstack /usr/local/lib/python3.11/site-packages/ctranslate2.libs/libctranslate2-*.so.* || true

# Vérif rapide (doit passer maintenant)
RUN python - <<EOF
import requests
import faster_whisper
print("Dependencies OK")
EOF

COPY app.py /app/app.py

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]