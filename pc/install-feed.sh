#!/bin/sh
# Install the daily feed on this PC (WSL with systemd=true):  sh ~/thought-router/pc/install-feed.sh
#   daily-feed-morning.timer  07:00 local brief to your own Telegram chat
#   daily-feed-evening.timer  21:00 local check-in
#   tg-poll.service           long-polls the same bot for your replies and routes them
# Persistent=true: if the PC was asleep at 07:00, the brief goes out when it wakes.
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
CLAUDE=$(command -v claude || true)
[ -n "$CLAUDE" ] || { echo "claude is not on PATH"; exit 1; }
U="$HOME/.config/systemd/user"
mkdir -p "$HOME/.local/bin" "$U"
ln -sf "$HERE/bin/daily-feed" "$HOME/.local/bin/daily-feed"
ln -sf "$HERE/bin/tg-poll" "$HOME/.local/bin/tg-poll"
ENVPATH="$(dirname "$CLAUDE"):$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
for kind in morning evening; do
  [ $kind = morning ] && at="07:00" || at="21:00"
  cat > "$U/daily-feed-$kind.service" <<UNIT
[Unit]
Description=daily-feed: $kind message to my Telegram
After=network-online.target

[Service]
Type=oneshot
ExecStart=$HERE/bin/daily-feed $kind
Environment=PATH=$ENVPATH
Environment=PYTHONSAFEPATH=1
TimeoutStartSec=900
UNIT
  cat > "$U/daily-feed-$kind.timer" <<UNIT
[Unit]
Description=daily-feed: $kind at $at

[Timer]
OnCalendar=*-*-* $at:00
Persistent=true

[Install]
WantedBy=timers.target
UNIT
done
cat > "$U/tg-poll.service" <<UNIT
[Unit]
Description=tg-poll: route my Telegram replies into herdr tabs
After=network-online.target

[Service]
Type=simple
ExecStart=$HERE/bin/tg-poll
Environment=PATH=$ENVPATH
Environment=PYTHONSAFEPATH=1
Restart=always
RestartSec=30

[Install]
WantedBy=default.target
UNIT
[ -f "$HOME/.local/share/thought-router/feed/state.json" ] || "$HERE/bin/daily-feed" init
systemctl --user daemon-reload
systemctl --user enable --now daily-feed-morning.timer daily-feed-evening.timer tg-poll.service
systemctl --user list-timers --no-pager | grep daily-feed
systemctl --user --no-pager status tg-poll.service | head -3
echo "logs: journalctl --user -u tg-poll -u daily-feed-morning -u daily-feed-evening -f"
