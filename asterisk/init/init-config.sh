#!/bin/sh

echo "[init] Generating Asterisk config from templates..."

# Copie des templates vers la config Asterisk
cp /templates/pjsip.conf.tpl /etc/asterisk/pjsip.conf
cp /templates/extensions.conf.tpl /etc/asterisk/extensions.conf
cp /templates/extensions.conf.tpl /etc/asterisk/extensions.conf
cp /custom_sounds/beep.wav /var/lib/asterisk/sounds/
echo "[init] Starting Asterisk..."
exec asterisk -f | Out-File -Encoding ascii asterisk\init\init-config.sh
