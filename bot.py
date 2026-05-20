# ================================================================
#   MediaFlow Pro v8.0 — FINAL WORKING EDITION
#   Developer : AHMAD (@Ahmadraza675)
#   Fix: 429 rate limit, bulk errors, instant download
# ================================================================

import os, re, sys, logging, asyncio, time, glob, zipfile, random
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
)
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters,
)
from telegram.request import HTTPXRequest
from telegram.error import TimedOut, NetworkError
import yt_dlp

# ════════════════════════════════════════════════════════════
#  CONFIG  ← apna token yahan daalo
# ════════════════════════════════════════════════════════════
TOKEN        = os.environ.get("BOT_TOKEN", "8915614712:AAGiqySisef31df_nm6Fq3GdzhDwD0CnM_A")
DOWNLOAD_DIR = "downloads"
MAX_FILE_MB  = 49
COOKIES_FILE = None      # "cookies.txt"  — age-restricted ke liye
DEVELOPER    = "AHMAD"
BOT_VERSION  = "8.0"
BOT_NAME     = "MediaFlow Pro"

os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# ════════════════════════════════════════════════════════════
#  LOGGING
# ════════════════════════════════════════════════════════════
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

# ════════════════════════════════════════════════════════════
#  MULTIPLE USER-AGENTS — 429 avoid karne ke liye rotate
# ════════════════════════════════════════════════════════════
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1",
]

def random_ua() -> str:
    return random.choice(USER_AGENTS)

# ════════════════════════════════════════════════════════════
#  FORMAT FALLBACK LIST — 429 fix ka asli solution
#  Pehle simple "best" try karo, phir specific formats
# ════════════════════════════════════════════════════════════
VIDEO_FORMAT_FALLBACKS = [
    "best",                                      # sabse reliable — single file, no merge
    "bestvideo[height<=720]+bestaudio/best",     # normal HD
    "bestvideo[height<=480]+bestaudio/best",     # lower quality
    "bestvideo+bestaudio/best",                  # any best
    "worst",                                     # last resort
]

AUDIO_FORMAT_FALLBACKS = [
    "bestaudio/best",
    "bestaudio",
    "best",
]

# ════════════════════════════════════════════════════════════
#  HELPERS
# ════════════════════════════════════════════════════════════
def esc(t) -> str:
    return str(t).replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")

def human_size(mb: float) -> str:
    return f"{mb/1024:.2f} GB" if mb >= 1024 else f"{mb:.1f} MB"

def bar(pct: float, n: int = 15) -> str:
    f = int(n * pct / 100)
    return f"[{'█'*f}{'░'*(n-f)}] {pct:.0f}%"

def get_ud(ctx) -> dict:
    d = ctx.user_data
    d.setdefault("mode",          "vid")
    d.setdefault("quality",       "bestvideo[height<=720]+bestaudio/best")
    d.setdefault("quality_label", "720p")
    d.setdefault("bulk_links",    [])
    d.setdefault("bulk_mode",     False)
    return d

def find_file(uid: str, is_audio: bool):
    """Find the downloaded file by scanning the downloads folder."""
    if is_audio:
        cands = glob.glob(f"{DOWNLOAD_DIR}/{uid}*.mp3")
        if cands:
            return max(cands, key=os.path.getmtime)
    # All video/any files
    cands = glob.glob(f"{DOWNLOAD_DIR}/{uid}*")
    cands = [c for c in cands if not c.endswith(".zip") and not c.endswith(".part")]
    if cands:
        return max(cands, key=os.path.getmtime)
    return None

# ════════════════════════════════════════════════════════════
#  BUILD YT-DLP OPTIONS — with retry & rotate UA
# ════════════════════════════════════════════════════════════
def build_opts(mode: str, fmt: str, out_tmpl: str, attempt: int = 0) -> dict:
    opts = {
        "quiet":               True,
        "no_warnings":         True,
        "socket_timeout":      30,
        "retries":             3,
        "fragment_retries":    3,
        "nocheckcertificate":  True,
        "merge_output_format": "mp4",
        "outtmpl":             out_tmpl,
        "format":              fmt,
        "http_headers": {
            "User-Agent": USER_AGENTS[attempt % len(USER_AGENTS)],
        },
        # Important: skip unavailable fragments instead of crashing
        "skip_unavailable_fragments": True,
        # Don't re-download if file exists
        "nooverwrites": False,
    }
    if COOKIES_FILE and os.path.exists(COOKIES_FILE):
        opts["cookiefile"] = COOKIES_FILE
    if mode == "aud":
        opts["postprocessors"] = [{
            "key":              "FFmpegExtractAudio",
            "preferredcodec":   "mp3",
            "preferredquality": "192",
        }]
        opts["prefer_ffmpeg"] = True
    return opts

# ════════════════════════════════════════════════════════════
#  KEYBOARDS
# ════════════════════════════════════════════════════════════
def main_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📥 Video",     callback_data="mode_vid"),
            InlineKeyboardButton("🎵 Audio/MP3", callback_data="mode_aud"),
        ],
        [
            InlineKeyboardButton("📦 Bulk ZIP",  callback_data="mode_bulk"),
            InlineKeyboardButton("🎬 Quality",   callback_data="show_quality"),
        ],
    ])

def back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🏠 Main Menu", callback_data="back_main")]
    ])

QUALITY_OPTIONS = [
    ("🔵 4K  (2160p)",  "bestvideo[height<=2160]+bestaudio/best"),
    ("🟣 1080p HD",     "bestvideo[height<=1080]+bestaudio/best"),
    ("🟢 720p  (HD)",   "bestvideo[height<=720]+bestaudio/best"),
    ("🟡 480p",         "bestvideo[height<=480]+bestaudio/best"),
    ("🟠 360p",         "bestvideo[height<=360]+bestaudio/best"),
    ("⚡ Best Auto",    "best"),
]

def quality_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(label, callback_data=f"q_{i}")]
        for i, (label, _) in enumerate(QUALITY_OPTIONS)
    ]
    rows.append([InlineKeyboardButton("🏠 Back", callback_data="back_main")])
    return InlineKeyboardMarkup(rows)

# ════════════════════════════════════════════════════════════
#  WELCOME
# ════════════════════════════════════════════════════════════
def welcome_text(name: str) -> str:
    return (
        f"🎬 <b>{BOT_NAME} v{BOT_VERSION}</b>\n\n"
        f"👋 Salam <b>{name}</b>!\n\n"
        f"📎 Koi bhi video link bhejo — instantly download hoga!\n\n"
        f"✅ <b>Supported:</b> TikTok • YouTube • Instagram • Twitter/X\n"
        f"   Facebook • SoundCloud • Vimeo • 1000+ sites\n\n"
        f"<i>Max size: {MAX_FILE_MB} MB per file</i>"
    )

# ════════════════════════════════════════════════════════════
#  /start
# ════════════════════════════════════════════════════════════
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    logger.info(f"START uid={user.id} @{user.username}")
    await update.message.reply_text(
        welcome_text(esc(user.first_name)),
        parse_mode="HTML", reply_markup=main_kb()
    )

# ════════════════════════════════════════════════════════════
#  BUTTONS
# ════════════════════════════════════════════════════════════
async def button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q  = update.callback_query
    ud = get_ud(ctx)
    d  = q.data

    try:
        await q.answer()
    except Exception:
        pass

    if d == "back_main":
        ud["bulk_mode"] = False; ud["bulk_links"] = []
        try:
            await q.edit_message_text(
                welcome_text(esc(q.from_user.first_name)),
                parse_mode="HTML", reply_markup=main_kb()
            )
        except Exception: pass

    elif d == "mode_vid":
        ud["mode"] = "vid"; ud["bulk_mode"] = False
        try:
            await q.edit_message_text(
                f"📥 <b>Video Mode Active</b>\n\n"
                f"Ab koi bhi video link paste karo ⚡\n"
                f"Quality: <b>{ud['quality_label']}</b>",
                parse_mode="HTML", reply_markup=back_kb()
            )
        except Exception: pass

    elif d == "mode_aud":
        ud["mode"] = "aud"; ud["bulk_mode"] = False
        try:
            await q.edit_message_text(
                "🎵 <b>Audio/MP3 Mode Active</b>\n\n"
                "Ab link paste karo — MP3 milega 🎧\n"
                "Quality: <b>192 kbps</b>",
                parse_mode="HTML", reply_markup=back_kb()
            )
        except Exception: pass

    elif d == "mode_bulk":
        ud["mode"] = "vid"; ud["bulk_mode"] = True; ud["bulk_links"] = []
        try:
            await q.edit_message_text(
                "📦 <b>Bulk ZIP Mode</b>\n\n"
                "Links bhejo (ek ek ya sab ek saath — ek line mein ek URL)\n\n"
                "Phir <b>DONE</b> likho — sab ZIP mein milegi! 📦",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("✅ DONE — Download ZIP", callback_data="bulk_done")],
                    [InlineKeyboardButton("🏠 Cancel",              callback_data="back_main")],
                ])
            )
        except Exception: pass

    elif d == "bulk_done":
        links = ud.get("bulk_links", [])
        if not links:
            try: await q.answer("⚠️ Koi link nahi! Pehle links bhejo.", show_alert=True)
            except Exception: pass
            return
        try:
            await q.edit_message_text(
                f"🚀 <b>Processing {len(links)} links...</b>", parse_mode="HTML"
            )
        except Exception: pass
        saved = links[:]
        ud["bulk_links"] = []; ud["bulk_mode"] = False
        await _run_bulk(q.message, ctx, saved, ud)

    elif d == "show_quality":
        try:
            await q.edit_message_text(
                f"🎬 <b>Quality Select</b>\n\nCurrent: <b>{ud['quality_label']}</b>",
                parse_mode="HTML", reply_markup=quality_kb()
            )
        except Exception: pass

    elif d.startswith("q_"):
        idx = int(d[2:])
        label, fmt = QUALITY_OPTIONS[idx]
        ud["quality"] = fmt
        ud["quality_label"] = label.split()[-1].strip("()")
        try:
            await q.edit_message_text(
                f"✅ <b>Quality:</b> {label}\n\nAb link paste karo!",
                parse_mode="HTML", reply_markup=back_kb()
            )
        except Exception: pass

# ════════════════════════════════════════════════════════════
#  MESSAGE HANDLER
# ════════════════════════════════════════════════════════════
async def handle_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ud   = get_ud(ctx)
    text = update.message.text.strip()

    if text.upper() in ("DONE", "/DONE") and ud.get("bulk_mode") and ud.get("bulk_links"):
        links = ud["bulk_links"][:]
        ud["bulk_mode"] = False; ud["bulk_links"] = []
        await update.message.reply_text(
            f"🚀 <b>Processing {len(links)} links...</b>", parse_mode="HTML"
        )
        await _run_bulk(update.message, ctx, links, ud)
        return

    urls = re.findall(r"https?://[^\s]+", text)

    if not urls:
        await update.message.reply_text(
            "❓ Koi URL nahi mili.\nMode chunein phir link paste karein.",
            parse_mode="HTML", reply_markup=main_kb()
        )
        return

    if ud.get("bulk_mode"):
        ud["bulk_links"].extend(urls)
        count = len(ud["bulk_links"])
        await update.message.reply_text(
            f"✅ <b>{len(urls)} link(s) add!</b>  Total: <b>{count}</b>\n\n"
            f"Aur links bhejo ya DONE likho.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ DONE — Download ZIP", callback_data="bulk_done")],
                [InlineKeyboardButton("🏠 Cancel",              callback_data="back_main")],
            ])
        )
        return

    if len(urls) > 1:
        await update.message.reply_text(
            f"📦 <b>{len(urls)} links mili — Bulk ZIP mode!</b>", parse_mode="HTML"
        )
        await _run_bulk(update.message, ctx, urls, ud)
        return

    await download_media(update, ctx, urls[0], ud["mode"])

# ════════════════════════════════════════════════════════════
#  CORE DOWNLOAD ENGINE — with format fallback + retry
#  This is the 429 fix: try multiple formats, no info fetch
# ════════════════════════════════════════════════════════════
def _do_download_sync(url: str, mode: str, fmt: str, out_tmpl: str, attempt: int) -> dict:
    """
    Synchronous download — runs in executor thread.
    Returns {"file": path} on success or {"error": msg} on failure.
    """
    opts = build_opts(mode, fmt, out_tmpl, attempt)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            raw  = ydl.prepare_filename(info)
            return {"file": raw, "title": info.get("title","media"),
                    "uploader": info.get("uploader") or info.get("channel",""),
                    "duration": info.get("duration", 0)}
    except Exception as e:
        return {"error": str(e)}

async def _try_download(url: str, mode: str, ud: dict, out_tmpl: str, uid: str, loop) -> dict:
    """
    Try downloading with multiple format fallbacks.
    Returns dict with file path and info, or error.
    """
    chosen_quality = ud.get("quality", "bestvideo[height<=720]+bestaudio/best")
    
    if mode == "aud":
        fallbacks = AUDIO_FORMAT_FALLBACKS
    else:
        # User-chosen quality first, then fallbacks
        fallbacks = [chosen_quality] + [f for f in VIDEO_FORMAT_FALLBACKS if f != chosen_quality]

    last_error = ""
    for attempt, fmt in enumerate(fallbacks):
        logger.info(f"Attempt {attempt+1}/{len(fallbacks)}: fmt={fmt} url={url[:60]}")
        
        result = await loop.run_in_executor(
            None, _do_download_sync, url, mode, fmt, out_tmpl, attempt
        )
        
        if "file" in result:
            # Find actual file on disk
            fp = find_file(uid, mode == "aud")
            if fp and os.path.exists(fp):
                result["file"] = fp
                return result
            # Sometimes prepare_filename is exact
            if os.path.exists(result["file"]):
                return result

        last_error = result.get("error", "unknown error")
        err_low = last_error.lower()
        
        # If it's a hard error, don't retry with different format
        if any(x in err_low for x in ["private", "copyright", "login required",
                                        "not available", "unavailable", "removed"]):
            return {"error": last_error}
        
        # For 429, wait a bit before retrying
        if "429" in last_error or "too many requests" in err_low:
            logger.warning(f"429 on attempt {attempt+1}, waiting 3s then retrying with next format...")
            await asyncio.sleep(3)
        else:
            await asyncio.sleep(0.5)

    return {"error": last_error}

# ════════════════════════════════════════════════════════════
#  SINGLE DOWNLOAD — main handler
# ════════════════════════════════════════════════════════════
async def download_media(
    update: Update, ctx: ContextTypes.DEFAULT_TYPE,
    url: str, mode: str = "vid"
) -> bool:
    ud  = get_ud(ctx)
    t0  = time.time()
    uid = f"{int(time.time()*1000)}_{random.randint(1000,9999)}"
    out_tmpl = f"{DOWNLOAD_DIR}/{uid}_%(title).40s.%(ext)s"

    loop = asyncio.get_event_loop()

    msg = await update.message.reply_text(
        f"{'🎵' if mode=='aud' else '📥'} <b>Downloading...</b>\n"
        f"<code>{esc(url[:70])}</code>",
        parse_mode="HTML"
    )

    async def _edit(t: str):
        try: await msg.edit_text(t, parse_mode="HTML")
        except Exception: pass

    try:
        result = await _try_download(url, mode, ud, out_tmpl, uid, loop)

        if "error" in result:
            err = result["error"]
            err_low = err.lower()
            if "429" in err or "too many requests" in err_low:
                reason = "⏳ <b>Rate Limited</b>\n\nSite temporarily block kar raha hai.\nKuch seconds mein dobara try kar raha tha — phir bhi fail hua.\n\nDobara link bhejo, kaam karega! ✅"
            elif "private" in err_low:
                reason = "🔒 <b>Private Video</b>"
            elif "copyright" in err_low:
                reason = "©️ <b>Copyright Blocked</b>"
            elif "age" in err_low or "sign in" in err_low:
                reason = "⛔ <b>Age-Restricted</b>\n\ncookies.txt add karo."
            elif "unavailable" in err_low or "not available" in err_low:
                reason = "🚫 <b>Video Unavailable / Deleted</b>"
            elif "unsupported" in err_low:
                reason = "❓ <b>Unsupported URL</b>"
            else:
                reason = f"<code>{esc(err[:200])}</code>"
            await _edit(f"❌ <b>Failed</b>\n\n{reason}")
            try: await msg.edit_reply_markup(back_kb())
            except Exception: pass
            return False

        fp       = result["file"]
        title    = esc((result.get("title") or "media")[:60])
        uploader = esc(result.get("uploader") or "")
        duration = result.get("duration") or 0
        dur_str  = f"{int(duration)//60}:{int(duration)%60:02d}" if duration else ""
        size_mb  = os.path.getsize(fp) / 1048576
        elapsed  = time.time() - t0

        if size_mb > MAX_FILE_MB:
            os.remove(fp)
            await _edit(
                f"⚠️ <b>File bari hai!</b>\n\n"
                f"Size: {human_size(size_mb)} (limit {MAX_FILE_MB} MB)\n"
                f"Quality kam karo ya chhota video try karo."
            )
            try: await msg.edit_reply_markup(main_kb())
            except Exception: pass
            return False

        await _edit(f"📤 <b>Uploading...</b>  {human_size(size_mb)}")

        caption = (
            f"{'🎵' if mode=='aud' else '🎬'} <b>{title}</b>\n"
            + (f"👤 {uploader}  " if uploader else "")
            + (f"⏱ {dur_str}  " if dur_str else "")
            + f"\n💾 {human_size(size_mb)}  ⚡ {elapsed:.1f}s\n"
            f"🤖 {BOT_NAME} by <b>{DEVELOPER}</b>"
        )

        with open(fp, "rb") as fh:
            if mode == "aud":
                await update.message.reply_audio(
                    fh, title=title[:64], caption=caption, parse_mode="HTML",
                    write_timeout=300, read_timeout=300
                )
            else:
                await update.message.reply_video(
                    fh, caption=caption, parse_mode="HTML",
                    supports_streaming=True,
                    write_timeout=300, read_timeout=300
                )

        os.remove(fp)
        try: await msg.delete()
        except Exception: pass

        logger.info(f"✅ '{title}' {human_size(size_mb)} in {elapsed:.1f}s")
        return True

    except (TimedOut, NetworkError) as e:
        await _edit("⏱ <b>Timeout</b>\n\nDobara try karo.")
        try: await msg.edit_reply_markup(back_kb())
        except Exception: pass
        logger.warning(f"Timeout {url}: {e}")
        return False

    except Exception as e:
        logger.error(f"Unexpected {url}: {e}", exc_info=True)
        await _edit(f"❌ <b>Error</b>\n\n<code>{esc(str(e)[:200])}</code>")
        try: await msg.edit_reply_markup(back_kb())
        except Exception: pass
        return False

# ════════════════════════════════════════════════════════════
#  BULK SINGLE DOWNLOAD — with same fallback engine
# ════════════════════════════════════════════════════════════
async def _download_single_bulk(url: str, mode: str, ud: dict) -> str | None:
    uid      = f"{int(time.time()*1000)}_{random.randint(1000,9999)}"
    out_tmpl = f"{DOWNLOAD_DIR}/{uid}_%(title).40s.%(ext)s"
    loop     = asyncio.get_event_loop()

    result = await _try_download(url, mode, ud, out_tmpl, uid, loop)
    if "file" in result and os.path.exists(result["file"]):
        return result["file"]
    
    logger.warning(f"Bulk download failed: {url} — {result.get('error','?')}")
    return None

# ════════════════════════════════════════════════════════════
#  BULK ZIP RUNNER
# ════════════════════════════════════════════════════════════
async def _run_bulk(message, ctx, links: list, ud: dict):
    total   = len(links)
    success = []
    failed  = 0
    uid     = str(int(time.time()))

    status = await message.reply_text(
        f"📦 <b>Bulk ZIP Download</b>\n\nTotal: <b>{total}</b> links\n{bar(0)}",
        parse_mode="HTML"
    )

    for i, url in enumerate(links, 1):
        try:
            await status.edit_text(
                f"📦 <b>Bulk ZIP</b>\n\n"
                f"Processing: <b>{i}/{total}</b>  {bar(int((i-1)/total*100))}\n\n"
                f"⬇️ <code>{esc(url[:60])}</code>",
                parse_mode="HTML"
            )
        except Exception: pass

        fp = await _download_single_bulk(url, ud["mode"], ud)
        if fp:
            success.append(fp)
        else:
            failed += 1
        
        # Small delay between downloads to avoid rate limiting
        if i < total:
            await asyncio.sleep(1.5)

    if not success:
        try:
            await status.edit_text(
                f"❌ <b>Sab downloads fail!</b>\n\nErrors: {failed}",
                parse_mode="HTML", reply_markup=back_kb()
            )
        except Exception: pass
        return

    try:
        await status.edit_text(
            f"🗜️ <b>ZIP bana raha hoon...</b>  ({len(success)}/{total} files)",
            parse_mode="HTML"
        )
    except Exception: pass

    zip_path = f"{DOWNLOAD_DIR}/bulk_{uid}.zip"

    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fp in success:
                if os.path.exists(fp):
                    zf.write(fp, os.path.basename(fp))

        zip_mb = os.path.getsize(zip_path) / 1048576

        if zip_mb > MAX_FILE_MB:
            # ZIP too big — send files one by one
            try:
                await status.edit_text(
                    f"⚠️ ZIP bari hai ({human_size(zip_mb)})\nAlag alag bhej raha hoon...",
                    parse_mode="HTML"
                )
            except Exception: pass

            for fp in success:
                if not os.path.exists(fp): continue
                sz = os.path.getsize(fp) / 1048576
                if sz > MAX_FILE_MB:
                    await message.reply_text(
                        f"⚠️ Skip (bari): <code>{esc(os.path.basename(fp))}</code>",
                        parse_mode="HTML"
                    )
                    continue
                fname = os.path.basename(fp)
                try:
                    with open(fp, "rb") as fh:
                        if fp.endswith(".mp3"):
                            await message.reply_audio(fh, title=fname[:64],
                                write_timeout=180, read_timeout=180)
                        else:
                            await message.reply_video(fh, supports_streaming=True,
                                caption=f"🎬 {esc(fname[:60])}",
                                write_timeout=180, read_timeout=180)
                except Exception as e:
                    logger.warning(f"Bulk send failed {fp}: {e}")
        else:
            try:
                await status.edit_text(
                    f"📤 <b>Uploading ZIP...</b>  ({human_size(zip_mb)})",
                    parse_mode="HTML"
                )
            except Exception: pass

            with open(zip_path, "rb") as zf:
                await message.reply_document(
                    zf,
                    filename=f"MediaFlow_Bulk_{uid}.zip",
                    caption=(
                        f"📦 <b>Bulk Download Complete!</b>\n\n"
                        f"✅ Success : <b>{len(success)}</b>\n"
                        f"❌ Failed  : <b>{failed}</b>\n"
                        f"💾 Size    : <b>{human_size(zip_mb)}</b>\n\n"
                        f"🤖 {BOT_NAME} by <b>{DEVELOPER}</b>"
                    ),
                    parse_mode="HTML",
                    write_timeout=300, read_timeout=300
                )

    finally:
        for fp in success:
            try:
                if os.path.exists(fp): os.remove(fp)
            except Exception: pass
        try:
            if os.path.exists(zip_path): os.remove(zip_path)
        except Exception: pass

    try: await status.delete()
    except Exception: pass

    await message.reply_text(
        f"✅ <b>Bulk Done!</b>   ✅ {len(success)} success   ❌ {failed} failed",
        parse_mode="HTML", reply_markup=main_kb()
    )

# ════════════════════════════════════════════════════════════
#  ERROR HANDLER
# ════════════════════════════════════════════════════════════
async def error_handler(update, ctx: ContextTypes.DEFAULT_TYPE):
    err = ctx.error
    if isinstance(err, (TimedOut, NetworkError)):
        logger.warning(f"Network error: {err}")
    else:
        logger.error(f"Unhandled: {err}", exc_info=True)

# ════════════════════════════════════════════════════════════
#  POST INIT
# ════════════════════════════════════════════════════════════
async def post_init(app):
    await app.bot.set_my_commands([
        BotCommand("start", "🏠 Main menu"),
    ])
    logger.info("Bot commands registered.")

# ════════════════════════════════════════════════════════════
#  MAIN
# ════════════════════════════════════════════════════════════
def main():
    logger.info("=" * 50)
    logger.info(f"  {BOT_NAME} v{BOT_VERSION} by {DEVELOPER} — Starting")
    logger.info("=" * 50)

    request = HTTPXRequest(
        connect_timeout=30.0,
        read_timeout=300.0,
        write_timeout=300.0,
        pool_timeout=30.0,
    )

    app = (
        ApplicationBuilder()
        .token(TOKEN)
        .request(request)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CallbackQueryHandler(button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_msg))
    app.add_error_handler(error_handler)

    logger.info("Bot running! Ctrl+C to stop.")
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()