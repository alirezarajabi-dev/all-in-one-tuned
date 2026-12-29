"""
All in One Tuned, a Telegram downloader bot.
Send it a link from YouTube, Instagram, TikTok, X, Facebook, Pinterest,
Spotify, SoundCloud, Reddit, Vimeo and many more, and it sends the file back.

Made by Alireza Rajabi
"""

import asyncio
import logging
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from html import escape as html_escape
from pathlib import Path

import yt_dlp
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, InputMediaVideo, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    PicklePersistence,
    filters,
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ALLOWED_USERS = {int(x) for x in os.getenv("ALLOWED_USERS", "").replace(" ", "").split(",") if x}
COOKIES_FILE = os.getenv("COOKIES_FILE", "")
# Secret files are read-only, and yt-dlp wants to update cookies, so work on a copy.
if COOKIES_FILE and Path(COOKIES_FILE).exists():
    try:
        shutil.copy(COOKIES_FILE, "/tmp/cookies.txt")
        COOKIES_FILE = "/tmp/cookies.txt"
    except Exception:
        pass
LOCAL_API_URL = os.getenv("LOCAL_API_URL", "")  # e.g. http://localhost:8081/bot
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)
MAX_PARALLEL = int(os.getenv("MAX_PARALLEL", "2"))
JOB_TIMEOUT = int(os.getenv("JOB_TIMEOUT", "300"))
PER_USER = 2
active_jobs: dict[int, int] = {}

# Telegram cloud API lets bots upload up to 50 MB. A local Bot API server allows 2000 MB.
MAX_MB = 2000 if LOCAL_API_URL else 50
MAX_BYTES = MAX_MB * 1024 * 1024

URL_RE = re.compile(r"https?://\S+")
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}
AUDIO_EXT = {".mp3", ".m4a", ".opus", ".ogg", ".flac", ".wav"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("bot")
slots = asyncio.Semaphore(MAX_PARALLEL)
last_error: dict[str, str] = {}
progress: dict[str, int] = {}
audio_links: dict[str, str] = {}


def context_bot(update: Update):
    return update.get_bot()


def hook_for(folder: Path):
    key = str(folder)
    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                progress[key] = max(progress.get(key, 0), min(99, int(d.get("downloaded_bytes", 0) * 100 / total)))
        elif d.get("status") == "finished":
            progress[key] = 99
    return hook
HERE = Path(__file__).parent
WELCOME_IMG = HERE / "welcome.png"

PLATFORMS = [
    ("youtu", "▶️", "YouTube", "یوتیوب"), ("instagram.com", "📸", "Instagram", "اینستاگرام"),
    ("tiktok.com", "🎵", "TikTok", "تیک‌تاک"), ("spotify", "💚", "Spotify", "اسپاتیفای"),
    ("x.com", "✖️", "X", "ایکس"), ("twitter.com", "✖️", "X", "ایکس"),
    ("pinterest", "📌", "Pinterest", "پینترست"), ("pin.it", "📌", "Pinterest", "پینترست"),
    ("facebook.com", "📘", "Facebook", "فیسبوک"), ("fb.watch", "📘", "Facebook", "فیسبوک"),
    ("soundcloud", "☁️", "SoundCloud", "ساندکلاد"), ("reddit", "👽", "Reddit", "ردیت"),
    ("vimeo", "🎞", "Vimeo", "ویمئو"), ("twitch", "🟣", "Twitch", "توییچ"), ("aparat", "🎬", "Aparat", "آپارات"),
]

T = {
    "en": {
        "sign": "\n\n📥 @AllInOneTunedBot\n🌐 <a href=\"https://alirezarajabi.com\">alirezarajabi.com</a>",
        "wait": ["🛠 Tightening the bolts...", "📡 Got the signal, it's on the way...",
                 "🚚 Your file is on the truck...", "🍳 Almost cooked, hang on...",
                 "🎛 Tuning it up...", "🐢 Their internet is slow, but it's coming..."],
        "this_site": "this site",
        "going": "{e} {n}\n\n{bar}\n\u200e{p}%  {stage}",
        "st_find": "🔎 Finding it...", "st_down": "⬇️ Downloading...", "st_send": "📤 Sending to you...",
        "too_big": "🐘 {k} file(s) were bigger than {mb} MB, Telegram won't take them.\nTry 🎧 Audio only, or a shorter video.",
        "fail": "🙈 Couldn't grab this one.\nIt may be private or deleted, or the site isn't letting me in right now. Send it again a little later, or try another link.",
        "got": "📦 Got it! Sending {k} file(s)...",
        "send_fail": "😵 Downloaded, but Telegram refused the upload. Try again.",
        "error": "🤕 Something broke. Send the link once more.",
        "no_match": "🎵 I couldn't find this exact song in a free source, so I didn't send a wrong one. Try another song.",
        "timeout": "⏳ This one is taking too long, so I stopped it. Try again in a minute, or try 🎧 Audio only.",
        "busy": "✋ I'm still working on your last links. Send this one again when they're done.",
        "welcome": ("Hey there 👋\n\nI'm <b>All in One Tuned</b>.\nDrop any link here and get the file 🎁\n\n"
                    "▶️ YouTube  📸 Instagram  🎵 TikTok\n💚 Spotify  ✖️ X  📌 Pinterest\n"
                    "📘 Facebook  ☁️ SoundCloud  👽 Reddit\nand 1800+ more sites 🌍\n\n"
                    "📦 Up to 50 MB · public posts only · /help"),
        "help": ("📖 <b>Quick guide</b>\n\n1️⃣ Copy a link\n2️⃣ Paste it here\n"
                 "3️⃣ Pick 🎬 Video or 🎧 Audio only\n4️⃣ Done! 🎉\n\n"
                 "💡 Spotify links come as MP3 with cover art.\n💡 You can send up to 5 links at once.\n"
                 "💡 /language to switch language\n\n"
                 "⚠️ <b>Good to know</b>\n"
                 "📦 Telegram allows up to {mb} MB per file. Long videos are sent in lower quality, or try 🎧 Audio only.\n"
                 "🔒 Private, deleted or login-only posts can't be downloaded.\n"
                 "🎵 Spotify songs are found by name, so now and then you may get a different version.\n"
                 "⏳ Sometimes a site blocks downloads for a while. Try again a bit later.\n"
                 "👤 Up to 2 links at the same time per person."),
        "about": ("🎛 <b>All in One Tuned</b>\nPart of the <b>Tuned</b> series\n\n"
                  "Made by <b>Alireza Rajabi</b> (AR)\n🌐 alirezarajabi.com"),
        "b_help": "📖 Guide", "b_about": "🎛 About", "b_lang": "🌐 فارسی",
        "no_link": "🤔 Where's the link? Send one and I'll grab it.",
        "picked": "{e} Got your {n} link!\nWhat should I bring?",
        "b_video": "🎬 Video / Photo", "b_audio": "🎧 Audio only",
        "expired": "⌛ This link expired, send it again.",
        "ok_video": "🎬 OK, video!", "ok_audio": "🎧 OK, audio only!",
    },
    "fa": {
        "sign": "\n\n📥 @AllInOneTunedBot\n🌐 <a href=\"https://alirezarajabi.com\">alirezarajabi.com</a>",
        "wait": ["🛠 دارم آچارکشیش می‌کنم...", "📡 سیگنالش رو گرفتم، تو راهه...",
                 "🚚 فایل سوار وانت شد، تو راهه...", "🍳 داره جا میفته، یه کم صبر...",
                 "🎛 دارم تیونش می‌کنم...", "🐢 اینترنت اون ور کنده، ولی می‌رسه..."],
        "this_site": "این سایت",
        "going": "{e} {n}\n\n{bar}\n\u200e{p}%  {stage}",
        "st_find": "🔎 دارم پیداش می‌کنم...", "st_down": "⬇️ در حال دانلود...", "st_send": "📤 دارم برات می‌فرستم...",
        "too_big": "🐘 {k} تا فایل از {mb} مگ چاق‌تر بود و تلگرام راهش نداد.\nگزینه‌ی 🎧 فقط صدا رو امتحان کن یا یه ویدیوی کوتاه‌تر بفرست.",
        "fail": "🙈 این یکی رو نتونستم بیارم.\nشاید خصوصیه یا پاک شده، شاید هم سایتش الان راه نمی‌ده. یه کم بعد دوباره بفرست یا یه لینک دیگه امتحان کن.",
        "got": "📦 گرفتمش! دارم {k} تا فایل رو برات می‌فرستم...",
        "send_fail": "😵 دانلود شد ولی تلگرام موقع فرستادن قهر کرد. دوباره بفرست.",
        "error": "🤕 یه چیزی خراب شد. یه بار دیگه لینک رو بفرست.",
        "no_match": "🎵 خود این آهنگ رو توی منابع آزاد پیدا نکردم، برای همین آهنگ اشتباه نفرستادم. یه آهنگ دیگه امتحان کن.",
        "timeout": "⏳ این یکی خیلی طول کشید و متوقفش کردم. یه دقیقه دیگه دوباره بفرست، یا 🎧 فقط صدا رو امتحان کن.",
        "busy": "✋ هنوز دارم لینک‌های قبلیت رو میارم. وقتی رسیدن، این یکی رو دوباره بفرست.",
        "welcome": ("سلام رفیق 👋\n\nمن <b>All in One Tuned</b> هستم.\nهر لینکی داری بنداز اینجا، فایلش رو تحویل بگیر 🎁\n\n"
                    "▶️ یوتیوب  📸 اینستاگرام  🎵 تیک‌تاک\n💚 اسپاتیفای  ✖️ ایکس  📌 پینترست\n"
                    "📘 فیسبوک  ☁️ ساندکلاد  👽 ردیت\nو بیشتر از ۱۸۰۰ سایت دیگه 🌍\n\n"
                    "📦 تا ۵۰ مگ · فقط پست‌های عمومی · راهنما: /help"),
        "help": ("📖 <b>راهنمای سریع</b>\n\n1️⃣ لینک رو کپی کن\n2️⃣ اینجا پیستش کن\n"
                 "3️⃣ بگو 🎬 ویدیو می‌خوای یا 🎧 فقط صدا\n4️⃣ تمام! 🎉\n\n"
                 "💡 لینک اسپاتیفای مستقیم MP3 با کاور میاد.\n💡 تا ۵ تا لینک رو هم می‌تونی یه‌جا بفرستی.\n"
                 "💡 برای عوض کردن زبان: /language\n\n"
                 "⚠️ <b>بهتره بدونی</b>\n"
                 "📦 تلگرام هر فایل رو تا {mb} مگ قبول می‌کنه. ویدیوهای طولانی با کیفیت پایین‌تر میان، یا 🎧 فقط صدا رو بزن.\n"
                 "🔒 پست‌های خصوصی، پاک‌شده یا اونایی که لاگین می‌خوان دانلود نمی‌شن.\n"
                 "🎵 آهنگ‌های اسپاتیفای از روی اسم پیدا می‌شن، پس گاهی ممکنه نسخه‌اش فرق داشته باشه.\n"
                 "⏳ گاهی یه سایت موقتاً جلوی دانلود رو می‌گیره. یه کم بعد دوباره امتحان کن.\n"
                 "👤 هر نفر هم‌زمان حداکثر ۲ لینک."),
        "about": ("🎛 <b>All in One Tuned</b>\nیکی از اپ‌های سری <b>Tuned</b>\n\n"
                  "ساخته‌ی <b>علیرضا رجبی</b> (AR)\n🌐 alirezarajabi.com"),
        "b_help": "📖 راهنما", "b_about": "🎛 درباره", "b_lang": "🌐 English",
        "no_link": "🤔 لینک کو؟ یه لینک بفرست تا برات بیارمش.",
        "picked": "{e} لینک {n} رو گرفتم!\nچی برات بیارم؟",
        "b_video": "🎬 ویدیو / عکس", "b_audio": "🎧 فقط صدا",
        "expired": "⌛ این لینک تاریخ مصرفش گذشته، دوباره بفرستش.",
        "ok_video": "🎬 اوکی، ویدیو!", "ok_audio": "🎧 اوکی، فقط صدا!",
    },
}

PICK_LANG = "🌐 Choose your language\n🌐 زبانت رو انتخاب کن"
LANG_BUTTONS = InlineKeyboardMarkup([[
    InlineKeyboardButton("🇬🇧 English", callback_data="lang|en"),
    InlineKeyboardButton("🇮🇷 فارسی", callback_data="lang|fa"),
]])


def lang_of(context) -> str:
    return context.user_data.get("lang", "fa")


def platform_of(url: str, lang: str):
    for key, emoji, en, fa in PLATFORMS:
        if key in url:
            return emoji, (en if lang == "en" else fa)
    return "🌐", T[lang]["this_site"]


# ---------- helpers ----------

def allowed(update: Update) -> bool:
    return not ALLOWED_USERS or (update.effective_user and update.effective_user.id in ALLOWED_USERS)


def is_spotify(url: str) -> bool:
    return "open.spotify.com" in url or url.startswith("spotify:")


def is_audio_site(url: str) -> bool:
    return any(s in url for s in ("soundcloud.com", "music.youtube.com", "bandcamp.com"))


def collect_files(folder: Path) -> list[Path]:
    keep = VIDEO_EXT | AUDIO_EXT | IMAGE_EXT | {".gif"}
    files = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in keep]
    return sorted(files, key=lambda p: p.stat().st_mtime)


# ---------- downloaders (blocking, run in a thread) ----------

def ytdlp_download(url: str, folder: Path, audio_only: bool) -> list[Path]:
    base = {
        "outtmpl": str(folder / "%(title).80s [%(id)s].%(ext)s"),
        "merge_output_format": "mp4",
        "noplaylist": False,
        "playlistend": 20,
        "quiet": True,
        "no_warnings": True,
        "windowsfilenames": True,
        "concurrent_fragment_downloads": 2,
        "socket_timeout": 30,
        "progress_hooks": [hook_for(folder)],
    }
    if COOKIES_FILE and Path(COOKIES_FILE).exists():
        base["cookiefile"] = COOKIES_FILE
    if audio_only:
        opts = dict(base, format="bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best", postprocessors=[
            {"key": "FFmpegExtractAudio", "preferredcodec": "best"},
        ])
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        return collect_files(folder)

    # Video: start at good quality and step down until it fits Telegram's size limit.
    cap = f"[filesize<{MAX_MB}M]"
    for h in (1080, 720, 480, 360, 240):
        fmt = (f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/b[height<={h}][ext=mp4]/"
               f"bv*[height<={h}]+ba/b[height<={h}]/b{cap}/best")
        with yt_dlp.YoutubeDL(dict(base, format=fmt)) as ydl:
            ydl.download([url])
        files = collect_files(folder)
        too_big = [f for f in files if f.suffix.lower() in VIDEO_EXT and f.stat().st_size > MAX_BYTES]
        if not too_big:
            return files
        log.info("too big at %sp, trying lower", h)
        for f in folder.iterdir():
            f.unlink(missing_ok=True) if f.is_file() else shutil.rmtree(f, ignore_errors=True)
    return collect_files(folder)


def gallery_download(url: str, folder: Path) -> list[Path]:
    """Fallback for image posts (Pinterest pins, Instagram photos, X images, etc)."""
    if not shutil.which("gallery-dl"):
        return []
    cmd = ["gallery-dl", "-D", str(folder), "--range", "1-20", url]
    if COOKIES_FILE and Path(COOKIES_FILE).exists():
        cmd[1:1] = ["--cookies", COOKIES_FILE]
    subprocess.run(cmd, capture_output=True, timeout=600)
    return collect_files(folder)


def spotify_tracks(url: str) -> list[dict]:
    """Read artist, title and length of each song from Spotify's public embed page."""
    import json, urllib.request
    m = re.search(r"(track|album|playlist)[/:]([A-Za-z0-9]+)", url)
    if not m:
        return []
    kind, sid = m.groups()
    req = urllib.request.Request(
        f"https://open.spotify.com/embed/{kind}/{sid}",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"},
    )
    page = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    data = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', page, re.S)
    if not data:
        return []
    ent = json.loads(data.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    def secs(ms):
        try:
            return int(ms) / 1000 if ms else None
        except Exception:
            return None
    out = []
    if ent.get("trackList"):
        for t in ent["trackList"][:15]:
            out.append({"artist": t.get("subtitle", ""), "title": t.get("title", ""), "dur": secs(t.get("duration"))})
    else:
        artists = ", ".join(a.get("name", "") for a in ent.get("artists", []))
        out.append({"artist": artists, "title": ent.get("name") or ent.get("title", ""), "dur": secs(ent.get("duration"))})
    return [x for x in out if x["title"]]


def _norm(x: str) -> str:
    x = re.sub(r"\(.*?\)|\[.*?\]", " ", (x or "").lower())
    return re.sub(r"[^\w\s]", " ", x).split() and " ".join(re.sub(r"[^\w\s]", " ", x).split())


def _is_same_song(track: dict, entry: dict) -> bool:
    """Only accept a result if the song name matches and the artist or the length matches too."""
    from difflib import SequenceMatcher
    want_title = _norm(track["title"])
    want_artist = _norm(track["artist"].split(",")[0])
    got = _norm(f'{entry.get("title", "")} {entry.get("uploader", "")} {entry.get("artist", "")} {entry.get("creator", "")}')
    if not want_title or not got:
        return False
    raw = f'{entry.get("title", "")} {entry.get("uploader", "")}'.lower()
    title_ok = want_title in got or SequenceMatcher(None, want_title, _norm(entry.get("title", ""))).ratio() > 0.75
    by_artist = bool(want_artist) and want_artist in _norm(f'{entry.get("uploader", "")} {entry.get("artist", "")} {entry.get("creator", "")}')
    artist_named = bool(want_artist) and want_artist in got
    d1, d2 = track.get("dur"), entry.get("duration")
    bad = any(w in raw for w in ("cover", "remix", "karaoke", "instrumental", "8d", "slowed", "sped up", "nightcore", "reverb", "lyrics video")) \
        and not any(w in track["title"].lower() for w in ("remix", "cover", "instrumental"))
    if not title_ok or bad or not artist_named:
        return False
    if d1 and d2:
        return abs(d1 - d2) <= 5
    return by_artist


def search_audio(track: dict, folder: Path) -> bool:
    """Find this exact song on SoundCloud or YouTube. If nothing matches well, download nothing."""
    name = f'{track["artist"]} - {track["title"]}'.strip(" -")
    safe = re.sub(r'[\\/:*?"<>|]', "", name)[:90]
    base = {"quiet": True, "no_warnings": True, "socket_timeout": 20, "retries": 1,
            "extractor_retries": 1, "ignoreerrors": True}
    if COOKIES_FILE and Path(COOKIES_FILE).exists():
        base["cookiefile"] = COOKIES_FILE
    for prefix, q in (("scsearch5:", name), ("ytsearch5:", name)):
        try:
            with yt_dlp.YoutubeDL(dict(base, extract_flat="in_playlist")) as ydl:
                res = ydl.extract_info(prefix + q, download=False) or {}
        except Exception as e:
            last_error[str(folder)] = (last_error.get(str(folder), "") + " | " + str(e))[-400:]
            continue
        for entry in (res.get("entries") or []):
            if not entry or not _is_same_song(track, entry):
                continue
            link = entry.get("url") or entry.get("webpage_url")
            opts = dict(base, outtmpl=str(folder / (safe + ".%(ext)s")),
                        format="bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best",
                        progress_hooks=[hook_for(folder)],
                        postprocessors=[{"key": "FFmpegExtractAudio", "preferredcodec": "best"}])
            before = len(collect_files(folder))
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([link])
            except Exception as e:
                last_error[str(folder)] = (last_error.get(str(folder), "") + " | " + str(e))[-400:]
            if len(collect_files(folder)) > before:
                return True
    last_error[str(folder)] = "NO_MATCH " + last_error.get(str(folder), "")
    return False


def spotify_download(url: str, folder: Path) -> list[Path]:
    try:
        tracks = spotify_tracks(url)
    except Exception as e:
        log.info("spotify read failed: %s", e)
        last_error[str(folder)] = "Spotify page: " + str(e)
        tracks = []
    log.info("spotify tracks: %s", tracks)
    for tr in tracks:
        search_audio(tr, folder)
    return collect_files(folder)


def download(url: str, folder: Path, mode: str) -> list[Path]:
    if is_spotify(url):
        return spotify_download(url, folder)
    try:
        files = ytdlp_download(url, folder, audio_only=(mode == "audio"))
        if files:
            return files
    except Exception as e:
        log.info("yt-dlp failed for %s: %s", url, e)
        last_error[str(folder)] = str(e)
    return gallery_download(url, folder)


# ---------- sending ----------

async def send_files(update: Update, files: list[Path], lang: str, src_url: str = "") -> int:
    t = T[lang]
    SIGN = t["sign"]
    chat = update.effective_chat
    sent = 0
    too_big = []
    ok = []
    for f in files:
        (too_big if f.stat().st_size > MAX_BYTES else ok).append(f)

    # Photos and short videos from one post go together as an album
    media = [f for f in ok if f.suffix.lower() in IMAGE_EXT | VIDEO_EXT]
    others = [f for f in ok if f not in media]
    if len(media) > 1:
        for i in range(0, len(media), 10):
            group = []
            handles = []
            for f in media[i:i + 10]:
                h = open(f, "rb")
                handles.append(h)
                if f.suffix.lower() in IMAGE_EXT:
                    group.append(InputMediaPhoto(h))
                else:
                    group.append(InputMediaVideo(h, supports_streaming=True))
            try:
                await chat.send_media_group(group, read_timeout=600, write_timeout=600)
                sent += len(group)
            except Exception as e:
                log.info("album failed, sending one by one: %s", e)
                others.extend(media[i:i + 10])
            finally:
                for h in handles:
                    h.close()
    else:
        others = media + others

    for f in others:
        ext = f.suffix.lower()
        try:
            with open(f, "rb") as h:
                kw = {"read_timeout": 600, "write_timeout": 600}
                if ext in VIDEO_EXT:
                    name = re.sub(r"\s*\[[^\]]+\]$", "", f.stem)
                    k = uuid.uuid4().hex[:10]
                    audio_links[k] = src_url
                    mp3 = InlineKeyboardMarkup([[InlineKeyboardButton(t["b_audio"], callback_data=f"audio|{k}")]])
                    await chat.send_video(h, caption=f"🎬 {html_escape(name[:900])}{SIGN}", parse_mode="HTML",
                                          supports_streaming=True, reply_markup=mp3, **kw)
                elif ext in AUDIO_EXT:
                    name = re.sub(r"\s*\[[^\]]+\]$", "", f.stem)
                    artist, _, song = name.partition(" - ")
                    if not song:
                        artist, song = "", name
                    await chat.send_audio(h, title=song[:200], performer=artist[:100] or None,
                                          filename=f"{name[:120]}{f.suffix}",
                                          caption=SIGN.strip(), parse_mode="HTML", **kw)
                elif ext in IMAGE_EXT:
                    await chat.send_photo(h, **kw)
                else:
                    await chat.send_document(h, **kw)
            sent += 1
        except Exception as e:
            log.info("send failed for %s: %s", f.name, e)
            try:
                with open(f, "rb") as h:
                    await chat.send_document(h, read_timeout=600, write_timeout=600)
                sent += 1
            except Exception:
                pass

    if too_big:
        await chat.send_message(
            t["too_big"].format(k=len(too_big), mb=MAX_MB)
        )
    return sent


async def run_job(update: Update, url: str, mode: str, lang: str):
    t = T[lang]
    WAIT_LINES = t["wait"]
    chat = update.effective_chat
    uid = update.effective_user.id if update.effective_user else 0
    if active_jobs.get(uid, 0) >= PER_USER:
        await chat.send_message(t["busy"])
        return
    active_jobs[uid] = active_jobs.get(uid, 0) + 1
    emoji, name = platform_of(url, lang)
    folder = Path(tempfile.mkdtemp(prefix="dl_"))
    key = str(folder)
    progress[key] = 0

    def view(stage, p):
        n = max(1, min(10, (p + 5) // 10))
        bar = "\u200e" + "🟩" * n + "⬜" * (10 - n)
        return t["going"].format(e=emoji, n=name, bar=bar, p=p, stage=stage)

    status = await chat.send_message(view(t["st_find"], 1))

    async def cheer():
        shown = None
        warm = 1
        while True:
            await asyncio.sleep(1)
            real = progress.get(key, 0)
            if real == 0:
                # Still looking: move the bar slowly so it never looks frozen
                warm = min(30, warm + 3)
                p, stage = warm, t["st_find"]
            else:
                p, stage = max(warm, 30 + real * 65 // 100), t["st_down"]
            text = view(stage, p)
            if text != shown:
                try:
                    await status.edit_text(text)
                    shown = text
                except Exception:
                    pass

    ticker = asyncio.create_task(cheer())
    try:
        async with slots:
            await chat.send_action(ChatAction.UPLOAD_DOCUMENT)
            try:
                files = await asyncio.wait_for(asyncio.to_thread(download, url, folder, mode), JOB_TIMEOUT)
            except asyncio.TimeoutError:
                ticker.cancel()
                await status.edit_text(t["timeout"])
                return
            ticker.cancel()
            if not files:
                why = re.sub(r"\x1b\[[0-9;]*m", "", last_error.pop(str(folder), ""))[:400]
                log.info("FAILED %s :: %s", url, why)
                await status.edit_text(t["no_match"] if why.startswith("NO_MATCH") else t["fail"])
                if OWNER_ID and why:
                    try:
                        await context_bot(update).send_message(OWNER_ID, f"⚠️ Failed: {url}\n\n{why}")
                    except Exception:
                        pass
                return
            await status.edit_text(view(t["st_send"], 100))
            sent = await send_files(update, files, lang, url)
            if sent:
                await status.delete()
            else:
                await status.edit_text(t["send_fail"])
    except Exception as e:
        log.exception("job failed")
        await status.edit_text(t["error"])
    finally:
        ticker.cancel()
        active_jobs[uid] = max(0, active_jobs.get(uid, 1) - 1)
        shutil.rmtree(folder, ignore_errors=True)
        progress.pop(key, None)


# ---------- handlers ----------

def menu(lang):
    t = T[lang]
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(t["b_help"], callback_data="menu|help"),
        InlineKeyboardButton(t["b_about"], callback_data="menu|about"),
    ], [InlineKeyboardButton(t["b_lang"], callback_data="lang|" + ("fa" if lang == "en" else "en"))]])


async def send_welcome(chat, lang):
    text = T[lang]["welcome"] + "\n\n🎛 <b>AIO Tuned</b> · <a href=\"https://alirezarajabi.com\">alirezarajabi.com</a>"
    if WELCOME_IMG.exists():
        with open(WELCOME_IMG, "rb") as h:
            await chat.send_photo(h, caption=text, parse_mode="HTML", reply_markup=menu(lang))
    else:
        await chat.send_message(text, parse_mode="HTML", reply_markup=menu(lang))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    if "lang" not in context.user_data:
        await update.message.reply_text(PICK_LANG, reply_markup=LANG_BUTTONS)
        return
    await send_welcome(update.effective_chat, lang_of(context))


async def language_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if allowed(update):
        await update.message.reply_text(PICK_LANG, reply_markup=LANG_BUTTONS)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if allowed(update):
        await update.message.reply_text(T[lang_of(context)]["help"].format(mb=MAX_MB), parse_mode="HTML")


async def about_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if allowed(update):
        await update.message.reply_text(T[lang_of(context)]["about"], parse_mode="HTML", disable_web_page_preview=True)


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    lang = lang_of(context)
    t = T[lang]
    text = update.message.text or update.message.caption or ""
    urls = URL_RE.findall(text)
    if not urls:
        await update.message.reply_text(t["no_link"])
        return
    for url in urls[:5]:
        if is_spotify(url) or is_audio_site(url):
            asyncio.create_task(run_job(update, url, "audio", lang))
            continue
        key = uuid.uuid4().hex[:10]
        context.user_data[key] = url
        emoji, name = platform_of(url, lang)
        buttons = InlineKeyboardMarkup([[
            InlineKeyboardButton(t["b_video"], callback_data=f"video|{key}"),
            InlineKeyboardButton(t["b_audio"], callback_data=f"audio|{key}"),
        ]])
        await update.message.reply_text(
            t["picked"].format(e=emoji, n=name),
            reply_markup=buttons, reply_to_message_id=update.message.message_id,
        )


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    mode, key = q.data.split("|", 1)
    if mode == "lang":
        context.user_data["lang"] = key
        try:
            await q.message.delete()
        except Exception:
            pass
        await send_welcome(update.effective_chat, key)
        return
    lang = lang_of(context)
    t = T[lang]
    if mode == "menu":
        body = t["help"].format(mb=MAX_MB) if key == "help" else t["about"]
        await q.message.reply_text(body, parse_mode="HTML", disable_web_page_preview=True)
        return
    url = context.user_data.pop(key, None) or audio_links.pop(key, None)
    if not url:
        await q.message.reply_text(t["expired"])
        return
    try:
        if q.message.text:
            await q.edit_message_text(t["ok_video"] if mode == "video" else t["ok_audio"])
        else:
            await q.edit_message_reply_markup(None)
    except Exception:
        pass
    asyncio.create_task(run_job(update, url, mode, lang))


async def post_init(app: Application):
    from telegram import BotCommand
    await app.bot.set_my_commands([
        BotCommand("start", "Start / شروع"),
        BotCommand("language", "Language / زبان"),
        BotCommand("help", "Guide / راهنما"),
        BotCommand("about", "About / درباره"),
    ])
    await app.bot.set_my_short_description(
        "Send any link, get the file 🎁 | هر لینکی بدی، فایلش رو میارم\nBy Alireza Rajabi | The Tuned Series"
    )
    await app.bot.set_my_description(
        "🎛 All in One Tuned  |  The Tuned Series\n\n"
        "▶️ YouTube  📸 Instagram  🎵 TikTok\n💚 Spotify  ✖️ X  📌 Pinterest  📘 Facebook\n"
        "🌍 + 1800 more sites\n\n"
        "🇬🇧 Send a link, get the video, photo or MP3.\n"
        "🇮🇷 لینک بفرست، ویدیو، عکس یا آهنگش رو تحویل بگیر.\n\n"
        "👇 Tap START / استارت رو بزن\n\n"
        "Made by Alireza Rajabi · ساخته‌ی علیرضا رجبی"
    )


def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is missing. Put it in the .env file.")
    builder = Application.builder().token(BOT_TOKEN).concurrent_updates(True)
    if LOCAL_API_URL:
        builder = builder.base_url(LOCAL_API_URL).base_file_url(LOCAL_API_URL.replace("/bot", "/file/bot")).local_mode(True)
    builder = builder.persistence(PicklePersistence(filepath=str(HERE / "state.pickle")))
    app = builder.read_timeout(600).write_timeout(600).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("language", language_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("about", about_cmd))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT | filters.CAPTION, on_message))
    log.info("Bot is running. Max upload: %s MB", MAX_MB)
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
