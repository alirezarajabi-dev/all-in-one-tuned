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
    filters,
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ALLOWED_USERS = {int(x) for x in os.getenv("ALLOWED_USERS", "").replace(" ", "").split(",") if x}
COOKIES_FILE = os.getenv("COOKIES_FILE", "")
LOCAL_API_URL = os.getenv("LOCAL_API_URL", "")  # e.g. http://localhost:8081/bot
MAX_PARALLEL = int(os.getenv("MAX_PARALLEL", "3"))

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
HERE = Path(__file__).parent
WELCOME_IMG = HERE / "welcome.png"
SIGN = "\n\n🎛 <b>All in One Tuned</b> · از سری Tuned علیرضا رجبی"

PLATFORMS = [
    ("youtu", "▶️", "یوتیوب"), ("instagram.com", "📸", "اینستاگرام"), ("tiktok.com", "🎵", "تیک‌تاک"),
    ("spotify", "💚", "اسپاتیفای"), ("x.com", "✖️", "ایکس"), ("twitter.com", "✖️", "ایکس"),
    ("pinterest", "📌", "پینترست"), ("pin.it", "📌", "پینترست"), ("facebook.com", "📘", "فیسبوک"),
    ("fb.watch", "📘", "فیسبوک"), ("soundcloud", "☁️", "ساندکلاد"), ("reddit", "👽", "ردیت"),
    ("vimeo", "🎞", "ویمئو"), ("twitch", "🟣", "توییچ"), ("aparat", "🎬", "آپارات"),
]

WAIT_LINES = [
    "🛠 دارم آچارکشیش می‌کنم...",
    "🎣 قلاب رو انداختم، داره میاد...",
    "🚚 فایل سوار وانت شد، تو راهه...",
    "🍳 داره جا میفته، یه کم صبر...",
    "🎛 دارم تیونش می‌کنم...",
    "🐢 اینترنت اون ور کنده، ولی میاد...",
]


def platform_of(url: str):
    for key, emoji, name in PLATFORMS:
        if key in url:
            return emoji, name
    return "🌐", "این سایت"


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
    size_cap = f"[filesize<{MAX_MB}M]"
    if audio_only:
        fmt = "bestaudio/best"
    else:
        fmt = (
            f"bv*[ext=mp4]{size_cap}+ba[ext=m4a]/"
            f"b[ext=mp4]{size_cap}/"
            f"bv*{size_cap}+ba/b{size_cap}/"
            "bv*[height<=720]+ba/b[height<=720]/best"
        )
    opts = {
        "outtmpl": str(folder / "%(title).80s [%(id)s].%(ext)s"),
        "format": fmt,
        "merge_output_format": "mp4",
        "noplaylist": False,
        "playlistend": 20,
        "quiet": True,
        "no_warnings": True,
        "restrictfilenames": False,
        "windowsfilenames": True,
        "concurrent_fragment_downloads": 4,
    }
    if audio_only:
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"},
            {"key": "FFmpegMetadata"},
            {"key": "EmbedThumbnail"},
        ]
        opts["writethumbnail"] = True
    if COOKIES_FILE and Path(COOKIES_FILE).exists():
        opts["cookiefile"] = COOKIES_FILE
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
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


def spotify_download(url: str, folder: Path) -> list[Path]:
    """spotdl reads track info from Spotify and grabs the matching audio from YouTube."""
    cmd = [
        "spotdl", "download", url,
        "--output", str(folder / "{artists} - {title}.{output-ext}"),
        "--format", "mp3",
        "--bitrate", "192k",
        "--threads", "4",
    ]
    subprocess.run(cmd, capture_output=True, timeout=1800)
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
    return gallery_download(url, folder)


# ---------- sending ----------

async def send_files(update: Update, files: list[Path]) -> int:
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
                    await chat.send_video(h, caption=f"🎬 {f.stem[:900]}{SIGN}", parse_mode="HTML", supports_streaming=True, **kw)
                elif ext in AUDIO_EXT:
                    await chat.send_audio(h, title=f.stem[:200], caption=SIGN.strip(), parse_mode="HTML", **kw)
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
            f"🐘 {len(too_big)} تا فایل از {MAX_MB} مگ چاق‌تر بود و تلگرام راهش نداد.\n"
            "گزینه‌ی 🎧 فقط صدا رو امتحان کن یا یه ویدیوی کوتاه‌تر بفرست."
        )
    return sent


async def run_job(update: Update, url: str, mode: str):
    chat = update.effective_chat
    emoji, name = platform_of(url)
    status = await chat.send_message(f"{emoji} رفتم سراغ {name}... {WAIT_LINES[0]}")

    async def cheer():
        i = 1
        while True:
            await asyncio.sleep(6)
            try:
                await status.edit_text(f"{emoji} {WAIT_LINES[i % len(WAIT_LINES)]}")
            except Exception:
                pass
            i += 1

    ticker = asyncio.create_task(cheer())
    folder = Path(tempfile.mkdtemp(prefix="dl_"))
    try:
        async with slots:
            await chat.send_action(ChatAction.UPLOAD_DOCUMENT)
            files = await asyncio.to_thread(download, url, folder, mode)
            ticker.cancel()
            if not files:
                await status.edit_text(
                    "🙈 این یکی رو نتونستم بیارم.\n"
                    "شاید پیج خصوصیه، پاک شده یا لاگین می‌خواد. یه لینک دیگه امتحان کن."
                )
                return
            await status.edit_text(f"📦 گرفتمش! دارم {len(files)} تا فایل رو برات می‌فرستم...")
            sent = await send_files(update, files)
            if sent:
                await status.delete()
            else:
                await status.edit_text("😵 دانلود شد ولی تلگرام موقع فرستادن قهر کرد. دوباره بفرست.")
    except Exception as e:
        log.exception("job failed")
        await status.edit_text("🤕 یه چیزی خراب شد. یه بار دیگه لینک رو بفرست.")
    finally:
        ticker.cancel()
        shutil.rmtree(folder, ignore_errors=True)


# ---------- handlers ----------

WELCOME = (
    "Hey there 👋 I'm <b>All in One Tuned</b>.\n"
    "Drop any link, get the file 🎁\n\n"
    "سلام رفیق 👋\n\n"
    "من <b>All in One Tuned</b> هستم.\n"
    "هر لینکی داری بنداز اینجا، فایلش رو تحویل بگیر 🎁\n\n"
    "▶️ یوتیوب  📸 اینستاگرام  🎵 تیک‌تاک\n"
    "💚 اسپاتیفای  ✖️ ایکس  📌 پینترست\n"
    "📘 فیسبوک  ☁️ ساندکلاد  👽 ردیت\n"
    "و بیشتر از ۱۸۰۰ سایت دیگه 🌍"
)

HELP = (
    "📖 <b>راهنمای سریع</b>\n\n"
    "1️⃣ لینک رو کپی کن\n"
    "2️⃣ اینجا پیستش کن\n"
    "3️⃣ بگو 🎬 ویدیو می‌خوای یا 🎧 فقط صدا\n"
    "4️⃣ تمام! 🎉\n\n"
    "💡 لینک اسپاتیفای مستقیم MP3 با کاور میاد.\n"
    "💡 تا ۵ تا لینک رو هم می‌تونی یه‌جا بفرستی.\n"
    f"💡 سقف حجم هر فایل: {MAX_MB} مگ"
)

ABOUT = (
    "🎛 <b>All in One Tuned</b>\n"
    "یکی از اپ‌های سری <b>Tuned</b>\n\n"
    "ساخته‌ی <b>علیرضا رجبی</b> (AR)\n"
    "🌐 alirezarajabi.com"
)

MENU = InlineKeyboardMarkup([[
    InlineKeyboardButton("📖 راهنما", callback_data="menu|help"),
    InlineKeyboardButton("🎛 درباره", callback_data="menu|about"),
]])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    text = WELCOME + SIGN
    if WELCOME_IMG.exists():
        with open(WELCOME_IMG, "rb") as h:
            await update.message.reply_photo(h, caption=text, parse_mode="HTML", reply_markup=MENU)
    else:
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=MENU)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if allowed(update):
        await update.message.reply_text(HELP, parse_mode="HTML")


async def about_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if allowed(update):
        await update.message.reply_text(ABOUT, parse_mode="HTML", disable_web_page_preview=True)


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    text = update.message.text or update.message.caption or ""
    urls = URL_RE.findall(text)
    if not urls:
        await update.message.reply_text("🤔 لینک کو؟ یه لینک بفرست تا برات بیارمش.")
        return
    for url in urls[:5]:
        if is_spotify(url) or is_audio_site(url):
            asyncio.create_task(run_job(update, url, "audio"))
            continue
        key = uuid.uuid4().hex[:10]
        context.user_data[key] = url
        emoji, name = platform_of(url)
        buttons = InlineKeyboardMarkup([[
            InlineKeyboardButton("🎬 ویدیو / عکس", callback_data=f"video|{key}"),
            InlineKeyboardButton("🎧 فقط صدا", callback_data=f"audio|{key}"),
        ]])
        await update.message.reply_text(
            f"{emoji} لینک {name} رو گرفتم!\nچی برات بیارم؟",
            reply_markup=buttons, reply_to_message_id=update.message.message_id,
        )


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    mode, key = q.data.split("|", 1)
    if mode == "menu":
        await q.message.reply_text(HELP if key == "help" else ABOUT, parse_mode="HTML", disable_web_page_preview=True)
        return
    url = context.user_data.pop(key, None)
    if not url:
        await q.edit_message_text("⌛ این لینک تاریخ مصرفش گذشته، دوباره بفرستش.")
        return
    await q.edit_message_text("🎬 اوکی، ویدیو!" if mode == "video" else "🎧 اوکی، فقط صدا!")
    asyncio.create_task(run_job(update, url, mode))


async def post_init(app: Application):
    from telegram import BotCommand
    await app.bot.set_my_commands([
        BotCommand("start", "شروع دوباره"),
        BotCommand("help", "راهنما"),
        BotCommand("about", "درباره‌ی ربات"),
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
    app = builder.read_timeout(600).write_timeout(600).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("about", about_cmd))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT | filters.CAPTION, on_message))
    log.info("Bot is running. Max upload: %s MB", MAX_MB)
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
