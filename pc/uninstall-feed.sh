#!/bin/sh
# Stop and remove the daily feed units. State and logs under ~/.local/share/thought-router stay.
set -u
systemctl --user disable --now daily-feed-morning.timer daily-feed-evening.timer tg-poll.service 2>/dev/null
rm -f "$HOME/.config/systemd/user/daily-feed-morning."* "$HOME/.config/systemd/user/daily-feed-evening."* "$HOME/.config/systemd/user/tg-poll.service"
systemctl --user daemon-reload
echo "removed"
