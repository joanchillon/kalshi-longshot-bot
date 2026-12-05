#!/usr/bin/env bash
# Step 2 (root): one locked Linux user per bot, its own home, Python environment, empty secret file
# and its own SSH deploy key for its own private repo. Nothing is shared between the two bots.
set -euo pipefail
cd "$(dirname "$0")"; source config/settings.env
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

install -d -m 755 /etc/kapp
for bot in $BOTS; do
  home=/srv/$bot
  if ! id "$bot" >/dev/null 2>&1; then
    useradd --system --create-home --home-dir "$home" --shell /usr/sbin/nologin "$bot"
  fi
  passwd -l "$bot" >/dev/null                 # no password login, ever
  chmod 750 "$home"                            # the other bot can't read it
  install -d -m 700 -o "$bot" -g "$bot" "$home/.ssh" "$home/app" "$home/data" "$home/cache" "$home/logs"

  # Python environment owned by the bot
  [ -x "$home/venv/bin/python" ] || sudo -u "$bot" python3 -m venv "$home/venv"

  # Secret file: created empty, readable only by root and this bot. Joan fills it over SSH; never in a repo.
  f=/etc/kapp/$bot.env
  [ -f "$f" ] || install -m 640 -o root -g "$bot" /dev/null "$f"
  grep -q '^DRY_RUN=' "$f" || echo 'DRY_RUN=true' >> "$f"    # practice mode until the cutover
  [ "$bot" = kalshi ] && { grep -q '^K_PRIVATE_KEY_FILE=' "$f" || echo 'K_PRIVATE_KEY_FILE=/etc/kapp/kalshi-key.pem' >> "$f"; }
  [ "$bot" = kalshi ] && { grep -q '^ENGINE_HOST_ID=' "$f" || echo 'ENGINE_HOST_ID=oracle-kapp-main' >> "$f"; }

  # Deploy key for this bot's private repo only (add the .pub in GitHub: repo Settings > Deploy keys)
  key=$home/.ssh/deploy_ed25519
  [ -f "$key" ] || sudo -u "$bot" ssh-keygen -q -t ed25519 -N '' -C "$bot@kapp-main" -f "$key"
  cat > "$home/.ssh/config" <<EOF
Host github.com
  IdentityFile $key
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
EOF
  chown "$bot:$bot" "$home/.ssh/config"; chmod 600 "$home/.ssh/config"
  echo "== $bot deploy key (add to its GitHub repo as a deploy key, write access only if it pushes data):"
  cat "$key.pub"
done

# Alert settings (root only): ALERT_REPO and an Issues-only fine-grained token, filled by Joan.
[ -f /etc/kapp/alerts.env ] || printf 'ALERT_REPO=joanchillon/kalshi-longshot-bot\nALERT_GH_TOKEN=\n' | install -m 600 /dev/stdin /etc/kapp/alerts.env
# Outbox: each bot drops alert/report files here; a root unit posts them (bots never hold the alert token)
for bot in $BOTS; do install -d -m 770 -o root -g "$bot" /var/spool/kapp/$bot; done

# Fetch each bot's code with its own deploy key (only works after the key is added in GitHub)
fetch() {  # bot repo; -H and cd / so git and ssh use the bot's own home (its ssh config and deploy key)
  local bot=$1 repo=$2
  cd /
  if [ -d /srv/$bot/app/.git ]; then echo "$bot: code already there"; return; fi
  if sudo -u "$bot" -H git ls-remote "$repo" >/dev/null 2>&1; then
    sudo -u "$bot" -H git clone -q "$repo" /srv/$bot/app.tmp && sudo -u "$bot" -H bash -c "rmdir /srv/$bot/app && mv /srv/$bot/app.tmp /srv/$bot/app"
    sudo -u "$bot" -H /srv/$bot/venv/bin/pip install -q -r /srv/$bot/app/requirements.txt
    echo "$bot: code fetched from $repo"
  else
    echo "$bot: add the deploy key above to $repo, then run this script again"
  fi
}
fetch kalshi "$KALSHI_REPO"
case " $BOTS " in *" alpaca "*) fetch alpaca "$ALPACA_REPO";; esac
echo "users: done"
