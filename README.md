# All in One Tuned

All in One Tuned is a Telegram bot that downloads from almost any link you send it.
YouTube, Instagram (posts, reels, stories with cookies), TikTok, X, Facebook, Pinterest, Spotify, SoundCloud, Reddit, Vimeo and many more.

Made by Alireza Rajabi.

## How it works

- yt-dlp handles video and audio from around 1800 sites.
- gallery-dl picks up image posts that yt-dlp skips (Pinterest pins, photo carousels).
- spotdl takes the song info from Spotify and finds the same track on YouTube, then sends it as MP3 with cover art. Tracks, albums and playlists all work.
- For normal links the bot asks if you want the video or just the audio.

## Setup

1. Make a bot with @BotFather in Telegram and copy the token.
2. Install Python 3.10 or newer and ffmpeg.
3. Run:

```
pip install -r requirements.txt
cp .env.example .env
```

4. Put your token in `.env`, then start it:

```
python bot.py
```

### With Docker

```
docker build -t all-in-one-tuned .
docker run -d --restart always --env-file .env all-in-one-tuned
```

## Notes

- Telegram only lets bots upload 50 MB files. To raise that to 2 GB, run the official local Bot API server (telegram-bot-api) and set `LOCAL_API_URL=http://localhost:8081/bot`.
- Some Instagram and X posts need a login. Export cookies from your browser with a "cookies.txt" extension and set `COOKIES_FILE`.
- Sites change all the time. If something stops working, update first: `pip install -U yt-dlp gallery-dl spotdl`.
- Set `ALLOWED_USERS` if you want the bot to be private.
