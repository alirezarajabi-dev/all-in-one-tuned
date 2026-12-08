#!/bin/bash
# Paste this into "Cloud-init script" when creating the Oracle VM.
# Put your bot token between the quotes on the next line first.
BOT_TOKEN="PASTE_YOUR_TOKEN_HERE"

apt-get update -y
apt-get install -y docker.io git
systemctl enable --now docker

git clone https://github.com/alirezarajabi-dev/all-in-one-tuned /opt/all-in-one-tuned
cd /opt/all-in-one-tuned
docker build -t all-in-one-tuned .
docker run -d --name all-in-one-tuned --restart always -e BOT_TOKEN="$BOT_TOKEN" all-in-one-tuned

# Keep yt-dlp fresh: rebuild every night at 4am
cat > /etc/cron.d/all-in-one-tuned <<CRON
0 4 * * * root cd /opt/all-in-one-tuned && git pull -q && docker build -q --no-cache -t all-in-one-tuned . && docker rm -f all-in-one-tuned && docker run -d --name all-in-one-tuned --restart always -e BOT_TOKEN="$BOT_TOKEN" all-in-one-tuned
CRON
