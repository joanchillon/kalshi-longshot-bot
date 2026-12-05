#!/usr/bin/env bash
# Store the Kalshi production key on the VM (run with sudo, through Cloud Shell: ~/kapp-ssh.sh -t sudo kapp-set-key.sh).
# Asks for the Key ID, then the private key; the key is not shown on screen and is never written anywhere else.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
read -rp "Kalshi API Key ID: " id
[[ $id =~ ^[A-Za-z0-9-]{8,64}$ ]] || { echo "that does not look like a Key ID; nothing saved"; exit 1; }
echo "Paste the whole private key (from the BEGIN line to the END line). It will not show on screen."
pem=""; stty -echo 2>/dev/null || true
while IFS= read -r l; do pem+="$l"$'\n'; [[ $l == *END*PRIVATE*KEY* ]] && break; done
stty echo 2>/dev/null || true
[[ $pem == *BEGIN*PRIVATE*KEY* ]] || { echo "no BEGIN ... PRIVATE KEY line found; nothing saved"; exit 1; }
tmp=$(mktemp /etc/kapp/.key.XXXXXX); printf '%s' "$pem" > "$tmp"; unset pem
chown root:kalshi "$tmp"; chmod 640 "$tmp"
if ! sudo -u kalshi /srv/kalshi/venv/bin/python -c "import sys; from cryptography.hazmat.primitives import serialization as s; s.load_pem_private_key(open(sys.argv[1],'rb').read(), None)" "$tmp" 2>/dev/null; then
  rm -f "$tmp"; echo "that key could not be read (incomplete paste?); nothing saved"; exit 1
fi
mv "$tmp" /etc/kapp/kalshi-key.pem
sed -i "s/^K_API_KEY_ID=.*/K_API_KEY_ID=$id/" /etc/kapp/kalshi.env
grep -q "^K_API_KEY_ID=$id$" /etc/kapp/kalshi.env || echo "K_API_KEY_ID=$id" >> /etc/kapp/kalshi.env
echo "OK: key saved (/etc/kapp/kalshi-key.pem, 640 root:kalshi) and Key ID set. The bot is still off."
