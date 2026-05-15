# NewsMain_Full.py — ＮｅｗＮｅｗｓ™ Discord Bot v4.0
# Fixes in this version:
#  - Spam/duplicate fix: message.id dedup set (_seen_msgs), guaranteed single fire
#  - PermissionError: direct .write_text(), no .tmp rename
#  - pending_id KeyError: .get('pending_id', make_id()) safe access everywhere
#  - Missing IDs: !whatuknow auto-assigns IDs to old facts without one
#  - send_mcc() always takes guild_id as first arg
#  - Per-server data: tokens, memory, games, letters all split by guild
#  - !learnaboutus works on both servers
#  - !credit fixed (no Member converter crash)
#  - !paycredit added
#  - !convert command (50 tokens = 1 mega)
#  - Shop fixed: free items work, gamble items work, token balance persists
#  - MCC logs EVERY rule break (any channel) + every purchase
#  - Groq AI added as 2nd fallback (OpenRouter → Groq → HuggingFace)
#  - Unsplash photo search (!photo)
#  - !announcement ai mode
#  - !letter ai mode
#  - !joinvoice joins VC and speaks latest news summary
#  - VC error 4017 handled gracefully
#  - !quizanswer <n> <A/B/C/D>
#
# pip install -U discord.py aiohttp python-dotenv
# .env: DISCORD_TOKEN, OPENROUTER_API_KEY, GROQ_API_KEY,
#       HUGGINGFACE_TOKEN, OPENWEATHER_API_KEY, NEWSAPI_KEY, UNSPLASH_KEY

import os, json, re, random, asyncio, logging, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional
import aiohttp
import discord
from discord.ext import commands, tasks
from discord import app_commands
from dotenv import load_dotenv

logging.basicConfig(level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
log = logging.getLogger("NewNews")
load_dotenv()

DISCORD_TOKEN       = os.getenv("DISCORD_TOKEN",       "").strip()
OPENROUTER_API_KEY  = os.getenv("OPENROUTER_API_KEY",  "").strip()
GROQ_API_KEY        = os.getenv("GROQ_API_KEY",        "").strip()
HUGGINGFACE_TOKEN   = os.getenv("HUGGINGFACE_TOKEN",   "").strip()
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY", "").strip()
NEWSAPI_KEY         = os.getenv("NEWSAPI_KEY",         "").strip()
UNSPLASH_KEY        = os.getenv("UNSPLASH_KEY",        "").strip()

# ── Server 1 ───────────────────────────────────────────────────────────────────
SERVER_ID  = int(os.getenv("SERVER_ID",  "1432052058290262151"))
NEWS_CH    = int(os.getenv("NEWS_CH",    "1441814461835907122"))
POLLS_CH   = int(os.getenv("POLLS_CH",   "1433553048613031976"))
QA_CH      = int(os.getenv("QA_CH",      "1433554084786602137"))
MCC_CH     = int(os.getenv("MCC_CH",     "1441530782039408844"))
BC_CH      = int(os.getenv("BC_CH",      "1441530733775556608"))
RULES_CH   = int(os.getenv("RULES_CH",   "1433553605318676502"))
VC_CH      = int(os.getenv("VC_CH",      "1432052058948894835"))

# ── Server 2 ───────────────────────────────────────────────────────────────────
SERVER2_ID = int(os.getenv("SERVER2_ID", "1415709812313952422"))
NEWS2_CH   = int(os.getenv("NEWS2_CH",   "1415709812905476121"))
QA2_CH     = int(os.getenv("QA2_CH",     "1492169874816897094"))
POLLS2_CH  = int(os.getenv("POLLS2_CH",  "1491485811898716172"))
RULES2_CH  = int(os.getenv("RULES2_CH",  "1491485670613582095"))
BC2_CH     = int(os.getenv("BC2_CH",     "1492171383806103725"))
MCC2_CH    = int(os.getenv("MCC2_CH",    "1492171490873970798"))
VC2_CH     = int(os.getenv("VC2_CH",     "1415709812905476124"))

OWNER_IDS = {1418687785442873435, 1353378115744698504}
DEN_TEAM_ROLES = {1501619867734769824, 1501619583088590949}  # Den Team role IDs (S1 & S2)

# ── Misc helpers ───────────────────────────────────────────────────────────────
def is_owner(uid):        return uid in OWNER_IDS
def is_owner_or_admin(m): return (m.id in OWNER_IDS
                                  or m.guild_permissions.administrator
                                  or any(r.id in DEN_TEAM_ROLES for r in getattr(m, "roles", [])))
ALL_BC    = {BC_CH,    BC2_CH}
ALL_QA    = {QA_CH,    QA2_CH}
ALL_MCC   = {MCC_CH,   MCC2_CH}
ALL_NEWS  = {NEWS_CH,  NEWS2_CH}
ALL_RULES = {RULES_CH, RULES2_CH}

def get_news_ch(gid):  return NEWS2_CH  if gid == SERVER2_ID else NEWS_CH
def get_mcc_ch(gid):   return MCC2_CH   if gid == SERVER2_ID else MCC_CH
def get_polls_ch(gid): return POLLS2_CH if gid == SERVER2_ID else POLLS_CH
def get_vc_ch(gid):    return VC2_CH    if gid == SERVER2_ID else VC_CH
def get_rules_ch(gid): return RULES2_CH if gid == SERVER2_ID else RULES_CH

def valid_guild(guild) -> bool:
    return guild is not None and guild.id in {SERVER_ID, SERVER2_ID}

def gkey(gid: int) -> str:
    return "s2" if gid == SERVER2_ID else "s1"

# ── Data directory — per-server files ─────────────────────────────────────────
DATA = Path(__file__).parent / "data"
DATA.mkdir(exist_ok=True)

def _sf(base: str, gid: int) -> Path:
    """Per-server file: e.g. memory_s1.json or tokens_s2.json"""
    return DATA / f"{base}_{gkey(gid)}.json"

# Shared files (moderation log is shared so owner sees all in one place)
PENDING_FILE   = DATA / "pending.json"
MOD_FILE       = DATA / "moderation.json"
LAST_NEWS_FILE = DATA / "last_news.json"

def _write(p: Path, data: dict):
    """Direct write — no .tmp rename, avoids Windows PermissionError."""
    try:
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        log.error("_write %s failed: %s", p, e)

def _read(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}

def _ensure(p: Path, default):
    if not p.exists():
        _write(p, default)

# Initialise files for both servers
for _gid in (SERVER_ID, SERVER2_ID):
    _ensure(_sf("memory",  _gid), {"facts": []})
    _ensure(_sf("tokens",  _gid), {"users": {}})
    _ensure(_sf("games",   _gid), {})
    _ensure(_sf("letters", _gid), {"letters": []})
    _ensure(_sf("quiz",    _gid), {})

_ensure(PENDING_FILE,   {"pending": []})
_ensure(MOD_FILE,       {"offenders": {}, "mod_on": True, "overnight": []})
_ensure(LAST_NEWS_FILE, {"last_run": None})

# ── Bot setup ──────────────────────────────────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guild_scheduled_events = True
intents.voice_states = True  # Required for voice/TTS

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
tree = bot.tree

BOT_PAUSED      = False
AUTONEWS_PAUSED = False
MOD_PAUSED      = False

# ── Misc helpers ───────────────────────────────────────────────────────────────
def _is_bst(dt: datetime = None) -> bool:
    """Return True if UK is currently on BST (UTC+1)."""
    import calendar
    if dt is None: dt = datetime.now(timezone.utc)
    y, m, d, h = dt.year, dt.month, dt.day, dt.hour
    def last_sun(year, month):
        last = calendar.monthrange(year, month)[1]
        for day in range(last, last-7, -1):
            if datetime(year, month, day).weekday() == 6: return day
        return last
    if m < 3 or m > 10: return False
    if 4 <= m <= 9:     return True
    if m == 3:  return (d > last_sun(y,3))  or (d == last_sun(y,3)  and h >= 1)
    if m == 10: return (d < last_sun(y,10)) or (d == last_sun(y,10) and h < 1)
    return False

def uk_now() -> datetime:
    """Return current datetime in UK local time (BST or GMT)."""
    utc = datetime.now(timezone.utc)
    return utc + timedelta(hours=1 if _is_bst(utc) else 0)

def make_id() -> str:
    """Unique ID: timestamp suffix + random = 8 chars, virtually no collision."""
    return str(int(time.time()) % 10000).zfill(4) + str(random.randint(1000, 9999))

# ── Command dedup: stops same command firing twice when bot is in 2 guilds ────
_cmd_dedup: dict = {}  # message_id -> float timestamp

def _already_ran(message_id: int) -> bool:
    """Returns True if this message was already dispatched as a command."""
    now = time.time()
    # Clear entries older than 15 seconds
    stale = [k for k, v in _cmd_dedup.items() if now - v > 15]
    for k in stale: del _cmd_dedup[k]
    if message_id in _cmd_dedup:
        return True
    _cmd_dedup[message_id] = now
    return False

async def send_mcc(guild_id: int, content: str = "", embed: discord.Embed = None):
    ch = bot.get_channel(get_mcc_ch(guild_id))
    if not ch: return
    try:
        if embed: await ch.send(content or "", embed=embed)
        else:     await ch.send(str(content)[:2000])
    except Exception as e:
        log.error("send_mcc failed: %s", e)

# ── AI: OpenRouter → Groq → HuggingFace ───────────────────────────────────────
_OR_URL    = "https://openrouter.ai/api/v1/chat/completions"
_OR_MODEL  = "openai/gpt-4o-mini"
_GQ_URL    = "https://api.groq.com/openai/v1/chat/completions"
_GQ_MODEL  = "llama3-8b-8192"
_HF_URL    = "https://api-inference.huggingface.co/models/mistralai/Mistral-7B-Instruct-v0.2"

def _groq_date_system() -> str:
    """Groq system prompt injected with today's real date so it gives current info."""
    today = datetime.now(timezone.utc).strftime("%d/%m/%Y")
    return (f"Today's date is {today}. You are a high-speed AI assistant powered by Groq. "
            "You have knowledge of recent events up to your training cutoff. "
            "When asked about news or recent updates, give the most current information you know. "
            "Be helpful, fast, and accurate. If unsure about a very recent fact, say so clearly.")

async def _try_openrouter(messages, max_tokens):
    if not OPENROUTER_API_KEY: return None
    hdrs = {"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json",
            "HTTP-Referer": "https://discord.com", "X-Title": "NewNews Bot"}
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(_OR_URL, json={"model":_OR_MODEL,"messages":messages,"max_tokens":max_tokens},
                              headers=hdrs, timeout=aiohttp.ClientTimeout(total=25)) as r:
                if r.status == 200:
                    return (await r.json())["choices"][0]["message"]["content"].strip()
                log.warning("OpenRouter %s", r.status)
    except Exception as e:
        log.warning("OpenRouter err: %s", e)
    return None

async def _try_groq(messages, max_tokens):
    if not GROQ_API_KEY: return None
    hdrs = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    # Inject date-aware system prompt into Groq messages
    groq_msgs = list(messages)
    has_system = any(m.get("role") == "system" for m in groq_msgs)
    date_sys = {"role": "system", "content": _groq_date_system()}
    if has_system:
        # Prepend date context to existing system message
        for m in groq_msgs:
            if m.get("role") == "system":
                m["content"] = _groq_date_system() + "\n\n" + m["content"]
                break
    else:
        groq_msgs = [date_sys] + groq_msgs
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(_GQ_URL, json={"model":_GQ_MODEL,"messages":groq_msgs,"max_tokens":max_tokens},
                              headers=hdrs, timeout=aiohttp.ClientTimeout(total=20)) as r:
                if r.status == 200:
                    return (await r.json())["choices"][0]["message"]["content"].strip()
                log.warning("Groq %s", r.status)
    except Exception as e:
        log.warning("Groq err: %s", e)
    return None

async def _try_hf(prompt, max_tokens):
    if not HUGGINGFACE_TOKEN: return "(AI unavailable — no API keys set)"
    hdrs = {"Authorization": f"Bearer {HUGGINGFACE_TOKEN}"}
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(_HF_URL,
                              json={"inputs": prompt, "parameters": {"max_new_tokens": min(max_tokens,400)}},
                              headers=hdrs, timeout=aiohttp.ClientTimeout(total=25)) as r:
                if r.status == 503: return "(HuggingFace loading — retry in 20s)"
                if r.status != 200: return f"(HuggingFace error {r.status})"
                d = await r.json()
                if isinstance(d, list) and d:
                    raw = d[0].get("generated_text","")
                    if raw.startswith(prompt): raw = raw[len(prompt):].strip()
                    return raw[:800] or "(empty)"
    except Exception as e:
        return f"(HuggingFace error: {e})"
    return "(AI unavailable)"

async def ai_chat(messages: list, max_tokens: int = 300) -> str:
    r = await _try_openrouter(messages, max_tokens)
    if r: return r
    r = await _try_groq(messages, max_tokens)
    if r: return r
    plain = "\n".join(m.get("content","") for m in messages)
    return await _try_hf(plain.strip(), max_tokens)

async def ai(prompt: str, system: str = "", max_tokens: int = 300) -> str:
    msgs = []
    if system: msgs.append({"role":"system","content":system})
    msgs.append({"role":"user","content":prompt})
    return await ai_chat(msgs, max_tokens)

# ── Unsplash photo search ──────────────────────────────────────────────────────
async def unsplash_photo(query: str) -> Optional[str]:
    if not UNSPLASH_KEY: return None
    hdrs = {"Authorization": f"Client-ID {UNSPLASH_KEY}"}
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("https://api.unsplash.com/search/photos",
                             params={"query":query,"per_page":1,"orientation":"landscape"},
                             headers=hdrs, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200:
                    results = (await r.json()).get("results",[])
                    if results: return results[0]["urls"]["regular"]
    except Exception: pass
    return None

# ── Weather ────────────────────────────────────────────────────────────────────
async def get_weather(city: str, country: str = "") -> Optional[dict]:
    if not OPENWEATHER_API_KEY: return None
    params = {"q": f"{city},{country}" if country else city,
              "appid": OPENWEATHER_API_KEY, "units": "metric"}
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("https://api.openweathermap.org/data/2.5/weather",
                             params=params, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200: return await r.json()
    except Exception: pass
    return None

def fmt_weather(d: dict) -> str:
    name  = d.get("name","?")
    desc  = d["weather"][0]["description"].capitalize()
    temp  = d["main"]["temp"]; feels = d["main"]["feels_like"]
    humid = d["main"]["humidity"]; wind = d["wind"]["speed"]
    icons = {"clear":"☀️","cloud":"☁️","rain":"🌧️","snow":"❄️","thunder":"⛈️","mist":"🌫️"}
    icon  = next((v for k,v in icons.items() if k in desc.lower()), "🌤️")
    return (f"{icon} **{name}** — {desc} | 🌡️ {temp:.1f}°C (feels {feels:.1f}°C) "
            f"| 💧 {humid}% | 💨 {wind} m/s")

# ── NewsAPI ────────────────────────────────────────────────────────────────────
async def fetch_news(query: str = "", page_size: int = 5) -> list:
    if not NEWSAPI_KEY: return []
    params = {"apiKey": NEWSAPI_KEY, "pageSize": page_size, "language": "en"}
    if query: params["q"] = query
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("https://newsapi.org/v2/top-headlines",
                             params=params, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200: return (await r.json()).get("articles",[])
    except Exception: pass
    return []

def fmt_article(a: dict) -> str:
    return (f"**{a.get('title','No title')}**\n"
            f"{a.get('description','')}\n{a.get('url','')}\n"
            f"*— {(a.get('source') or {}).get('name','')}*")

# ── Openings ───────────────────────────────────────────────────────────────────
NORMAL_OPENINGS = [
    "📰 This is ＮｅｗＮｅｗｓ™ bringing you the latest scoop!",
    "📢 Breaking News from ＮｅｗＮｅｗｓ™!",
    "🕵️ ＮｅｗＮｅｗｓ™ has uncovered something new…",
    "🌟 Your trusted source — ＮｅｗＮｅｗｓ™ — has fresh info!",
    "🛎 Hot off the press from ＮｅｗＮｅｗｓ™!",
    "📬 ＮｅｗＮｅｗｓ™ just delivered a fresh update to your desk!",
    "🗞️ Straight from the newsroom: ＮｅｗＮｅｗｓ™!",
    "🌍 ＮｅｗＮｅｗｓ™ with today's highlights!",
    "💡 ＮｅｗＮｅｗｓ™ brings you insights worth knowing!",
    "📡 ＮｅｗＮｅｗｓ™ is live with a new report!",
    "📖 Another story unfolds with ＮｅｗＮｅｗｓ™!",
    "📊 ＮｅｗＮｅｗｓ™ shares the latest facts and figures!",
    "🎤 Directly from the source — ＮｅｗＮｅｗｓ™!",
    "✨ Fresh reports shine from ＮｅｗＮｅｗｓ™!",
    "📌 ＮｅｗＮｅｗｓ™ pins down the latest events!",
    "🕰️ Timely updates delivered by ＮｅｗＮｅｗｓ™!",
    "📺 Live coverage powered by ＮｅｗＮｅｗｓ™!",
    "📜 The story continues with ＮｅｗＮｅｗｓ™!",
    "🔎 ＮｅｗＮｅｗｓ™ examines today's happenings!",
    "💬 ＮｅｗＮｅｗｓ™ has something worth talking about!",
    "🌐 Global highlights by ＮｅｗＮｅｗｓ™!",
    "📆 Fresh from today's headlines — ＮｅｗＮｅｗｓ™!",
    "📰 Another update rolls in from ＮｅｗＮｅｗｓ™!",
    "🛎 Ding! Breaking story at ＮｅｗＮｅｗｓ™!",
    "📢 Updates you don't want to miss — ＮｅｗＮｅｗｓ™!",
    "⚡ Lightning-fast updates from ＮｅｗＮｅｗｓ™!",
    "🔔 The alert you need, courtesy of ＮｅｗＮｅｗｓ™!",
    "📝 ＮｅｗＮｅｗｓ™ delivers a new report!",
    "📡 Transmission in progress — ＮｅｗＮｅｗｓ™ reporting!",
    "📬 Mail's here! ＮｅｗＮｅｗｓ™ brings fresh info!",
    "🌍 Headlines shaking the world, from ＮｅｗＮｅｗｓ™!",
    "📰 Stories you'll care about — from ＮｅｗＮｅｗｓ™!",
    "📊 Charts and updates live via ＮｅｗＮｅｗｓ™!",
    "🎥 Lights, camera, report! ＮｅｗＮｅｗｓ™ is here!",
    "📌 Important highlight brought to you by ＮｅｗＮｅｗｓ™!",
]
MIDDLE_OPENINGS = [
    "⚠️ Attention! ＮｅｗＮｅｗｓ™ has something you must hear!",
    "📢 Heads up — ＮｅｗＮｅｗｓ™ has a major development!",
    "🔔 Important update straight from ＮｅｗＮｅｗｓ™!",
    "🚧 ＮｅｗＮｅｗｓ™ Alert: Critical information detected!",
    "📡 ＮｅｗＮｅｗｓ™ interrupts with breaking details!",
    "⚡ Significant news incoming from ＮｅｗＮｅｗｓ™!",
    "🔎 ＮｅｗＮｅｗｓ™ has spotted something urgent!",
    "🛑 Important stop-and-read from ＮｅｗＮｅｗｓ™!",
    "📣 ＮｅｗＮｅｗｓ™ pushes out a high-priority notice!",
    "⚠️ Breaking development reported by ＮｅｗＮｅｗｓ™!",
    "🚨 ＮｅｗＮｅｗｓ™ drops an urgent story!",
    "📢 A louder call: ＮｅｗＮｅｗｓ™ says read this now!",
    "⚡ Critical update — ＮｅｗＮｅｗｓ™ brings it straight to you!",
    "🔔 A must-see alert from ＮｅｗＮｅｗｓ™!",
    "📡 ＮｅｗＮｅｗｓ™ transmits vital news!",
    "🚧 Warning sign: ＮｅｗＮｅｗｓ™ just posted this!",
    "📣 Priority message by ＮｅｗＮｅｗｓ™!",
    "⚠️ The newsroom raises the stakes — ＮｅｗＮｅｗｓ™!",
    "🚨 Something urgent just landed at ＮｅｗＮｅｗｓ™!",
    "🔔 Ring the bell — ＮｅｗＮｅｗｓ™ has new urgency!",
    "⚡ Big event ahead — ＮｅｗＮｅｗｓ™ updates you!",
    "📡 Antennas up: ＮｅｗＮｅｗｓ™ interrupts your feed!",
    "🚧 Important flash by ＮｅｗＮｅｗｓ™!",
    "📢 High-alert info from ＮｅｗＮｅｗｓ™!",
    "⚠️ Don't miss this one — ＮｅｗＮｅｗｓ™!",
    "🚨 Red flag story: ＮｅｗＮｅｗｓ™ warns you!",
    "🔎 More than usual: ＮｅｗＮｅｗｓ™ details incoming!",
    "⚡ Breaking higher-priority update from ＮｅｗＮｅｗｓ™!",
    "📣 Special report flagged by ＮｅｗＮｅｗｓ™!",
    "🚨 Stop scrolling — ＮｅｗＮｅｗｓ™ has urgent content!",
    "⚠️ Critical reading by ＮｅｗＮｅｗｓ™ — stay sharp!",
    "📡 High-priority broadcast — ＮｅｗＮｅｗｓ™ reporting!",
    "🔔 The signal's clear — ＮｅｗＮｅｗｓ™ alerts you!",
    "📢 Mark this: ＮｅｗＮｅｗｓ™ issues a strong alert!",
    "⚠️ Emergency tone — from ＮｅｗＮｅｗｓ™ itself!",
]
EMERGENCY_OPENINGS = [
    "🚨 EMERGENCY ALERT! ＮｅｗＮｅｗｓ™ demands your attention NOW!",
    "📢🚨 All eyes here: ＮｅｗＮｅｗｓ™ has URGENT news!",
    "⚠️🚨 This is an EMERGENCY from ＮｅｗＮｅｗｓ™ — act immediately!",
    "🛑🚨 EMERGENCY UPDATE: ＮｅｗＮｅｗｓ™ reports a critical situation!",
    "⚡🚨 URGENT NEWS: ＮｅｗＮｅｗｓ™ has vital info for everyone!",
    "📣🚨 EMERGENCY — ＮｅｗＮｅｗｓ™ calls all members to read now!",
    "⚠️🚨 Critical notice from ＮｅｗＮｅｗｓ™ — do not ignore!",
    "🆘🚨 Emergency broadcast by ＮｅｗＮｅｗｓ™!",
    "🔴🚨 ALERT! ＮｅｗＮｅｗｓ™ issues an emergency report!",
    "📡🚨 EMERGENCY SIGNAL: ＮｅｗＮｅｗｓ™ is on high alert!",
    "🚨🛑 Stop everything: ＮｅｗＮｅｗｓ™ has an emergency!",
    "⚡🚨 Urgent priority — ＮｅｗＮｅｗｓ™ speaks NOW!",
    "🔔🚨 Highest warning — from ＮｅｗＮｅｗｓ™!",
    "📢🚨 EMERGENCY: ＮｅｗＮｅｗｓ™ interrupts your feed!",
    "🆘🚨 All members alert — ＮｅｗＮｅｗｓ™ calls out!",
    "⚠️🚨 Major situation reported by ＮｅｗＮｅｗｓ™!",
    "🔴🚨 Maximum urgency triggered at ＮｅｗＮｅｗｓ™!",
    "📡🚨 EMERGENCY ALERT TRANSMISSION by ＮｅｗＮｅｗｓ™!",
    "🚨📢 Do not ignore — ＮｅｗＮｅｗｓ™ urgent message!",
    "⚠️🚨 High-level crisis covered by ＮｅｗＮｅｗｓ™!",
    "🔴🚨 Emergency detected — ＮｅｗＮｅｗｓ™ reports live!",
    "🆘🚨 Attention required — from ＮｅｗＮｅｗｓ™!",
    "⚡🚨 Breaking crisis update — ＮｅｗＮｅｗｓ™!",
    "🚨📡 Signal priority: ＮｅｗＮｅｗｓ™ announces EMERGENCY!",
    "🛑🚨 This is no drill — ＮｅｗＮｅｗｓ™ issues alarm!",
    "⚠️🚨 Critical story coming from ＮｅｗＮｅｗｓ™!",
    "📢🚨 URGENT: ＮｅｗＮｅｗｓ™ demands focus now!",
    "🔔🚨 Immediate eyes on — ＮｅｗＮｅｗｓ™ alert!",
    "🆘🚨 EMERGENCY push sent by ＮｅｗＮｅｗｓ™!",
    "⚡🚨 Breaking event of high urgency — ＮｅｗＮｅｗｓ™!",
    "🚨📡 Top emergency reported — ＮｅｗＮｅｗｓ™!",
    "🛑🚨 ALERT ALL: ＮｅｗＮｅｗｓ™ shares urgent warning!",
    "⚠️🚨 Sudden crisis revealed by ＮｅｗＮｅｗｓ™!",
    "📢🚨 Official EMERGENCY ALERT issued by ＮｅｗＮｅｗｓ™!",
    "🔴🚨 All systems alert — ＮｅｗＮｅｗｓ™ reporting live!",
]
SIREN_OPENINGS = [
    "🚨🚨🚨 SIREN EMERGENCY ALERT 🚨🚨🚨 — ＮｅｗＮｅｗｓ™ reports a crisis of the highest order! EVERYONE must read NOW!",
    "🔴⚠️🚨 GLOBAL SIREN ALERT — ＮｅｗＮｅｗｓ™ issues the most critical news yet. Immediate attention required!",
    "🛑🚨🛑 SIREN EMERGENCY — ＮｅｗＮｅｗｓ™ has detected a MAJOR event. This cannot be ignored!",
    "📢🚨🔔 ULTIMATE EMERGENCY ALERT — ＮｅｗＮｅｗｓ™ reports a situation of extreme importance!",
    "⚡🚨🌍 SIREN ALERT — ＮｅｗＮｅｗｓ™ calls ALL MEMBERS to pay attention IMMEDIATELY!",
]
ALL_OPENINGS = NORMAL_OPENINGS + MIDDLE_OPENINGS + EMERGENCY_OPENINGS + SIREN_OPENINGS

GAME_MAP = {
    "do": {"name":"Doors","openings":[
        "🎮 Doors 🚪👁️🔑🕯️👻⚡ 🐞🚪 Players stuck on spawn — ＮｅｗＮｅｗｓ™ reports.",
        "🎮 Doors 🚪👁️🔑🕯️👻⚡ 🐞👁️ Entity not spawning correctly — ＮｅｗＮｅｗｓ™ spotted.",
        "🎮 Doors 🚪👁️🔑🕯️👻⚡ 🆕🔑 New floor discovered — ＮｅｗＮｅｗｓ™ announces update.",
    ]},
    "dr": {"name":"Dead Rails","openings":[
        "🎮 Dead Rails 🚂🛤️💨💥🕰️🌑 🐞🚂 Train spawn bug detected — ＮｅｗＮｅｗｓ™ reports.",
        "🎮 Dead Rails 🚂🛤️💨💥🕰️🌑 🐞🛤️ Track collision issue found — ＮｅｗＮｅｗｓ™ noticed.",
        "🎮 Dead Rails 🚂🛤️💨💥🕰️🌑 🆕💥 New rail segment added — ＮｅｗＮｅｗｓ™ announces update.",
    ]},
    "re": {"name":"Repo","openings":[
        "🎮 Repo 📦🔓💾⚙️💻👀 🐞📦 Item duplication glitch — ＮｅｗＮｅｗｓ™ reports.",
        "🎮 Repo 📦🔓💾⚙️💻👀 🐞💾 Data not saving properly — ＮｅｗＮｅｗｓ™ spotted.",
        "🎮 Repo 📦🔓💾⚙️💻👀 🆕⚙️ New feature system added — ＮｅｗＮｅｗｓ™ announces update.",
    ]},
    "da": {"name":"Dandy's World","openings":[
        "🎮 Dandy's World 🎭🎪🎵🎨🤡🌀 🐞🎭 Character animation bug — ＮｅｗＮｅｗｓ™ reports.",
        "🎮 Dandy's World 🎭🎪🎵🎨🤡🌀 🐞🤡 Map interaction glitch — ＮｅｗＮｅｗｓ™ noticed.",
        "🎮 Dandy's World 🎭🎪🎵🎨🤡🌀 🆕🎪 New quest content released — ＮｅｗＮｅｗｓ™ announces update.",
    ]},
    "gr": {"name":"Grow a Garden","openings":[
        "🎮 Grow a Garden 🌱🌻🍎🍂🌧️🪴 🐞🌱 Plants not growing correctly — ＮｅｗＮｅｗｓ™ reports.",
        "🎮 Grow a Garden 🌱🌻🍎🍂🌧️🪴 🐞🍎 Harvest reset issue — ＮｅｗＮｅｗｓ™ spotted.",
        "🎮 Grow a Garden 🌱🌻🍎🍂🌧️🪴 🆕🌻 Seasonal garden update released — ＮｅｗＮｅｗｓ™ announces update.",
    ]},
    "fo": {"name":"Forsaken","openings":[
        "🎮 Forsaken 🕯️🕸️👁️⛓️🩸🕷️⚰️ 🐞🕸️ Player stuck in dark zones — ＮｅｗＮｅｗｓ™ reports.",
        "🎮 Forsaken 🕯️🕸️👁️⛓️🩸🕷️⚰️ 🐞⛓️ Interaction bug in ritual area — ＮｅｗＮｅｗｓ™ noticed.",
        "🎮 Forsaken 🕯️🕸️👁️⛓️🩸🕷️⚰️ 🆕⚰️ New chapter unlocked — ＮｅｗＮｅｗｓ™ announces update.",
    ]},
    "pi": {"name":"Piggy","openings":[
        "🎮 Piggy 🐷🔑🚪🪓🏚️🚨🔦 🐞🐷 NPC pathfinding bug — ＮｅｗＮｅｗｓ™ reports.",
        "🎮 Piggy 🐷🔑🚪🪓🏚️🚨🔦 🐞🔑 Key not registering — ＮｅｗＮｅｗｓ™ spotted.",
        "🎮 Piggy 🐷🔑🚪🪓🏚️🚨🔦 🆕🚪 New escape map released — ＮｅｗＮｅｗｓ™ announces update.",
    ]},
    "ma": {"name":"Minecraft","openings":[
        "🎮 Minecraft ⛏️🟩🧱🐑⚒️🔥 🐞🧱 Block placement glitch — ＮｅｗＮｅｗｓ™ reports.",
        "🎮 Minecraft ⛏️🟩🧱🐑⚒️🔥 🐞⛏️ Mob spawn error — ＮｅｗＮｅｗｓ™ noticed.",
        "🎮 Minecraft ⛏️🟩🧱🐑⚒️🔥 🆕🔥 New feature added — ＮｅｗＮｅｗｓ™ announces update.",
    ]},
    "rb": {"name":"Roblox","openings":[
        "🎮 Roblox 🟦🎮🌍👥⚙️🧱💻 🐞🟦 Game not loading properly — ＮｅｗＮｅｗｓ™ reports.",
        "🎮 Roblox 🟦🎮🌍👥⚙️🧱💻 🐞⚙️ Server connection issues detected — ＮｅｗＮｅｗｓ™ spotted.",
        "🎮 Roblox 🟦🎮🌍👥⚙️🧱💻 🆕🌍 Roblox update brings platform improvements — ＮｅｗＮｅｗｓ™ announces.",
    ]},
    "bs": {"name":"Bee Swarm","openings":[
        "🐝🏠🍯 Bee Swarm 🐞🐝 Honey collection not updating correctly — ＮｅｗＮｅｗｓ™ reports.",
        "🐝🏠🍯 Bee Swarm 🐞🍯 Bee abilities failing to activate — ＮｅｗＮｅｗｓ™ spotted.",
        "🐝🏠🍯 Bee Swarm 🆕🏠 Bee Swarm gains popularity again — ＮｅｗＮｅｗｓ™ announces update.",
    ]},
    "fn": {"name":"Fortnite","openings":[
        "🔫🌠🟦 Fortnite 🐞🔫 Weapon damage inconsistency reported — ＮｅｗＮｅｗｓ™ noticed.",
        "🔫🌠🟦 Fortnite 🐞🟦 Visual effects glitch during matches — ＮｅｗＮｅｗｓ™ reports.",
        "🔫🌠🟦 Fortnite 🆕🌠 New Fortnite update introduces balance changes — ＮｅｗＮｅｗｓ™ announces.",
    ]},
}
GAME_ALL = [o for g in GAME_MAP.values() for o in g["openings"]]

# Full-name → short-code lookup so "doors", "minecraft", "dandy's world" etc all work
GAME_NAME_ALIASES: dict = {}
for _gc, _gi in GAME_MAP.items():
    _clean = re.sub(r"[^a-z0-9 ]", "", _gi["name"].lower()).strip()
    GAME_NAME_ALIASES[_clean] = _gc
    for _w in _clean.split():
        if len(_w) > 3 and _w not in GAME_NAME_ALIASES:
            GAME_NAME_ALIASES[_w] = _gc

def _resolve_game_code(raw: str) -> Optional[str]:
    """Return GAME_MAP key if raw matches a short-code or full/partial game name."""
    r = raw.strip().lower()
    if r in GAME_MAP: return r
    clean = re.sub(r"[^a-z0-9 ]", "", r).strip()
    if clean in GAME_NAME_ALIASES: return GAME_NAME_ALIASES[clean]
    for alias, code in GAME_NAME_ALIASES.items():
        if alias in clean and len(alias) > 3: return code
    return None

def pick_opening(code: str) -> tuple:
    """Returns (opening_text, mention_string). mention = '' / '@here' / '@everyone'."""
    raw = code.strip()
    lower = raw.lower()
    m = re.match(r'^(\d+)?([a-z].*)$', lower)
    if not m: return random.choice(NORMAL_OPENINGS), ""
    num_str, suffix = m.group(1), m.group(2).strip()
    idx = int(num_str)-1 if num_str else None
    def _p(pool): return pool[idx] if idx is not None and 0 <= idx < len(pool) else random.choice(pool)
    if suffix in ("nor","normal"):    return _p(NORMAL_OPENINGS), ""
    if suffix in ("mid","middle"):    return _p(MIDDLE_OPENINGS), "@here"
    if suffix in ("eme","emergency"): return _p(EMERGENCY_OPENINGS), "@everyone"
    if suffix in ("sir","siren"):     return _p(SIREN_OPENINGS), "@everyone"
    # rand = ALL_OPENINGS only, no game openings (game openings are game-specific)
    if suffix == "rand":              return random.choice(ALL_OPENINGS), ""
    # game codes and full/partial names
    game_code = _resolve_game_code(suffix)
    if game_code:                     return _p(GAME_MAP[game_code]["openings"]), ""
    return "", suffix  # passed to airan handler

LANG_NAMES = {"eng":"English 🇬🇧","ukr":"Ukrainian 🇺🇦","spa":"Spanish 🇪🇸",
              "ger":"German 🇩🇪","arb":"Arabic 🇸🇦","pak":"Urdu 🇵🇰"}
ALL_LANGS  = list(LANG_NAMES.keys())

async def translate_text(text: str, target: str) -> str:
    return await ai(
        f"Translate to {LANG_NAMES.get(target,target)}. Keep emojis. Return only the translation:\n\n{text}",
        max_tokens=500)

LENGTH_TOKENS  = {"tiny":80,"small":150,"small-middle":250,"middle":400,"middle-big":600,"big":900,"huge":1400}
LENGTH_ALIASES = {"t":"tiny","s":"small","sm":"small-middle","m":"middle","mb":"middle-big","b":"big","h":"huge"}

def parse_news_args(raw: str) -> dict:
    args_part, text_part = (raw.split(":",1) if ":" in raw else (raw,""))
    text_part = text_part.strip()
    tokens = args_part.split()
    opening_code, length, langs, leftover = None, "small-middle", [], []
    _KNOWN_CODES = {"nor","normal","mid","middle","eme","emergency","sir","siren","rand","airan"} | set(GAME_MAP)
    for tok in tokens:
        tl = tok.lower().strip(":")
        if not tl: continue
        if tl in LENGTH_TOKENS:  length = tl; continue
        if tl in LENGTH_ALIASES: length = LENGTH_ALIASES[tl]; continue
        mo = re.match(r'^(\d+)?([a-z]+)$', tl)
        if mo and mo.group(2) in _KNOWN_CODES:
            if opening_code is None: opening_code = tl
            continue
        if opening_code is None and _resolve_game_code(tl):
            opening_code = tl; continue
        if "/" in tl:
            parts = [p for p in tl.split("/") if p in LANG_NAMES]
            if parts: langs.extend(parts); continue
        if tl == "all": langs = ALL_LANGS[:]; continue
        if tl in LANG_NAMES: langs.append(tl); continue
        leftover.append(tok)
    if not text_part: text_part = " ".join(leftover)
    if not langs: langs = ["eng"]
    return {"opening_code": opening_code or "nor", "length": length,
            "langs": langs, "text": text_part.strip()}

# ── Content filter ─────────────────────────────────────────────────────────────
SEXUAL_WORDS = {"porn","nude","naked","nsfw","hentai","fetish","xxx","erotic",
                "blowjob","dildo","orgasm","tits","slut","cock","pussy","anal",
                "cum","bdsm","onlyfans","explicit"}
# Only words that are ALWAYS rude, never used normally
RUDE_WORDS   = {"idiot","stupid","moron","retard","imbecile","dumbass","dimwit"}
# Very small mild list — only flag if clearly inappropriate in ALL contexts
MILD_WORDS   = {"sexy","horny"}

def check_content(text: str) -> str:
    tl = text.lower()
    for w in SEXUAL_WORDS:
        if re.search(rf'\b{re.escape(w)}\b', tl): return "sexual"
    for w in RUDE_WORDS:
        if re.search(rf'\b{re.escape(w)}\b', tl): return "rude"
    for w in MILD_WORDS:
        if re.search(rf'\b{re.escape(w)}\b', tl): return "mild"
    return "ok"

def severity_label(r: str) -> str:
    return {"sexual":"🔴 Extreme (18+)","rude":"🟠 Moderate (rude)","mild":"🟡 Minimal (mild)"}.get(r,"⚪ Unknown")

# ── Per-server Economy ─────────────────────────────────────────────────────────
def _tpath(gid): return _sf("tokens", gid)

def get_user_data(uid: int, gid: int) -> dict:
    data  = _read(_tpath(gid))
    users = data.setdefault("users", {})
    sid   = str(uid)
    if sid not in users:
        users[sid] = {"tokens":0,"mega_tokens":0,"neg_tokens":0,"neg_mega":0,"credit":0,"bans":0,"items":[]}
        _write(_tpath(gid), data)
    return users[sid]

def save_user_data(uid: int, gid: int, udata: dict):
    p    = _tpath(gid)
    data = _read(p)
    data.setdefault("users",{})[str(uid)] = udata
    _write(p, data)

def add_tokens(uid: int, gid: int, amount: int):
    u = get_user_data(uid, gid)
    u["tokens"] = max(0, u["tokens"] + amount)
    save_user_data(uid, gid, u)

SHOP_ITEMS = {
    1: {"name":"Freedom for a Day",        "price":30, "currency":"tokens",      "desc":"Ignore small rules 24h"},
    2: {"name":"Freedom for Two Weeks",    "price":1,  "currency":"mega_tokens", "desc":"Chill mode 14 days"},
    3: {"name":"Game Picker x2",           "price":30, "currency":"tokens",      "desc":"Pick 2 games for Play Saturday"},
    4: {"name":"Full Game Control",        "price":1,  "currency":"mega_tokens", "desc":"Choose all games for Play Sunday"},
    5: {"name":"King of the Day",          "price":1,  "currency":"mega_tokens", "desc":"Royalty treatment 1 day"},
    6: {"name":"Owner of the Day",         "price":1,  "currency":"mega_tokens", "desc":"Mini-Owner powers 1 day"},
    7: {"name":"Token Converter",          "price":0,  "currency":"tokens",      "desc":"Use !convert 50 → 1 Mega"},
    8: {"name":"Gift Pass",                "price":0,  "currency":"tokens",      "desc":"Gift tokens, 15% tax, max 2/day"},
    9: {"name":"Birthday Bundle",          "price":0,  "currency":"tokens",      "desc":"FREE on birthday week"},
    10:{"name":"Role Test Pass",           "price":10, "currency":"tokens",      "desc":"Test any job role 24h"},
    11:{"name":"Create Your Own Section",  "price":4,  "currency":"mega_tokens", "desc":"Custom role + private section"},
    12:{"name":"Guess Master Pass",        "price":2,  "currency":"mega_tokens", "desc":"Host mini-quiz"},
    13:{"name":"DJ of the Day",            "price":45, "currency":"tokens",      "desc":"Control bot music 1 day"},
    14:{"name":"Event Access Pass",        "price":20, "currency":"tokens",      "desc":"Join any event"},
    15:{"name":"Private VIP Room",         "price":40, "currency":"tokens",      "desc":"VIP access 1 week"},
    16:{"name":"REAL Event Creator Pass",  "price":7,  "currency":"mega_tokens", "desc":"Create own big event"},
    17:{"name":"Double Reward Week",       "price":40, "currency":"tokens",      "desc":"x2 tokens server-wide 7 days"},
    18:{"name":"Bot Command Access",       "price":1,  "currency":"mega_tokens", "desc":"BC access 14 days"},
    19:{"name":"Event Creator Pass",       "price":3,  "currency":"mega_tokens", "desc":"Host small event"},
    20:{"name":"Partner Badge",            "price":3,  "currency":"mega_tokens", "desc":"Server Partner role"},
    21:{"name":"Community Star",           "price":0,  "currency":"tokens",      "desc":"FREE — Guest → Friends"},
    22:{"name":"Gamble Pass",              "price":10, "currency":"tokens",      "desc":"40% win 20t, 60% win 0"},
    23:{"name":"Premium Gamble Pass",      "price":30, "currency":"tokens",      "desc":"40%→30t, 10%→3Mega, 50%→0"},
    24:{"name":"Spin the Wheel",           "price":35, "currency":"tokens",      "desc":"Random reward or loss"},
}

# ── Per-server Memory/Learning ─────────────────────────────────────────────────
def _mpath(gid): return _sf("memory", gid)

def learn_add(text: str, author_id: int, gid: int, scope: str = "all") -> str:
    p = _mpath(gid); data = _read(p); facts = data.setdefault("facts",[])
    fid = make_id()
    facts.append({"id":fid,"text":text,"by":author_id,"time":uk_now().isoformat(),"scope":scope})
    _write(p, data); return fid

def learn_list(gid: int) -> list:
    return _read(_mpath(gid)).get("facts",[])

def learn_remove(fact_id: str, gid: int) -> bool:
    p = _mpath(gid); data = _read(p); facts = data.get("facts",[])
    new = [f for f in facts if f.get("id") != fact_id]
    if len(new) == len(facts): return False
    data["facts"] = new; _write(p, data); return True

def get_memory_context(gid: int, scope: str = "all") -> str:
    """Return memory facts filtered by scope. scope='all' returns everything."""
    facts = learn_list(gid)
    if scope == "all":
        filtered = facts
    else:
        filtered = [f for f in facts if f.get("scope","all") in (scope,"all")]
    return ("Known facts: " + "; ".join(f["text"] for f in filtered[-15:])) if filtered else ""

# ── Pending system ─────────────────────────────────────────────────────────────
def pending_add(item: dict) -> str:
    data = _read(PENDING_FILE); pend = data.setdefault("pending",[])
    pid  = make_id()
    item["pending_id"]  = pid
    item["created_at"]  = uk_now().isoformat()
    pend.append(item); _write(PENDING_FILE, data); return pid

def pending_get_all() -> list:
    return _read(PENDING_FILE).get("pending",[])

def pending_find(pid: str) -> Optional[dict]:
    return next((i for i in pending_get_all() if i.get("pending_id") == pid), None)

def pending_remove(pid: str):
    data = _read(PENDING_FILE)
    data["pending"] = [p for p in data.get("pending",[]) if p.get("pending_id") != pid]
    _write(PENDING_FILE, data)

# ── Moderation log ─────────────────────────────────────────────────────────────
def mod_log(uid: int, uname: str, channel: str, message: str, reason: str) -> str:
    data = _read(MOD_FILE); off = data.setdefault("offenders",{})
    sid  = str(uid)
    if sid not in off: off[sid] = {"name":uname,"events":[]}
    eid  = make_id()
    off[sid]["events"].append({"event_id":eid,"channel":channel,
                                "message":message[:200],"reason":reason,
                                "time":uk_now().isoformat()})
    _write(MOD_FILE, data); return eid

def mod_is_on() -> bool:
    return _read(MOD_FILE).get("mod_on", True)

def severity_label_full(reason: str) -> str:
    return {"sexual":"🔴 18+ (Extreme)","rude":"🟠 Rude (Moderate)","mild":"🟡 Mild"}.get(reason,"⚪ Unknown")

# ── Poll view ──────────────────────────────────────────────────────────────────
class PollView(discord.ui.View):
    def __init__(self, question: str, options: list):
        super().__init__(timeout=None)
        self.question = question; self.options = options; self.votes: dict[int,int] = {}
        for i, opt in enumerate(options[:10]):
            btn = discord.ui.Button(label=f"{opt} (0)", custom_id=f"poll_{i}",
                                    style=discord.ButtonStyle.primary)
            btn.callback = self._make_cb(i); self.add_item(btn)
    def _make_cb(self, idx):
        async def cb(interaction: discord.Interaction):
            self.votes[interaction.user.id] = idx
            counts = [0]*len(self.options)
            for v in self.votes.values(): counts[v] += 1
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    oi = int(item.custom_id.split("_")[1])
                    item.label = f"{self.options[oi]} ({counts[oi]})"
            await interaction.response.edit_message(view=self)
        return cb

# ── AIRAN ──────────────────────────────────────────────────────────────────────
AIRAN_STYLES = {0:("any",""), 1:("calm friendly",""), 2:("middle urgency","@here"),
                3:("emotional dramatic","@everyone"), 4:("intense siren","@everyone")}

async def generate_airan(code: str, context: str = "") -> tuple:
    m = re.match(r'^(\d+)?airan$', code.lower())
    num = int(m.group(1)) if m and m.group(1) else 0
    style, mention = AIRAN_STYLES.get(num, ("friendly",""))
    ctx_hint = f" Context: {context}" if context else ""
    result = await ai(
        f"Write ONE short punchy Discord news opening in {style} style for ＮｅｗＮｅｗｓ™. "
        f"One sentence, relevant emojis at start.{ctx_hint}", max_tokens=60)
    return result, mention

# ── Post news ──────────────────────────────────────────────────────────────────
async def post_news(opening_text: str, body: str, mention: str, langs: list, gid: int):
    nc = bot.get_channel(get_news_ch(gid))
    if not nc: return
    en = f"{opening_text}\n\n{body}"
    parts = [f"**{LANG_NAMES['eng']}:**\n{en}"]
    for lang in langs:
        if lang == "eng": continue
        parts.append(f"**{LANG_NAMES[lang]}:**\n{await translate_text(opening_text,lang)}\n\n{await translate_text(body,lang)}")
    full   = "\n\n---\n\n".join(parts)
    prefix = "@here\n" if mention=="@here" else "@everyone\n" if mention=="@everyone" else ""
    am     = discord.AllowedMentions(everyone=(mention in ("@here","@everyone")))
    send   = prefix + full
    for chunk in [send[i:i+1990] for i in range(0, len(send), 1990)]:
        await nc.send(chunk, allowed_mentions=am)

# ══════════════════════════════════════════════════════════════════════════════
# SPAM FIX — single global set, message.id is unique across guilds
# ══════════════════════════════════════════════════════════════════════════════
_seen_msgs: set = set()

# ══════════════════════════════════════════════════════════════════════════════
# COMMANDS
# ══════════════════════════════════════════════════════════════════════════════

# ── Control ────────────────────────────────────────────────────────────────────
@bot.command(name="stop")
async def cmd_stop(ctx):
    if not valid_guild(ctx.guild) or not is_owner(ctx.author.id): return
    global BOT_PAUSED; BOT_PAUSED = True
    await ctx.send("⏸️ Paused.")
    await send_mcc(ctx.guild.id, f"⏸️ Bot paused by {ctx.author}")

@bot.command(name="goagain")
async def cmd_goagain(ctx):
    if not valid_guild(ctx.guild) or not is_owner(ctx.author.id): return
    global BOT_PAUSED, AUTONEWS_PAUSED
    BOT_PAUSED = False; AUTONEWS_PAUSED = False
    await ctx.send("▶️ Resumed!")

@bot.command(name="stopautonews")
async def cmd_stopautonews(ctx):
    if not valid_guild(ctx.guild) or not is_owner(ctx.author.id): return
    global AUTONEWS_PAUSED; AUTONEWS_PAUSED = True
    await ctx.send("⏸️ Auto-news paused.")

@bot.command(name="stopmoderation")
async def cmd_stopmod(ctx):
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    global MOD_PAUSED; MOD_PAUSED = True
    d = _read(MOD_FILE); d["mod_on"] = False; _write(MOD_FILE, d)
    await ctx.send("🛑 Moderation paused.")

@bot.command(name="gomoderation")
async def cmd_gomod(ctx):
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    global MOD_PAUSED; MOD_PAUSED = False
    d = _read(MOD_FILE); d["mod_on"] = True; _write(MOD_FILE, d)
    await ctx.send("✅ Moderation resumed.")

@bot.command(name="restartalldata")
async def cmd_restart(ctx):
    if not valid_guild(ctx.guild) or not is_owner(ctx.author.id): return
    for gid in (SERVER_ID, SERVER2_ID):
        _write(_sf("tokens",gid), {"users":{}})
    _write(MOD_FILE, {"offenders":{},"mod_on":True,"overnight":[]})
    _write(LAST_NEWS_FILE, {"last_run":None})
    for gid in (SERVER_ID, SERVER2_ID):
        _write(_sf("games",gid), {})
    await ctx.send("♻️ Data reset. Memory kept.")
    await send_mcc(ctx.guild.id, f"♻️ Reset by {ctx.author}")

# ── Learning ───────────────────────────────────────────────────────────────────
@bot.command(name="learn")
async def cmd_learn(ctx, *, text: str = ""):
    """!learn [scope:] <fact>
    Scope controls where the memory gets used:
      !learn qa: I love Roblox        — used in QA/ask answers
      !learn news: Server updates      — used in news posts
      !learn all: Den is the owner     — used everywhere (default)
    Separate scope with colon (:)"""
    if not valid_guild(ctx.guild): return
    if ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner(ctx.author.id): await ctx.send("❌ Owner only."); return
    if not text: await ctx.send(
        "Usage: `!learn <fact>` or with scope:\n"
        "`!learn qa: fact` — used in QA\n"
        "`!learn news: fact` — used in news\n"
        "`!learn all: fact` — used everywhere (default)"); return
    # Parse scope
    SCOPES = {"qa", "news", "all", "vc", "events"}
    scope = "all"; clean_text = text
    if ":" in text:
        possible_scope, rest = text.split(":", 1)
        if possible_scope.strip().lower() in SCOPES:
            scope = possible_scope.strip().lower()
            clean_text = rest.strip()
    if not clean_text: await ctx.send("❌ No fact text provided after scope."); return
    if check_content(clean_text) == "sexual": await ctx.send("🚫 18+ not allowed."); return
    pid = pending_add({"type":"learn","text":clean_text,"scope":scope,
                        "guild_id":ctx.guild.id,"user_id":ctx.author.id,"user_name":str(ctx.author)})
    scope_label = {"qa":"📋 QA/Ask","news":"📰 News","all":"🌐 Everywhere",
                   "vc":"🎙️ VC","events":"🎮 Events"}.get(scope,"🌐 Everywhere")
    await send_mcc(ctx.guild.id, embed=discord.Embed(title="📚 !learn Pending",
        description=(f"**From:** {ctx.author}\n**Scope:** {scope_label}\n**Text:** {clean_text}\n\n"
                     f"📋 ID `{pid}` — `!accept {pid}` / `!reject {pid}` / `!edit {pid} <text>`"),
        color=0x3498db, timestamp=uk_now()))
    await ctx.send(f"📋 Sent to MCC. ID: `{pid}` | Scope: {scope_label}")

@bot.command(name="learntalk")
async def cmd_learntalk(ctx, *, text: str = ""):
    if not valid_guild(ctx.guild): return
    if ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner(ctx.author.id): await ctx.send("❌ Owner only."); return
    mem   = get_memory_context(ctx.guild.id)
    reply = await ai(text, system=f"You are ＮｅｗＮｅｗｓ™ learning from owner Den. {mem}", max_tokens=120)
    pid   = pending_add({"type":"learn","text":text,"guild_id":ctx.guild.id,
                          "user_id":ctx.author.id,"user_name":str(ctx.author)})
    await ctx.send(f"🤖 {reply}\n\n📋 Sent to MCC. ID: `{pid}`")
    await send_mcc(ctx.guild.id, embed=discord.Embed(title="💬 !learntalk Pending",
        description=f"**From:** {ctx.author}\n**Text:** {text}\n\n"
                    f"📋 ID `{pid}` — `!accept {pid}` / `!reject {pid}` / `!edit {pid} <text>`",
        color=0x3498db, timestamp=uk_now()))

@bot.command(name="learnaboutus")
async def cmd_learnaboutus(ctx, *, text: str = ""):
    if not valid_guild(ctx.guild): return
    if ctx.channel.id not in ALL_QA | ALL_BC | ALL_MCC: return
    if not text: await ctx.send("Example: `!learnaboutus I love Roblox`"); return
    status = check_content(text)
    if status == "sexual":
        try: await ctx.message.delete()
        except: pass
        await ctx.send("🚫 Blocked."); return
    if status == "rude": await ctx.send("⚠️ Keep it friendly!"); return
    pid = pending_add({"type":"learn","text":text,"guild_id":ctx.guild.id,
                        "user_id":ctx.author.id,"user_name":str(ctx.author)})
    await send_mcc(ctx.guild.id, embed=discord.Embed(title="📥 learnaboutus Submission",
        description=f"**User:** {ctx.author} (`{ctx.author.id}`)\n**Text:** {text}\n\n"
                    f"📋 ID `{pid}` — `!accept {pid}` / `!reject {pid}` / `!edit {pid} <text>`",
        color=0x3498db, timestamp=uk_now()))
    await ctx.send(f"✅ Submitted! Waiting for review. ID: `{pid}`")

@bot.command(name="whatuknow")
async def cmd_whatuknow(ctx, *, action: str = "list"):
    if not valid_guild(ctx.guild): return
    if ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner(ctx.author.id): await ctx.send("❌ Owner only."); return
    parts = action.strip().split(None, 1)
    cmd   = parts[0].lower(); arg = parts[1].strip() if len(parts) > 1 else ""
    if cmd in ("list","show"):
        wait  = await ctx.send("⏳ Loading…")
        facts = learn_list(ctx.guild.id)
        # Auto-assign IDs to any facts missing one (legacy data fix)
        fixed = False
        p = _mpath(ctx.guild.id); raw = _read(p)
        for f in raw.get("facts",[]):
            if not f.get("id"):
                f["id"] = make_id(); fixed = True
        if fixed: _write(p, raw); facts = raw.get("facts",[])
        if not facts: await wait.edit(content="No facts stored yet."); return
        lines = [f"**ID `{f.get('id','?')}`** — {f['text'][:90]}" for f in facts]
        out   = f"🧠 **Stored ({len(facts)}):**\n" + "\n".join(lines)
        await wait.edit(content=out[:1900])
        for chunk in [out[1900:][i:i+1900] for i in range(0,len(out[1900:]),1900)]: await ctx.send(chunk)
    elif cmd == "remove":
        if not arg: await ctx.send("Usage: `!whatuknow remove <ID>`"); return
        await ctx.send("✅ Removed." if learn_remove(arg, ctx.guild.id) else "❌ Not found.")
    elif cmd == "pending":
        items = pending_get_all()
        if not items: await ctx.send("No pending."); return
        lines = [f"**`{it.get('pending_id','?')}`** — {it.get('user_name','?')}: "
                 f"{str(it.get('text',it.get('question','')))[:60]}" for it in items]
        await ctx.send("📋 **Pending:**\n" + "\n".join(lines))
    else:
        await ctx.send("`!whatuknow` / `remove <ID>` / `pending`")

# ── Accept / Reject / Edit ─────────────────────────────────────────────────────
@bot.command(name="accept")
async def cmd_accept(ctx, pid: str = ""):
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not pid:
        items = pending_get_all()
        if not items: await ctx.send("No pending."); return
        lines = [f"`{it.get('pending_id','?')}` — {it.get('type','?')}: "
                 f"{str(it.get('text',it.get('question',it.get('item_name',''))))[:50]}"
                 for it in items]
        await ctx.send("📋 **Pending:**\n" + "\n".join(lines)); return
    item = pending_find(pid)
    if not item: await ctx.send(f"❌ No pending `{pid}`."); return
    ptype = item.get("type","")
    gid   = item.get("guild_id", ctx.guild.id)
    if ptype == "learn":
        fid = learn_add(item["text"], item.get("user_id",0), gid, item.get("scope","all"))
        pending_remove(pid)
        await ctx.send(f"✅ Saved. Fact ID: `{fid}`")
        await send_mcc(ctx.guild.id, f"✅ Learn `{pid}` accepted. Fact ID: `{fid}`")
    elif ptype == "news":
        await post_news(item["opening_text"], item["body"], item["mention"], item["langs"], gid)
        pending_remove(pid)
        await ctx.send(f"✅ News `{pid}` posted.")
        await send_mcc(ctx.guild.id, f"✅ News `{pid}` approved by {ctx.author}")
    elif ptype == "poll":
        view = PollView(item.get("question","?"), item.get("options",[]))
        pc   = bot.get_channel(get_polls_ch(gid))
        if pc:
            e = discord.Embed(title=f"🗳️ {item.get('question','?')}",
                description="\n".join(f"• {o}" for o in item.get("options",[])),
                color=0x9b59b6, timestamp=uk_now())
            await pc.send(embed=e, view=view)
        pending_remove(pid)
        await ctx.send(f"✅ Poll `{pid}` posted.")
    elif ptype == "purchase":
        pending_remove(pid)
        await ctx.send(f"✅ Purchase `{pid}` confirmed — item delivered.")
        # DM the buyer
        buyer_id   = item.get("user_id")
        item_name  = item.get("item_name", "your item")
        if buyer_id:
            buyer = bot.get_guild(gid)
            buyer_member = buyer.get_member(buyer_id) if buyer else None
            if buyer_member:
                try:
                    dm_embed = discord.Embed(
                        title="✅ Purchase Confirmed!",
                        description=(f"🎉 Your purchase of **{item_name}** has been confirmed and delivered!\n\n"
                                     f"Thank you for using the shop! 🛍️\n\n"
                                     f"— **ＮｅｗＮｅｗｓ™**"),
                        color=0x2ecc71, timestamp=uk_now())
                    dm_embed.set_footer(text="ＮｅｗＮｅｗｓ™ Shop | Thank you!")
                    await buyer_member.send(embed=dm_embed)
                except Exception:
                    await ctx.send(f"⚠️ Couldn't DM <@{buyer_id}> (DMs may be closed).")
    elif ptype == "ask_reply":
        # !accept ask_reply_id = post the prepared AI answer in the QA channel
        pending_remove(pid)
        channel_id = item.get("channel_id")
        answer     = item.get("answer", "(no answer prepared)")
        qa_ch      = bot.get_channel(channel_id) if channel_id else None
        user_id    = item.get("user_id")
        if qa_ch:
            try:
                await qa_ch.send(f"💬 <@{user_id}> {answer}" if user_id else f"💬 {answer}")
            except Exception as e:
                await ctx.send(f"⚠️ Could not post answer: {e}")
        await ctx.send(f"✅ Reply `{pid}` posted to QA.")
        await send_mcc(ctx.guild.id, f"✅ Reply `{pid}` accepted and posted by {ctx.author}.")
    elif ptype == "moderation":
        # !accept mod-id = penalty ACCEPTED → warn user in QA + send DM
        pending_remove(pid)
        submitter_id = item.get("user_id")
        gid_item     = item.get("guild_id", ctx.guild.id)
        qa_ch        = bot.get_channel(QA2_CH if gid_item == SERVER2_ID else QA_CH)
        reason_text  = item.get("reason", "inappropriate content")
        reason_label = {"sexual":"18+ content","rude":"rude/disrespectful content",
                        "mild":"inappropriate content"}.get(reason_text, reason_text)
        await ctx.send(f"✅ Mod penalty `{pid}` accepted — user will be warned in QA and by DM.")
        await send_mcc(ctx.guild.id, f"✅ Mod `{pid}` penalty **accepted** by {ctx.author} — warning issued to user.")
        warn_msg = (f"⚠️ Your message was reviewed and a **warning has been issued**.\n"
                    f"Reason: **{reason_label}**.\n"
                    f"Please follow the server rules. Use `!myrules` to review them.")
        # Post in QA channel
        if qa_ch and submitter_id:
            try: await qa_ch.send(f"⚠️ <@{submitter_id}> — {warn_msg}")
            except Exception: pass
        # Also DM the user
        if submitter_id:
            guild_obj = bot.get_guild(gid_item)
            member    = guild_obj.get_member(submitter_id) if guild_obj else None
            if member:
                try:
                    await member.send(f"⚠️ **ＮｅｗＮｅｗｓ™ Warning** from {ctx.guild.name}:\n{warn_msg}")
                except Exception:
                    pass  # DMs closed — QA warning already sent
    else:
        pending_remove(pid); await ctx.send(f"✅ `{pid}` accepted.")

@bot.command(name="reject")
async def cmd_reject(ctx, pid: str = "", *, reason: str = ""):
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not pid: await ctx.send("Usage: `!reject <ID> [reason]`"); return
    item = pending_find(pid)
    if not item: await ctx.send(f"❌ No pending `{pid}`."); return
    ptype = item.get("type","")
    gid_item = item.get("guild_id", ctx.guild.id)
    pending_remove(pid)
    await ctx.send(f"❌ Rejected `{pid}`. Reason: {reason or 'none'}")
    await send_mcc(ctx.guild.id, f"❌ `{pid}` rejected by {ctx.author}. Reason: {reason or 'none'}")
    submitter_id = item.get("user_id")
    if ptype == "ask_reply":
        # !reject ask_reply_id = stay silent, don't post the answer
        await ctx.send(f"✅ Reply `{pid}` rejected — bot will stay silent.")
        await send_mcc(ctx.guild.id, f"✅ Reply `{pid}` **rejected** by {ctx.author} — no answer posted.")
        return
    if ptype == "moderation":
        # !reject mod-id = flag DISMISSED → no penalty, user told they're all good
        gid_item = item.get("guild_id", ctx.guild.id)
        qa_ch    = bot.get_channel(QA2_CH if gid_item == SERVER2_ID else QA_CH)
        submitter_id = item.get("user_id")
        await ctx.send(f"✅ Mod flag `{pid}` **dismissed** — no action taken.")
        await send_mcc(ctx.guild.id, f"✅ Mod flag `{pid}` **dismissed** by {ctx.author}. No penalty applied.")
        good_msg = "✅ Your message was reviewed and you're **all good**! 👍 No action was taken."
        if qa_ch and submitter_id:
            try: await qa_ch.send(f"✅ <@{submitter_id}> — {good_msg}")
            except Exception: pass
        # Also DM the user
        if submitter_id:
            guild_obj = bot.get_guild(gid_item)
            member    = guild_obj.get_member(submitter_id) if guild_obj else None
            if member:
                try: await member.send(f"✅ **ＮｅｗＮｅｗｓ™** from {ctx.guild.name}: {good_msg}")
                except Exception: pass
    elif ptype in ("news","poll","learn"):
        # Notify in BC
        bc = bot.get_channel(BC_CH if ctx.guild.id == SERVER_ID else BC2_CH)
        if bc and submitter_id:
            preview = str(item.get("text",item.get("question",item.get("body",""))))[:80]
            await bc.send(
                f"❌ **Submission rejected** by {ctx.author.mention}\n"
                f"**Type:** {ptype} | **ID:** `{pid}`\n"
                f"**Preview:** `{preview}`\n"
                f"**Reason:** {reason or 'No reason given'}\n"
                f"<@{submitter_id}> your submission was not approved.")

@bot.command(name="edit")
async def cmd_edit(ctx, tid: str = "", *, new_text: str = ""):
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not tid or not new_text: await ctx.send("Usage: `!edit <ID> <new text>`"); return
    gid = ctx.guild.id
    # Try facts first
    p = _mpath(gid); d = _read(p)
    for f in d.get("facts",[]):
        if f.get("id") == tid:
            f["text"] = new_text; f["edited"] = uk_now().isoformat()
            _write(p, d); await ctx.send(f"✅ Fact `{tid}` updated."); return
    # Try pending
    pd = _read(PENDING_FILE)
    for item in pd.get("pending",[]):
        if item.get("pending_id") == tid:
            old_text = str(item.get("text",item.get("body",item.get("question",""))))[:80]
            for key in ("text","body","question"):
                if key in item: item[key] = new_text; break
            _write(PENDING_FILE, pd)
            await ctx.send(f"✅ Pending `{tid}` updated.")
            # Notify BC if user submission
            ptype = item.get("type","")
            if ptype in ("news","poll","learn"):
                bc = bot.get_channel(BC_CH if gid == SERVER_ID else BC2_CH)
                submitter_id = item.get("user_id")
                if bc and submitter_id:
                    await bc.send(f"✏️ **Submission edited** by {ctx.author.mention}\n"
                                  f"**Type:** {ptype} | **ID:** `{tid}`\n"
                                  f"**Original:** `{old_text}`\n"
                                  f"**New text:** `{new_text[:100]}`\n"
                                  f"<@{submitter_id}> your submission was edited before posting.")
            return
    await ctx.send("❌ ID not found.")

# ── News ───────────────────────────────────────────────────────────────────────
@bot.command(name="news")
async def cmd_news(ctx, *, raw: str = ""):
    """!news [NoAI] [length] [opening] [lang] : text
    Add NoAI anywhere to skip AI body generation — uses your text directly.
    e.g. !news rand ukr/eng NoAI small : Hello everyone, new update!"""
    if not valid_guild(ctx.guild) or BOT_PAUSED: return
    if ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    # Extract NoAI flag
    noai = "noai" in raw.lower()
    raw_clean = re.sub(r'(?i)\bnoai\b', '', raw).strip()
    args = parse_news_args(raw_clean)
    opening_text, mention = pick_opening(args["opening_code"])
    if not opening_text: opening_text, mention = await generate_airan(args["opening_code"], args["text"])
    if noai:
        # NoAI: use text directly, no AI body generation, no mass mentions
        body    = args["text"] or "No text provided."
        mention = ""
    else:
        mem  = get_memory_context(ctx.guild.id, scope="news")
        # Style hint: if user's text has no emoji, AI should not force emojis in
        user_text = args["text"] or ""
        has_emoji = any(ord(c) > 127 for c in user_text)
        emoji_instruction = "Match the emoji style of the original text — if the original has no emojis do not add them." if user_text else "Add relevant emojis."
        body = await ai(
            f"Write a news post based on: {user_text}" if user_text else "Write a short interesting news update.",
            system=(f"You are ＮｅｗＮｅｗｓ™ news bot. Polish the text, be factual. "
                    f"{emoji_instruction} Keep the same overall tone and length category. {mem}"),
            max_tokens=LENGTH_TOKENS[args["length"]])
    _track_announcement(ctx.guild.id, "news", f"{opening_text[:60]} — {body[:80]}")
    if ctx.channel.id in ALL_MCC:
        w = await ctx.send("⏳ Posting…")
        await post_news(opening_text, body, mention, args["langs"], ctx.guild.id)
        noai_note = " `NoAI`" if noai else ""
        await w.edit(content=f"✅ Posted! `{args['length']}` | `{', '.join(args['langs'])}`{noai_note}")
    else:
        pid = pending_add({"type":"news","opening_text":opening_text,"body":body,
                            "mention":mention,"langs":args["langs"],"guild_id":ctx.guild.id,
                            "user_id":ctx.author.id,"user_name":str(ctx.author),
                            "noai":noai,"preview":(opening_text+"\n\n"+body)[:500]})
        await send_mcc(ctx.guild.id, embed=discord.Embed(title="📰 News Pending",
            description=f"**From:** {ctx.author}\n**Length:** {args['length']}"
                        f"{' | **NoAI**' if noai else ''}\n\n"
                        f"{(opening_text+chr(10)*2+body)[:400]}\n\n"
                        f"📋 ID `{pid}` — `!accept {pid}` / `!reject {pid}` / `!edit {pid} <text>`",
            color=0xe67e22, timestamp=uk_now()))
        await ctx.send(f"📋 News sent to MCC. ID: `{pid}`")

@bot.command(name="shortnews")
async def cmd_shortnews(ctx, *, raw: str = ""):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): return
    await cmd_news.callback(ctx, raw="small " + raw)

@bot.command(name="newsr")
async def cmd_newsr(ctx, *, raw: str = ""):
    """Roblox games news — uses Groq for fresh info if NewsAPI empty."""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): return
    w = await ctx.send("⏳ Fetching Roblox news…")
    arts = await fetch_news(query="Roblox update", page_size=3)
    if arts:
        body = fmt_article(arts[0])
    else:
        body = await ai("Write a short Roblox games news update. Be specific about recent Roblox events.",
                        system=_groq_date_system(), max_tokens=220)
    opening = random.choice(GAME_MAP[random.choice(["rb","do","re","da","gr"])]["openings"])
    nc = bot.get_channel(get_news_ch(ctx.guild.id))
    if nc: await nc.send(f"{opening}\n\n{body}")
    await w.edit(content="✅ Roblox news posted.")

@bot.command(name="newsre")
async def cmd_newsre(ctx, *, raw: str = ""):
    """Repo game news."""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): return
    w = await ctx.send("⏳ Fetching Repo news…")
    arts = await fetch_news(query="Repo Roblox game", page_size=3)
    if arts:
        body = fmt_article(arts[0])
    else:
        body = await ai("Write a short news post about the Roblox game 'Repo'. Include any known updates.",
                        system=_groq_date_system(), max_tokens=200)
    nc = bot.get_channel(get_news_ch(ctx.guild.id))
    if nc: await nc.send(f"{random.choice(GAME_MAP['re']['openings'])}\n\n{body}")
    await w.edit(content="✅ Repo news posted.")

@bot.command(name="newsrb")
async def cmd_newsrb(ctx, *, raw: str = ""):
    """Roblox platform news — separate from !newsre (Repo game)."""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): return
    w = await ctx.send("⏳ Fetching Roblox platform news…")
    arts = await fetch_news(query="Roblox platform update 2026", page_size=3)
    if arts:
        body = fmt_article(arts[0])
    else:
        body = await ai("Write a short Roblox platform news update for 2026. Be specific.",
                        system=_groq_date_system(), max_tokens=220)
    nc = bot.get_channel(get_news_ch(ctx.guild.id))
    if nc: await nc.send(f"{random.choice(GAME_MAP['rb']['openings'])}\n\n{body}")
    await w.edit(content="✅ Roblox platform news posted.")

@bot.command(name="newsma")
async def cmd_newsma(ctx, *, raw: str = ""):
    """Minecraft news — uses Groq for fresh info if NewsAPI is empty."""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): return
    w = await ctx.send("⏳ Fetching Minecraft news…")
    arts = await fetch_news(query="Minecraft update 2026", page_size=3)
    if arts:
        body = fmt_article(arts[0])
    else:
        body = await ai("Write a short Minecraft news update. Include recent features or events if known.",
                        system=_groq_date_system(), max_tokens=220)
    nc = bot.get_channel(get_news_ch(ctx.guild.id))
    if nc: await nc.send(f"{random.choice(GAME_MAP['ma']['openings'])}\n\n{body}")
    await w.edit(content="✅ Minecraft news posted.")

@bot.command(name="realnews")
async def cmd_realnews(ctx, *, query: str = ""):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC | ALL_QA: return
    w  = await ctx.send("⏳ Fetching real news… 📡")
    arts = await fetch_news(query=query or None, page_size=5)
    wd   = await get_weather("London")
    nc   = bot.get_channel(get_news_ch(ctx.guild.id))
    if not nc: await w.edit(content="❌ News channel not found."); return
    lines = [random.choice(NORMAL_OPENINGS),""]
    if wd: lines += ["🌦️ **London Weather:**", fmt_weather(wd),""]
    if arts:
        lines.append("📰 **Latest Headlines:**")
        for a in arts[:5]: lines += [fmt_article(a),""]
    else:
        lines.append(await ai("Write a brief current world news summary.", max_tokens=250))
    lines.append("\n⚠️ *Always check your sources and stay kind!*")
    text = "\n".join(lines)
    for chunk in [text[i:i+1990] for i in range(0,len(text),1990)]: await nc.send(chunk)
    await w.edit(content="✅ Real news posted!")

@bot.command(name="announcement")
async def cmd_announcement(ctx, *, raw: str = ""):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    if not raw: await ctx.send("Usage: `!announcement <text>` or `!announcement ai [opts] : <text>`"); return
    parts = raw.split(None,1)
    if parts[0].lower() == "ai":
        rest  = parts[1] if len(parts) > 1 else ""
        args  = parse_news_args(rest)
        ot, _ = pick_opening(args["opening_code"])
        if not ot: ot, _ = await generate_airan(args["opening_code"], args["text"])
        body  = await ai(
            f"Write an announcement: {args['text']}" if args["text"] else "Write a short server announcement.",
            system="You are ＮｅｗＮｅｗｓ™. Clear, engaging, with emojis.", max_tokens=300)
        text  = f"{ot}\n\n{body}"
    else:
        text = raw
    embed = discord.Embed(title="📢 ＮｅｗＮｅｗｓ™ Announcement",
        description=text, color=0xe74c3c, timestamp=uk_now())
    embed.set_footer(text="ＮｅｗＮｅｗｓ™ | Stay informed")
    if ctx.message.attachments: embed.set_image(url=ctx.message.attachments[0].url)
    nc = bot.get_channel(get_news_ch(ctx.guild.id))
    if nc: await nc.send("@here", embed=embed, allowed_mentions=discord.AllowedMentions(everyone=True))
    await ctx.send("✅ Announcement posted.")

# ── Rand / Airan ───────────────────────────────────────────────────────────────
async def _ai_pick_opening(pool: list, context: str = "") -> str:
    """Use AI to pick the most suitable opening from pool based on context.
    Falls back to random if AI unavailable. Mirrors style of provided context
    (e.g. no emojis in context → AI picks/prefers openings without heavy emoji)."""
    if not OPENROUTER_API_KEY and not GROQ_API_KEY and not HUGGINGFACE_TOKEN:
        return random.choice(pool)
    # Build numbered list for AI to pick from
    numbered = "\n".join(f"{i+1}. {o}" for i, o in enumerate(pool))
    ctx_hint = f" The news context is: {context}" if context else " No specific context given."
    style_hint = ""
    if context:
        has_emoji = any(ord(c) > 127 for c in context)
        style_hint = "" if has_emoji else " The context has no emojis so prefer openings with fewer emojis."
    prompt = (f"You are picking the best news opening for ＮｅｗＮｅｗｓ™.{ctx_hint}{style_hint}\n"
              f"Pick the single most suitable opening from this list by replying with ONLY the number.\n{numbered}")
    resp = await ai(prompt, max_tokens=5)
    try:
        idx = int(resp.strip().split()[0]) - 1
        if 0 <= idx < len(pool):
            return pool[idx]
    except Exception:
        pass
    return random.choice(pool)

@bot.command(name="rand")
async def cmd_rand(ctx, *, context: str = ""):
    """AI picks best opening from ALL_OPENINGS (no game openings). Optionally pass context."""
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Picking best opening…")
    opening = await _ai_pick_opening(ALL_OPENINGS, context)
    await msg.edit(content=opening)

@bot.command(name="rand1")
async def cmd_rand1(ctx, *, context: str = ""):
    """AI picks best normal opening."""
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Picking best opening…")
    opening = await _ai_pick_opening(NORMAL_OPENINGS, context)
    await msg.edit(content=opening)

@bot.command(name="rand2")
async def cmd_rand2(ctx, *, context: str = ""):
    """AI picks best middle opening (@here)."""
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Picking best opening…")
    opening = await _ai_pick_opening(MIDDLE_OPENINGS, context)
    await msg.edit(content=opening)

@bot.command(name="rand3")
async def cmd_rand3(ctx, *, context: str = ""):
    """AI picks best emergency opening (@everyone)."""
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Picking best opening…")
    opening = await _ai_pick_opening(EMERGENCY_OPENINGS, context)
    await msg.edit(content=opening)

@bot.command(name="rand4")
async def cmd_rand4(ctx, *, context: str = ""):
    """AI picks best siren opening (@everyone — highest urgency)."""
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Picking best opening…")
    opening = await _ai_pick_opening(SIREN_OPENINGS, context)
    await msg.edit(content=opening)

@bot.command(name="airan")
async def cmd_airan(ctx, *, text: str = ""):
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Generating AI opening…")
    o, _ = await generate_airan("airan", text)
    await msg.edit(content=o)

@bot.command(name="airan1")
async def cmd_airan1(ctx, *, text: str = ""):
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Generating AI opening…")
    o, _ = await generate_airan("1airan", text)
    await msg.edit(content=o)

@bot.command(name="airan2")
async def cmd_airan2(ctx, *, text: str = ""):
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Generating AI opening…")
    o, _ = await generate_airan("2airan", text)
    await msg.edit(content=o)

@bot.command(name="airan3")
async def cmd_airan3(ctx, *, text: str = ""):
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Generating AI opening…")
    o, _ = await generate_airan("3airan", text)
    await msg.edit(content=o)

@bot.command(name="airan4")
async def cmd_airan4(ctx, *, text: str = ""):
    if not valid_guild(ctx.guild): return
    msg = await ctx.send("⏳ Generating AI opening…")
    o, _ = await generate_airan("4airan", text)
    await msg.edit(content=o)

# ── Ask ────────────────────────────────────────────────────────────────────────
@bot.command(name="ask")
async def cmd_ask(ctx, *, question: str = ""):
    if not valid_guild(ctx.guild) or BOT_PAUSED: return
    if ctx.channel.id not in ALL_QA | ALL_BC: return
    if not question: await ctx.send("Usage: `!ask <question>`"); return
    status = check_content(question)
    is_qa  = ctx.channel.id in ALL_QA
    if status == "sexual":
        try: await ctx.message.delete()
        except: pass
        eid = mod_log(ctx.author.id, str(ctx.author), ctx.channel.name, question[:200], "sexual")
        await send_mcc(ctx.guild.id, embed=discord.Embed(title="🚫 18+ Content — !ask",
            description=f"**User:** {ctx.author}\n**Channel:** #{ctx.channel.name}\n"
                        f"**Message:** `{question[:200]}`\n🔑 Event ID: `{eid}`",
            color=0xe74c3c, timestamp=uk_now()))
        if is_qa: await ctx.send("🚫 18+ not allowed here.")
        return
    if status == "rude":
        eid = mod_log(ctx.author.id, str(ctx.author), ctx.channel.name, question[:200], "rude")
        # Pending item 1 — moderation (penalty or dismiss)
        pid_mod = pending_add({"type":"moderation","user_id":ctx.author.id,"user_name":str(ctx.author),
                                "channel":ctx.channel.name,"message":question[:200],
                                "reason":"rude","event_id":eid,"guild_id":ctx.guild.id})
        # Generate a potential AI answer so it's ready if accepted
        mem     = get_memory_context(ctx.guild.id, scope="qa")
        ai_answer = await ai(question,
            system=(f"You are ＮｅｗＮｅｗｓ™, helpful Discord bot from Ukraine 🇺🇦 & England 🇬🇧. "
                    f"Den built most of you. Be friendly, concise, use emojis. {mem}"),
            max_tokens=350)
        # Pending item 2 — reply (answer or stay silent)
        pid_reply = pending_add({"type":"ask_reply","user_id":ctx.author.id,"user_name":str(ctx.author),
                                  "channel_id":ctx.channel.id,"message_id":ctx.message.id,
                                  "question":question[:200],"answer":ai_answer,
                                  "guild_id":ctx.guild.id})
        await send_mcc(ctx.guild.id, embed=discord.Embed(
            title="⚠️ Rude Content — !ask (2 actions needed)",
            description=(f"**User:** {ctx.author}\n**Channel:** #{ctx.channel.name}\n"
                         f"**Question:** `{question[:200]}`\n\n"
                         f"**① Penalty decision** (ID `{pid_mod}`):\n"
                         f"`!accept {pid_mod}` → **apply penalty + warn user**\n"
                         f"`!reject {pid_mod}` → **dismiss flag (no penalty)**\n\n"
                         f"**② Reply decision** (ID `{pid_reply}`):\n"
                         f"`!accept {pid_reply}` → **post the AI answer below**\n"
                         f"`!reject {pid_reply}` → **stay silent, don't answer**\n\n"
                         f"📝 *Prepared answer:* {ai_answer[:300]}{'…' if len(ai_answer)>300 else ''}"),
            color=0xf39c12, timestamp=uk_now()))
        if is_qa:
            await ctx.message.reply("⚠️ Your message was flagged. Please keep it friendly! 😊")
        return
    msg    = await ctx.message.reply("💭 Thinking… ⚙️")
    mem    = get_memory_context(ctx.guild.id, scope="qa")
    answer = await ai(question,
        system=(f"You are ＮｅｗＮｅｗｓ™, helpful Discord bot from Ukraine 🇺🇦 & England 🇬🇧. "
                f"Den built most of you. Be friendly, concise, use emojis. "
                f"If you don't know server-specific facts say: 'I don't have that stored yet — ask Den!' {mem}"),
        max_tokens=350)
    await msg.edit(content=f"💬 {answer}")

# ── Weather ────────────────────────────────────────────────────────────────────
@bot.command(name="weather")
async def cmd_weather(ctx, *, location: str = ""):
    if not valid_guild(ctx.guild) or BOT_PAUSED: return
    if ctx.channel.id not in ALL_QA | ALL_BC: return
    if not location: await ctx.send("Usage: `!weather London`"); return
    parts = location.strip().split(None,1)
    city  = parts[-1] if len(parts) > 1 else parts[0]
    ctry  = parts[0]  if len(parts) > 1 else ""
    msg   = await ctx.send("🌤️ Checking weather…")
    d     = await get_weather(city, ctry)
    await msg.edit(content=fmt_weather(d) if d else "❌ Couldn't fetch weather. Check city name.")

# ── Quiz + quizanswer ──────────────────────────────────────────────────────────
@bot.command(name="quiz")
async def cmd_quiz(ctx, difficulty: str = "medium", *, topic: str = "general knowledge"):
    """!quiz [easy|medium|hard] <topic>  — answers are hidden until you answer!
    Examples:  !quiz hard about cars   |   !quiz About space  (defaults medium)"""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_QA | ALL_BC | ALL_MCC: return
    DIFFS = {"easy","medium","hard"}
    if difficulty.lower() not in DIFFS:
        topic = (difficulty + " " + topic).strip(); difficulty = "medium"
    difficulty = difficulty.lower()
    diff_desc  = {"easy":"simple, beginner-friendly","medium":"moderately challenging","hard":"difficult, expert-level"}[difficulty]
    diff_emoji = {"easy":"🟢","medium":"🟡","hard":"🔴"}[difficulty]
    msg = await ctx.send(f"⚙️ Generating {diff_emoji} **{difficulty}** quiz on *{topic}*… 🧠")
    result = await ai(
        f"Create a {diff_desc} 3-question multiple choice quiz about: {topic}. "
        f"Show ONLY the questions and options, NO answers visible. Format:\n"
        f"**Q1:** Question\nA) opt  B) opt  C) opt  D) opt\n"
        f"**Q2:** Question\nA) opt  B) opt  C) opt  D) opt\n"
        f"**Q3:** Question\nA) opt  B) opt  C) opt  D) opt\n\n"
        f"Then on a new line write exactly: HIDDEN_ANSWERS: 1-X 2-X 3-X",
        max_tokens=450)
    visible = result; hidden = ""
    if "HIDDEN_ANSWERS:" in result:
        spl = result.split("HIDDEN_ANSWERS:")
        visible = spl[0].strip(); hidden = spl[1].strip()
    p = _sf("quiz", ctx.guild.id); d = _read(p)
    d[str(ctx.author.id)] = {"quiz":visible,"answers":hidden,"topic":topic,"difficulty":difficulty}
    _write(p, d)
    await msg.edit(content=f"{diff_emoji} **{difficulty.capitalize()} Quiz: {topic}**\n\n{visible}\n\n"
                           f"*Answers are hidden — use `!quizanswer 1 A 2 B 3 C` to answer all at once!*")

@bot.command(name="quizanswer")
async def cmd_quizanswer(ctx, *, raw: str = ""):
    """!quizanswer 1 A  or all at once: !quizanswer 1 A 2 B 3 C"""
    if not valid_guild(ctx.guild): return
    p = _sf("quiz", ctx.guild.id); d = _read(p)
    qdata = d.get(str(ctx.author.id))
    if not qdata: await ctx.send("❌ No active quiz. Start with `!quiz [easy|medium|hard] <topic>`."); return
    if not raw: await ctx.send("Usage: `!quizanswer 1 A` or `!quizanswer 1 A 2 B 3 C`"); return

    tokens = raw.upper().split(); answers_map = {}
    i = 0
    while i < len(tokens) - 1:
        if tokens[i].isdigit() and tokens[i+1] in "ABCD":
            answers_map[tokens[i]] = tokens[i+1]; i += 2
        else: i += 1
    if not answers_map:
        letters = [t for t in tokens if t in "ABCD"]
        for j, letter in enumerate(letters): answers_map[str(j+1)] = letter
    if not answers_map:
        await ctx.send("❌ Use: `!quizanswer 1 A` or `!quizanswer 1 A 2 B 3 C`"); return

    msg = await ctx.send(f"🔍 Checking {len(answers_map)} answer(s)… 🧠")
    answer_lines = "\n".join(f"Q{qn}: {ans}" for qn, ans in sorted(answers_map.items()))
    # Include the hidden answers in the check prompt (user never sees these)
    hidden_hint = f"\nCorrect answers for reference: {qdata.get('answers','unknown')}" if qdata.get('answers') else ""
    result = await ai(
        f"Quiz:\n{qdata['quiz']}{hidden_hint}\n\n"
        f"Player answered:\n{answer_lines}\n\n"
        f"For each answered question say ✅ correct or ❌ wrong with a SHORT explanation. "
        f"Show correct answers now. Give final score like 2/3 and be encouraging.",
        max_tokens=400)

    diff_emoji = {"easy":"🟢","medium":"🟡","hard":"🔴"}.get(qdata.get("difficulty","medium"),"🟡")
    # Award event tokens for correct answers during events
    score_match = re.search(r'(\d)/3', result)
    if score_match:
        score = int(score_match.group(1))
        d_event = _eread()
        if d_event.get("event") and score > 0:
            add_event_tokens(ctx.author.id, score * 3)
            result += f"\n🎟️ +{score*3} event tokens earned!"

    if len(answers_map) >= 3:
        del d[str(ctx.author.id)]; _write(p, d)
        result += "\n\n🏁 Quiz complete! `!quiz [easy|medium|hard] <topic>` for another!"
    await msg.edit(content=f"{diff_emoji} **Quiz Results for {ctx.author.display_name}:**\n\n{result}")

# ── Game ───────────────────────────────────────────────────────────────────────
@bot.command(name="game")
async def cmd_game(ctx, *, prompt: str = ""):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_QA | ALL_BC | ALL_MCC: return
    if not prompt: await ctx.send("Usage: `!game <describe the game>`"); return
    msg    = await ctx.send("⚙️ Creating game… 🧠")
    result = await ai(f"Create a short fun text-based game about: {prompt}. Include rules. Under 10 steps.", max_tokens=500)
    p = _sf("games", ctx.guild.id); d = _read(p)
    d[str(ctx.author.id)] = {"game": result}
    _write(p, d)
    await msg.edit(content=f"🎮 **Game created!**\n\n{result}\n\nUse `!gameanswer <answer>` to play!")

@bot.command(name="gameanswer")
async def cmd_gameanswer(ctx, *, answer: str = ""):
    if not valid_guild(ctx.guild): return
    p = _sf("games", ctx.guild.id); d = _read(p)
    gdata = d.get(str(ctx.author.id))
    if not gdata: await ctx.send("❌ No active game. Start with `!game`."); return
    msg = await ctx.send("⚙️ Processing… 🧠")
    r   = await ai(f"Game: {gdata['game']}\n\nPlayer answered: {answer}\n\nEvaluate and continue.", max_tokens=300)
    await msg.edit(content=r)

@bot.command(name="shortstory")
async def cmd_shortstory(ctx, *, prompt: str = ""):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_QA | ALL_BC | ALL_MCC: return
    msg = await ctx.send("⚙️ Writing… 🧠")
    r   = await ai(f"Write a fun short story about: {prompt or 'a random adventure'}. Under 200 words.", max_tokens=350)
    await msg.edit(content=f"📖 **Short Story**\n\n{r}")

@bot.command(name="autoidea")
async def cmd_autoidea(ctx):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): return
    msg = await ctx.send("💡 Generating ideas…")
    r   = await ai("Generate 5 creative ideas for a small friends Discord server with news, games, economy tokens, and Roblox.", max_tokens=400)
    await msg.edit(content=f"💡 **Ideas**\n\n{r}")

# ── Photo (Unsplash) ───────────────────────────────────────────────────────────
@bot.command(name="photo")
async def cmd_photo(ctx, *, prompt: str = ""):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): return
    if not prompt: await ctx.send("Usage: `!photo <description>`"); return
    msg = await ctx.send("🔍 Searching for photo…")
    url = await unsplash_photo(prompt)
    if url: await msg.edit(content=f"🖼️ **{prompt}**\n{url}")
    else:   await msg.edit(content="❌ No photo found. Make sure UNSPLASH_KEY is set in .env")

@bot.command(name="describephoto")
async def cmd_describephoto(ctx):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_QA | ALL_BC | ALL_MCC: return
    if not ctx.message.attachments: await ctx.send("📎 Attach an image first."); return
    msg = await ctx.send("🔍 Analysing… 🧠")
    r   = await ai_chat([{"role":"user","content":[
        {"type":"image_url","image_url":{"url":ctx.message.attachments[0].url}},
        {"type":"text","text":"Describe this image in detail. Use emojis."}
    ]}], max_tokens=300)
    await msg.edit(content=f"🖼️ **Description:**\n{r}")

# ── Economy ────────────────────────────────────────────────────────────────────
@bot.command(name="balance")
async def cmd_balance(ctx, member: discord.Member = None):
    if not valid_guild(ctx.guild): return
    target = member or ctx.author
    u = get_user_data(target.id, ctx.guild.id)
    await ctx.send(f"**{target.display_name}'s Balance:**\n"
                   f"💰 Tokens: **{u['tokens']}** | 💎 Mega: **{u['mega_tokens']}**\n"
                   f"❌ Neg: {u['neg_tokens']} | 🔴 Neg Mega: {u['neg_mega']}\n"
                   f"📝 Credit owed: **{u['credit']}**")

@bot.command(name="shop")
async def cmd_shop(ctx, *, flag: str = ""):
    """!shop — show shop in channel. !shop dm — also send to your DMs."""
    if not valid_guild(ctx.guild): return
    lines = ["🏪 **Den's Official Server Shop**\n"]
    for num, item in SHOP_ITEMS.items():
        if item["price"] == 0:               p = "FREE"
        elif item["currency"]=="mega_tokens": p = f"{item['price']} 💎 Mega"
        else:                                 p = f"{item['price']} 💰 Tokens"
        lines.append(f"**{num}.** {item['name']} — {p}\n    _{item['desc']}_")
    lines.append("\n`!buy <number>` · `!convert <tokens>` · `!balance`")
    text = "\n".join(lines)
    # Send in channel always
    for chunk in [text[i:i+1990] for i in range(0,len(text),1990)]:
        await ctx.send(chunk)
    # Optional DM
    if flag.lower() == "dm":
        try:
            for chunk in [text[i:i+1990] for i in range(0,len(text),1990)]:
                await ctx.author.send(chunk)
            await ctx.send(f"📬 Shop also sent to your DMs {ctx.author.mention}!", delete_after=5)
        except Exception:
            pass

@bot.command(name="checkautonews")
async def cmd_checkautonews(ctx):
    if not valid_guild(ctx.guild): return
    if not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    d = _read(LAST_NEWS_FILE)
    await ctx.send(f"📰 **Auto-News:** {'⏸️ Paused' if AUTONEWS_PAUSED else '▶️ Active'}\n"
                   f"📅 Last run: `{d.get('last_run','Never')}`\n"
                   f"⏰ Schedule: Saturdays 13:30 UK time")

@bot.command(name="buy")
async def cmd_buy(ctx, item_num: str = ""):
    if not valid_guild(ctx.guild) or BOT_PAUSED: return
    if ctx.channel.id not in ALL_QA | ALL_BC | ALL_RULES: return
    if not item_num.isdigit(): await ctx.send("Usage: `!buy <item number>`"); return
    num = int(item_num)
    if num not in SHOP_ITEMS: await ctx.send("❌ Item not found. Use `!shop`."); return
    item = SHOP_ITEMS[num]
    gid  = ctx.guild.id
    u    = get_user_data(ctx.author.id, gid)
    cur  = item["currency"]; price = item["price"]

    if u.get("credit",0) > 0:
        await ctx.send("❌ You have unpaid credit. Use `!paycredit <amount>` first."); return

    # Free / utility items
    if price == 0:
        if num == 7:
            await ctx.send("ℹ️ Use `!convert 50` to convert 50 tokens → 1 Mega Token."); return
        if num in (8, 9, 21):
            u.setdefault("items",[]).append(item["name"])
            save_user_data(ctx.author.id, gid, u)
            await ctx.send(f"✅ **{item['name']}** is FREE — enjoy!")
            await send_mcc(gid, embed=discord.Embed(title="🛒 Free Item Claimed",
                description=f"**User:** {ctx.author}\n**Item:** {item['name']} (#{num})",
                color=0x2ecc71, timestamp=uk_now()))
            return

    if u.get(cur,0) < price:
        lbl = "Mega Tokens 💎" if cur=="mega_tokens" else "Tokens 💰"
        await ctx.send(f"❌ Not enough {lbl}. You have **{u.get(cur,0)}**, need **{price}**."); return

    # Gamble items — handle immediately, no deduct-before-check bug
    if num == 22:
        u["tokens"] -= price
        won = random.random() < 0.4
        if won: u["tokens"] += 20
        save_user_data(ctx.author.id, gid, u)
        result_str = "**WON 20 tokens!** 🎉" if won else "lost. Better luck next time!"
        await ctx.send(f"🎲 Gamble Pass — You {result_str}")
        await send_mcc(gid, embed=discord.Embed(title="🎲 Gamble Pass Used",
            description=f"**User:** {ctx.author}\nResult: {result_str}\nBalance: {u['tokens']} tokens",
            color=0xf39c12, timestamp=uk_now()))
        return
    if num == 23:
        u["tokens"] -= price; roll = random.random()
        if   roll < 0.4: u["tokens"] += 30;       result_str = "**WON 30 tokens!** 🎉"
        elif roll < 0.5: u["mega_tokens"] += 3;    result_str = "**JACKPOT! +3 Mega Tokens!** 🌟"
        else:                                       result_str = "lost. 😔"
        save_user_data(ctx.author.id, gid, u)
        await ctx.send(f"🎰 Premium Gamble — You {result_str}")
        await send_mcc(gid, embed=discord.Embed(title="🎰 Premium Gamble Used",
            description=f"**User:** {ctx.author}\nResult: {result_str}",
            color=0xf39c12, timestamp=uk_now()))
        return
    if num == 24:
        u["tokens"] -= price; roll = random.random()
        rewards = ["lost 5 tokens 😔", "+10 tokens 🎉", "+1 Mega Token 💎", "+25 tokens 🌟", "nothing (break even)"]
        weights  = [0.3, 0.35, 0.1, 0.05, 0.2]
        from itertools import accumulate
        acc = list(accumulate(weights))
        result_idx = next(i for i, a in enumerate(acc) if roll < a)
        reward_str = rewards[result_idx]
        if "25 tokens" in reward_str:   u["tokens"] += 25
        elif "10 tokens" in reward_str: u["tokens"] += 10
        elif "Mega" in reward_str:      u["mega_tokens"] += 1
        elif "lost 5" in reward_str:    u["tokens"] = max(0, u["tokens"] - 5)
        save_user_data(ctx.author.id, gid, u)
        await ctx.send(f"🎡 Spin the Wheel — You got: **{reward_str}**")
        await send_mcc(gid, embed=discord.Embed(title="🎡 Spin the Wheel",
            description=f"**User:** {ctx.author}\nResult: {reward_str}",
            color=0xf39c12, timestamp=uk_now()))
        return

    # Normal purchase
    u[cur] -= price
    u.setdefault("items",[]).append(item["name"])
    save_user_data(ctx.author.id, gid, u)
    pid = pending_add({"type":"purchase","user_id":ctx.author.id,"user_name":str(ctx.author),
                        "item_num":num,"item_name":item["name"],"price":price,"currency":cur,
                        "guild_id":gid})
    await send_mcc(gid, embed=discord.Embed(title="🛒 New Purchase",
        description=f"**User:** {ctx.author} (`{ctx.author.id}`)\n"
                    f"**Item:** {item['name']} (#{num})\n"
                    f"**Price:** {price} {cur}\n"
                    f"**User balance after:** {u.get(cur,0)} {cur}\n\n"
                    f"📋 ID `{pid}` — deliver item then `!accept {pid}`",
        color=0xf39c12, timestamp=uk_now()))
    await ctx.send(f"✅ Purchased **{item['name']}**! ⏳ Waiting for delivery.")

@bot.command(name="convert")
async def cmd_convert(ctx, amount: str = "50"):
    """!convert 50 → 1 Mega Token  (must be multiple of 50)"""
    if not valid_guild(ctx.guild): return
    if not amount.isdigit(): await ctx.send("Usage: `!convert <tokens>` e.g. `!convert 50`"); return
    amt = int(amount)
    if amt < 50: await ctx.send("❌ Minimum 50 tokens to convert."); return
    megas = amt // 50; cost = megas * 50
    u = get_user_data(ctx.author.id, ctx.guild.id)
    if u["tokens"] < cost:
        await ctx.send(f"❌ Not enough tokens. You have **{u['tokens']}**, need **{cost}**."); return
    u["tokens"] -= cost; u["mega_tokens"] += megas
    save_user_data(ctx.author.id, ctx.guild.id, u)
    await ctx.send(f"💎 Converted **{cost}** tokens → **{megas}** Mega Token(s)!\n"
                   f"Balance: **{u['tokens']}** 💰 | **{u['mega_tokens']}** 💎")

@bot.command(name="credit")
async def cmd_credit(ctx, *, raw: str = ""):
    """Owner sets credit: !credit @user 20  or  !credit 20  (sets own for testing)"""
    if not valid_guild(ctx.guild): return
    if not is_owner(ctx.author.id):
        u = get_user_data(ctx.author.id, ctx.guild.id)
        await ctx.send(f"📝 Your credit owed: **{u.get('credit',0)}** tokens.")
        return
    if not raw:
        await ctx.send("Usage: `!credit @user <amount>` or `!credit <amount>`"); return
    parts   = raw.split()
    uid_m   = re.search(r'<@!?(\d+)>', parts[0])
    if uid_m and len(parts) >= 2:
        target_id = int(uid_m.group(1))
        try:
            amount = int(parts[1])
            u = get_user_data(target_id, ctx.guild.id)
            u["credit"] = amount; save_user_data(target_id, ctx.guild.id, u)
            await ctx.send(f"📝 Credit for <@{target_id}> set to **{amount}** tokens.")
        except ValueError:
            await ctx.send("Amount must be a number.")
    else:
        try:
            amount = int(parts[0])
            u = get_user_data(ctx.author.id, ctx.guild.id)
            u["credit"] = amount; save_user_data(ctx.author.id, ctx.guild.id, u)
            await ctx.send(f"📝 Your credit set to **{amount}** tokens.")
        except ValueError:
            await ctx.send("Usage: `!credit @user <amount>` or `!credit <amount>`")

@bot.command(name="paycredit")
async def cmd_paycredit(ctx, amount: str = ""):
    """Pay back your credit debt: !paycredit 10"""
    if not valid_guild(ctx.guild): return
    if not amount.isdigit(): await ctx.send("Usage: `!paycredit <amount>`"); return
    amt = int(amount)
    u   = get_user_data(ctx.author.id, ctx.guild.id)
    if u.get("credit",0) <= 0: await ctx.send("✅ You have no credit to pay back."); return
    if u["tokens"] < amt:
        await ctx.send(f"❌ Not enough tokens. You have **{u['tokens']}**."); return
    pay = min(amt, u["credit"])
    u["tokens"] -= pay; u["credit"] = max(0, u["credit"] - pay)
    save_user_data(ctx.author.id, ctx.guild.id, u)
    await ctx.send(f"✅ Paid back **{pay}** tokens of credit. Credit remaining: **{u['credit']}**")

@bot.command(name="givegift")
async def cmd_givegift(ctx, member: discord.Member = None, amount: int = 0, *, note: str = ""):
    if not valid_guild(ctx.guild) or not is_owner(ctx.author.id):
        await ctx.send("❌ Owner only."); return
    if not member: await ctx.send("Usage: `!givegift @user <amount> [note]`"); return
    add_tokens(member.id, ctx.guild.id, amount)
    sign = "+" if amount >= 0 else ""
    await ctx.send(f"🎁 Gave **{sign}{amount}** tokens to {member.mention}. {note}")
    await send_mcc(ctx.guild.id, f"🎁 Gift: {ctx.author} → {member}: `{sign}{amount}` tokens. {note or ''}")

# ── Negative tokens ────────────────────────────────────────────────────────────
def _neg_mod(uid: int, gid: int, key: str, amount: int):
    """Generic helper to add/remove a negative token field."""
    u = get_user_data(uid, gid)
    u[key] = max(0, u.get(key, 0) + amount)
    save_user_data(uid, gid, u)
    return u[key]

@bot.command(name="addnegative")
async def cmd_addnegative(ctx, member: discord.Member = None, amount: str = "1"):
    """!addnegative @user [amount]"""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not member: await ctx.send("Usage: `!addnegative @user [amount]`"); return
    if not amount.isdigit(): await ctx.send("Amount must be a number."); return
    new_val = _neg_mod(member.id, ctx.guild.id, "neg_tokens", int(amount))
    await ctx.send(f"❌ Added **{amount}** negative token(s) to {member.mention}. Total: **{new_val}** ❌")
    await send_mcc(ctx.guild.id, f"❌ Neg tokens +{amount} for {member} by {ctx.author}. Total: {new_val}")

@bot.command(name="removenegative")
async def cmd_removenegative(ctx, member: discord.Member = None, amount: str = "1"):
    """!removenegative @user [amount]"""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not member: await ctx.send("Usage: `!removenegative @user [amount]`"); return
    if not amount.isdigit(): await ctx.send("Amount must be a number."); return
    new_val = _neg_mod(member.id, ctx.guild.id, "neg_tokens", -int(amount))
    await ctx.send(f"✅ Removed **{amount}** negative token(s) from {member.mention}. Total: **{new_val}** ❌")
    await send_mcc(ctx.guild.id, f"✅ Neg tokens -{amount} for {member} by {ctx.author}. Total: {new_val}")

@bot.command(name="addmeganegative")
async def cmd_addmeganegative(ctx, member: discord.Member = None, amount: str = "1"):
    """!addmeganegative @user [amount]"""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not member: await ctx.send("Usage: `!addmeganegative @user [amount]`"); return
    if not amount.isdigit(): await ctx.send("Amount must be a number."); return
    new_val = _neg_mod(member.id, ctx.guild.id, "neg_mega", int(amount))
    await ctx.send(f"🔴 Added **{amount}** Mega Negative to {member.mention}. Total: **{new_val}** 🔴")
    await send_mcc(ctx.guild.id, f"🔴 Mega neg +{amount} for {member} by {ctx.author}. Total: {new_val}")

@bot.command(name="removemeganegative")
async def cmd_removemeganegative(ctx, member: discord.Member = None, amount: str = "1"):
    """!removemeganegative @user [amount]"""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not member: await ctx.send("Usage: `!removemeganegative @user [amount]`"); return
    if not amount.isdigit(): await ctx.send("Amount must be a number."); return
    new_val = _neg_mod(member.id, ctx.guild.id, "neg_mega", -int(amount))
    await ctx.send(f"✅ Removed **{amount}** Mega Negative from {member.mention}. Total: **{new_val}** 🔴")
    await send_mcc(ctx.guild.id, f"✅ Mega neg -{amount} for {member} by {ctx.author}. Total: {new_val}")

@bot.command(name="leaderboard")
async def cmd_leaderboard(ctx):
    if not valid_guild(ctx.guild): return
    data  = _read(_tpath(ctx.guild.id)); users = data.get("users",{})
    if not users: await ctx.send("No data yet."); return
    sorted_u = sorted(users.items(), key=lambda x: x[1].get("tokens",0), reverse=True)
    lines    = []
    for i, (uid, ud) in enumerate(sorted_u[:10], 1):
        m    = ctx.guild.get_member(int(uid))
        name = m.display_name if m else f"User {uid}"
        lines.append(f"**{i}.** {name} — {ud.get('tokens',0)}💰 {ud.get('mega_tokens',0)}💎")
    await ctx.send("🏆 **Top Token Holders**\n" + "\n".join(lines))

# ── Checkdidbad ────────────────────────────────────────────────────────────────
@bot.command(name="checkdidbad")
async def cmd_checkdidbad(ctx, member: discord.Member = None):
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    data = _read(MOD_FILE); off = data.get("offenders",{})
    if member:
        rec = off.get(str(member.id))
        if not rec: await ctx.send(f"✅ No records for {member.mention}."); return
        evts  = sorted(rec.get("events",[]), key=lambda e: e.get("time",""), reverse=True)
        lines = [f"📋 **{member.display_name}** ({len(evts)} events):"]
        for i, e in enumerate(evts, 1):
            reason = e.get("reason",""); raw = e.get("message","")
            display = "||"+"*"*min(len(raw),30)+"|| *(blurred)*" if reason=="sexual" else f"`{raw[:120]}`"
            lines.append(f"\n**{i}.** {severity_label_full(reason)}\n"
                         f"   📅 `{e.get('time','?')[:16].replace('T',' ')}` | 📍 `#{e.get('channel','?')}` | 🔑 `{e.get('event_id','?')}`\n"
                         f"   💬 {display}")
        out = "\n".join(lines)
    else:
        if not off: await ctx.send("✅ No offenders."); return
        def lt(rec): evts=rec[1].get("events",[]); return evts[-1].get("time","") if evts else ""
        lines = ["📋 **All Offenders (newest first):**\n"]
        for uid, rec in sorted(off.items(), key=lt, reverse=True):
            m    = ctx.guild.get_member(int(uid)); name = m.display_name if m else uid
            evts = rec.get("events",[]); reasons = [e.get("reason","") for e in evts]
            worst = "🔴 Extreme" if "sexual" in reasons else "🟠 Moderate" if "rude" in reasons else "🟡 Minimal"
            last_t  = evts[-1].get("time","?")[:10] if evts else "?"
            last_ch = evts[-1].get("channel","?") if evts else "?"
            lines.append(f"• **{name}** — {len(evts)} event(s) | {worst} | Last: `{last_t}` #{last_ch}")
        out = "\n".join(lines)
    for chunk in [out[i:i+1900] for i in range(0,len(out),1900)]: await ctx.send(chunk)

# ── Poll ───────────────────────────────────────────────────────────────────────
@bot.command(name="poll")
async def cmd_poll(ctx, *, raw: str = ""):
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if ctx.channel.id not in ALL_BC | ALL_MCC: return
    parts = [p.strip() for p in raw.split("|") if p.strip()]
    if len(parts) < 3: await ctx.send("Usage: `!poll Question | Option A | Option B`"); return
    question = parts[0]; options = parts[1:]
    if ctx.channel.id in ALL_MCC:
        view = PollView(question, options)
        pc   = bot.get_channel(get_polls_ch(ctx.guild.id))
        if not pc: await ctx.send("❌ Polls channel not found."); return
        e = discord.Embed(title=f"🗳️ {question}",
            description="\n".join(f"• {o}" for o in options), color=0x9b59b6, timestamp=uk_now())
        e.set_footer(text="Click to vote!")
        await pc.send(embed=e, view=view)
        await ctx.send("✅ Poll posted!")
    else:
        pid = pending_add({"type":"poll","question":question,"options":options,
                            "guild_id":ctx.guild.id,"user_id":ctx.author.id,"user_name":str(ctx.author)})
        await send_mcc(ctx.guild.id, embed=discord.Embed(title="🗳️ Poll Pending",
            description=f"**From:** {ctx.author}\n**Q:** {question}\n**Options:** {', '.join(options)}\n\n"
                        f"📋 ID `{pid}` — `!accept {pid}` / `!reject {pid}`",
            color=0x9b59b6, timestamp=uk_now()))
        await ctx.send(f"📋 Poll sent to MCC. ID: `{pid}`")

# ── Info ───────────────────────────────────────────────────────────────────────
@bot.command(name="info")
async def cmd_info(ctx, target_id: str = ""):
    if not valid_guild(ctx.guild): return
    gid = ctx.guild.id
    if not target_id:
        facts   = learn_list(gid); pending = pending_get_all()
        users   = _read(_tpath(gid)).get("users",{})
        e = discord.Embed(title="ℹ️ ＮｅｗＮｅｗｓ™ Info", color=0x3498db, timestamp=uk_now())
        e.add_field(name="🧠 Facts",        value=str(len(facts)),   inline=True)
        e.add_field(name="📋 Pending",      value=str(len(pending)), inline=True)
        e.add_field(name="👥 Users",        value=str(len(users)),   inline=True)
        e.add_field(name="📡 Auto-news",    value="⏸️" if AUTONEWS_PAUSED else "▶️", inline=True)
        e.add_field(name="🛡️ Moderation",  value="⏸️" if MOD_PAUSED else "▶️",     inline=True)
        e.add_field(name="🤖 AI Stack",     value="OpenRouter → Groq → HuggingFace", inline=False)
        await ctx.send(embed=e); return
    for f in learn_list(gid):
        if f.get("id") == target_id:
            e = discord.Embed(title=f"📄 Fact `{target_id}`", description=f["text"],
                color=0x2ecc71, timestamp=uk_now())
            e.add_field(name="By",   value=str(f.get("by","?")), inline=True)
            e.add_field(name="Time", value=f.get("time","?")[:16], inline=True)
            e.set_footer(text=f"Edit: !edit {target_id} <text>")
            await ctx.send(embed=e); return
    item = pending_find(target_id)
    if item:
        e = discord.Embed(title=f"📋 Pending `{target_id}`",
            description=str(item.get("text",item.get("body",item.get("question","")))),
            color=0xf39c12, timestamp=uk_now())
        e.add_field(name="From", value=item.get("user_name","?"), inline=True)
        e.add_field(name="Type", value=item.get("type","?"),      inline=True)
        e.set_footer(text=f"!accept {target_id} | !reject {target_id} | !edit {target_id} <text>")
        await ctx.send(embed=e); return
    await ctx.send(f"❌ No fact or pending item `{target_id}`.")

# ── Letter ─────────────────────────────────────────────────────────────────────
@bot.command(name="letter")
async def cmd_letter(ctx, *, raw: str = ""):
    """!letter <text> | !letter ai <topic> | !letter @user <text>
    Posts in rules channel AND sends DM to target if mentioned."""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not raw: await ctx.send("Usage: `!letter <text>` / `!letter ai <topic>` / `!letter @user <text>`"); return
    parts = raw.split(None, 1); lid = make_id(); target_member = None
    # Check for @mention
    uid_m = re.search(r'<@!?(\d+)>', parts[0])
    if uid_m:
        target_member = ctx.guild.get_member(int(uid_m.group(1)))
        raw = parts[1].strip() if len(parts) > 1 else ""
        parts = raw.split(None, 1) if raw else []
    if parts and parts[0].lower() == "ai":
        topic = parts[1] if len(parts) > 1 else "a general server letter"
        text  = await ai(f"Write a short, friendly official letter for a Discord server about: {topic}. "
                         f"Use emojis, keep it warm and clear.", max_tokens=250)
    else:
        text = raw if raw else (parts[0] if parts else "")
    if not text: await ctx.send("❌ No letter text provided."); return
    embed = discord.Embed(title=f"📜 Official Letter | ID `{lid}`",
        description=text, color=0x8e44ad, timestamp=uk_now())
    embed.set_footer(text=f"From: {ctx.author.display_name} | ＮｅｗＮｅｗｓ™")
    if target_member: embed.add_field(name="📬 To", value=target_member.mention, inline=True)
    # DM target
    dm_sent = False
    if target_member:
        try:
            await target_member.send(f"📜 **Letter from {ctx.author.display_name}!**", embed=embed)
            dm_sent = True
        except Exception: pass
    # Rules channel
    rc = bot.get_channel(get_rules_ch(ctx.guild.id))
    if rc: await rc.send(target_member.mention if target_member else "", embed=embed)
    dm_note = " ✉️ DM sent!" if dm_sent else (" ⚠️ DM failed" if target_member else "")
    await ctx.send(f"✅ Letter `{lid}` posted in rules channel.{dm_note}")
    d = _read(_sf("letters", ctx.guild.id))
    d.setdefault("letters",[]).append({"id":lid,"from":str(ctx.author),
        "to":str(target_member) if target_member else "all",
        "text":text[:300],"time":uk_now().isoformat()})
    _write(_sf("letters", ctx.guild.id), d)

# ── Letter Poll ────────────────────────────────────────────────────────────────
# Private poll sent as a letter to rules channel (or a specific user via DM).
# Options shown as buttons. Votes go to MCC. 1-week timeout. "Are you sure?" confirm.
import datetime as _dt

class LetterPollView(discord.ui.View):
    """Letter poll with up to 6 options, 1-week timeout, confirm dialog, results to MCC."""
    def __init__(self, poll_id: str, question: str, options: list,
                 guild_id: int, creator_id: int):
        super().__init__(timeout=604800)
        self.poll_id    = poll_id
        self.question   = question
        self.options    = options[:6]   # max 6
        self.guild_id   = guild_id
        self.creator_id = creator_id
        self.votes: dict[int, int] = {}
        for i, opt in enumerate(self.options):
            row = 0 if i < 3 else 1   # 3 buttons per row
            btn = discord.ui.Button(
                label=f"{opt}",
                custom_id=f"lp_{poll_id}_{i}",
                style=discord.ButtonStyle.primary,
                row=row)
            btn.callback = self._make_cb(i)
            self.add_item(btn)

    def _make_cb(self, idx: int):
        async def callback(interaction: discord.Interaction):
            uid = interaction.user.id
            chosen = self.options[idx]
            # "Are you sure?" confirm view
            confirm_view = _LetterPollConfirm(self, uid, idx, chosen)
            await interaction.response.send_message(
                f"🤔 **Are you sure you want to vote for:** `{chosen}`?\n"
                f"You have 5 minutes to confirm or you can change your mind.",
                view=confirm_view, ephemeral=True)
        return callback

    async def on_timeout(self):
        # Disable all buttons when poll expires
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

    def build_results_text(self) -> str:
        counts = [0] * len(self.options)
        for v in self.votes.values(): counts[v] += 1
        total = sum(counts)
        lines = [f"📊 **Poll Results** — `{self.question}`\n"]
        for i, opt in enumerate(self.options):
            bar = "█" * counts[i] + "░" * (total - counts[i]) if total > 0 else "░░░░░"
            pct = int(counts[i]/total*100) if total > 0 else 0
            lines.append(f"**{opt}:** {counts[i]} vote(s) ({pct}%) {bar[:10]}")
        lines.append(f"\nTotal votes: **{total}**")
        return "\n".join(lines)

class _LetterPollConfirm(discord.ui.View):
    """5-minute confirm dialog shown ephemerally to the voter."""
    def __init__(self, parent: LetterPollView, uid: int, idx: int, chosen: str):
        super().__init__(timeout=300)
        self.parent = parent; self.uid = uid; self.idx = idx; self.chosen = chosen

    @discord.ui.button(label="✅ Yes, confirm", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.uid:
            await interaction.response.send_message("❌ This isn't your vote.", ephemeral=True); return
        self.parent.votes[self.uid] = self.idx
        self.stop()
        await interaction.response.edit_message(
            content=f"✅ Vote recorded for **{self.chosen}**! You can change it within the next 5 minutes.",
            view=None)
        # Report to MCC
        results = self.parent.build_results_text()
        guild   = bot.get_guild(self.parent.guild_id)
        member  = guild.get_member(self.uid) if guild else None
        name    = member.display_name if member else str(self.uid)
        await send_mcc(self.parent.guild_id, embed=discord.Embed(
            title=f"🗳️ Letter Poll Vote — `{self.parent.poll_id}`",
            description=f"**{name}** voted for: **{self.chosen}**\n\n{results}",
            color=0x8e44ad, timestamp=uk_now()))

    @discord.ui.button(label="❌ Cancel", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.uid:
            await interaction.response.send_message("❌ This isn't your vote.", ephemeral=True); return
        self.stop()
        await interaction.response.edit_message(content="↩️ Vote cancelled. You can still vote.", view=None)

@bot.command(name="letterpoll")
async def cmd_letterpoll(ctx, *, raw: str = ""):
    """!letterpoll [ai :] Question | Option A | Option B [| Option C | Option D]
    Sends a private poll letter to the rules channel with vote buttons.
    AI mode: !letterpoll ai : What should we do this weekend? | Gaming | Movie night | Hangout"""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not raw:
        await ctx.send("Usage: `!letterpoll Question | Option A | Option B [| C | D]`\n"
                       "AI mode: `!letterpoll ai : Topic | Option A | Option B`"); return

    # AI mode: !letterpoll ai : topic
    ai_mode = False
    if raw.lower().startswith("ai"):
        ai_mode = True
        raw = raw[2:].lstrip(": ").strip()
        # If no options given, AI generates them too
        if "|" not in raw:
            ai_result = await ai(
                f"Create a short letter poll about: {raw}. "
                f"Format: Question | Option A | Option B | Option C "
                f"(give exactly 3-4 options, pipe-separated, no extra text)",
                max_tokens=120)
            raw = ai_result.strip()

    parts = [p.strip() for p in raw.split("|") if p.strip()]
    if len(parts) < 3:
        await ctx.send("❌ Need at least a question and 2 options. Format: `!letterpoll Q | A | B`"); return
    if len(parts) > 5:
        await ctx.send("❌ Maximum 4 options (5 parts total)."); return

    question = parts[0]
    options  = parts[1:7]  # max 6 options

    # AI can polish the question
    if ai_mode:
        question = await ai(
            f"Rewrite this poll question to be clear and friendly for a Discord server: {question}",
            max_tokens=60)
        question = question.strip().strip('"')

    lid  = make_id()
    view = LetterPollView(lid, question, options, ctx.guild.id, ctx.author.id)

    embed = discord.Embed(
        title=f"🗳️ Letter Poll | ID `{lid}`",
        description=(f"**{question}**\n\n"
                     f"Click a button to vote. You'll get a confirmation step.\n"
                     f"⏰ This poll closes in **7 days**.\n\n"
                     + "\n".join(f"• {opt}" for opt in options)),
        color=0x8e44ad, timestamp=uk_now())
    embed.set_footer(text=f"Created by {ctx.author.display_name} | ＮｅｗＮｅｗｓ™")

    rc = bot.get_channel(get_rules_ch(ctx.guild.id))
    if rc:
        await rc.send(embed=embed, view=view)
    await ctx.send(f"✅ Letter poll `{lid}` posted in rules channel! Options: {', '.join(options)}")

    # Log to MCC
    await send_mcc(ctx.guild.id, embed=discord.Embed(
        title=f"🗳️ New Letter Poll Created — `{lid}`",
        description=(f"**From:** {ctx.author}\n**Question:** {question}\n"
                     f"**Options:** {', '.join(options)}\n"
                     f"**AI mode:** {'Yes' if ai_mode else 'No'}\n"
                     f"Results will appear here as people vote."),
        color=0x8e44ad, timestamp=uk_now()))

    # Save to letters log
    d = _read(_sf("letters", ctx.guild.id))
    d.setdefault("letters", []).append({
        "id": lid, "type": "poll", "from": str(ctx.author),
        "question": question, "options": options, "time": uk_now().isoformat()
    })
    _write(_sf("letters", ctx.guild.id), d)

# ── TTS Setup ─────────────────────────────────────────────────────────────────
# Requires: py -3.11 -m pip install "discord.py[voice]" gTTS
# Also requires FFmpeg installed and in PATH.
# Python 3.11 is required — PyNaCl doesn't support 3.14.
try:
    from gtts import gTTS
    import io as _io
    _TTS_AVAILABLE = True
    log.info("gTTS loaded — TTS enabled.")
except ImportError:
    _TTS_AVAILABLE = False
    log.info("gTTS not installed — TTS disabled. Run: py -3.11 -m pip install gTTS")

# Track what was announced today for !voice all / !voice summary
_today_announced: dict = {}   # guild_id -> list of {"type", "text", "time"}

def _track_announcement(gid: int, atype: str, text: str):
    """Track what was announced so !voice can summarise it."""
    _today_announced.setdefault(gid, []).append({
        "type": atype, "text": text[:300], "time": uk_now().isoformat()
    })
    # Keep last 50 per guild
    if len(_today_announced[gid]) > 50:
        _today_announced[gid] = _today_announced[gid][-50:]

async def _speak(voice_client: discord.VoiceClient, text: str, lang: str = "en"):
    """Generate TTS audio and play in VC. Splits long text automatically."""
    if not _TTS_AVAILABLE:
        log.info("TTS skipped — gTTS not available")
        return
    if not voice_client or not voice_client.is_connected():
        return
    if voice_client.is_playing():
        voice_client.stop()
        await asyncio.sleep(0.5)
    # Split text into chunks of max 400 chars on sentence boundaries
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    chunks = []; current = ""
    for s in sentences:
        if len(current) + len(s) < 400:
            current += (" " if current else "") + s
        else:
            if current: chunks.append(current)
            current = s
    if current: chunks.append(current)
    if not chunks: return
    loop = asyncio.get_event_loop()
    for chunk in chunks:
        # Strip markdown for speech
        clean = re.sub(r'[*_`#\[\]()>~|]', '', chunk).strip()
        clean = re.sub(r'<@\d+>', '', clean).strip()
        if not clean: continue
        def _make_audio(txt=clean, lg=lang):
            tts = gTTS(text=txt[:500], lang=lg, slow=False)
            buf = _io.BytesIO()
            tts.write_to_fp(buf)
            buf.seek(0)
            return buf
        try:
            buf = await loop.run_in_executor(None, _make_audio)
            src = discord.FFmpegPCMAudio(buf, pipe=True)
            voice_client.play(src)
            # Wait for this chunk to finish before playing next
            for _ in range(300):
                if not voice_client.is_playing(): break
                await asyncio.sleep(0.1)
        except Exception as e:
            log.error("TTS chunk error: %s", e)
            break

_vc_connecting: set = set()

# Supported TTS language codes for accent/language option
VOICE_LANGS = {
    # English
    "english":"en","en":"en","eng":"en",
    # Ukrainian
    "ukrainian":"uk","ukr":"uk","uk":"uk",
    # Spanish
    "spanish":"es","spa":"es","es":"es",
    # German
    "german":"de","ger":"de","de":"de",
    # Arabic
    "arabic":"ar","arb":"ar","ar":"ar",
    # Urdu / Pakistani
    "urdu":"ur","pak":"ur","ur":"ur",
    # French
    "french":"fr","fra":"fr","fr":"fr",
    # Hindi
    "hindi":"hi","hin":"hi","hi":"hi",
    # Polish
    "polish":"pl","pol":"pl","pl":"pl",
    # Japanese
    "japanese":"ja","jpn":"ja","ja":"ja",
    # Turkish
    "turkish":"tr","tur":"tr","tr":"tr",
    # Portuguese / Brazilian
    "portuguese":"pt","por":"pt","pt":"pt",
    "brazilian":"pt","brz":"pt",
    # Italian
    "italian":"it","ita":"it","it":"it",
    # Russian
    "russian":"ru","rus":"ru","ru":"ru",
    # Dutch
    "dutch":"nl","nld":"nl","nl":"nl",
    # Korean
    "korean":"ko","kor":"ko","ko":"ko",
}

# Reverse map: code -> display name + flag
VOICE_LANG_NAMES = {
    "en":"English 🇬🇧","uk":"Ukrainian 🇺🇦","es":"Spanish 🇪🇸",
    "de":"German 🇩🇪","ar":"Arabic 🇸🇦","ur":"Urdu 🇵🇰",
    "fr":"French 🇫🇷","hi":"Hindi 🇮🇳","pl":"Polish 🇵🇱",
    "ja":"Japanese 🇯🇵","tr":"Turkish 🇹🇷","pt":"Portuguese 🇧🇷",
    "it":"Italian 🇮🇹","ru":"Russian 🇷🇺","nl":"Dutch 🇳🇱","ko":"Korean 🇰🇷",
}

async def _vc_connect(ctx) -> Optional[discord.VoiceClient]:
    """Connect to VC or return existing connection. Returns None on failure."""
    gid = ctx.guild.id
    if gid in _vc_connecting:
        await ctx.send("⏳ Already connecting, please wait…"); return None
    _vc_connecting.add(gid)
    try:
        if ctx.voice_client and ctx.voice_client.is_connected():
            return ctx.voice_client
        if ctx.author.voice and ctx.author.voice.channel:
            target_vc = ctx.author.voice.channel
        else:
            target_vc = bot.get_channel(get_vc_ch(gid))
        if not target_vc or not isinstance(target_vc, discord.VoiceChannel):
            await ctx.send("❌ No voice channel found. Join a VC first."); return None
        try:
            if ctx.voice_client:
                await ctx.voice_client.move_to(target_vc); return ctx.voice_client
            else:
                return await asyncio.wait_for(target_vc.connect(), timeout=15)
        except asyncio.TimeoutError:
            await ctx.send("❌ VC timed out. Check bot has CONNECT + SPEAK permissions."); return None
        except discord.errors.ConnectionClosed as e:
            await ctx.send(f"❌ VC connection closed (code {e.code}). Kick bot from VC and retry."); return None
        except Exception as e:
            await ctx.send(f"❌ VC error: {e}"); return None
    finally:
        _vc_connecting.discard(gid)

def _get_server_lang(gid: int) -> str:
    """Read TTS language FRESH from file every call — never cached."""
    return _eread().get(f"vc_lang_{gid}", "en")

def _set_server_lang(gid: int, lang_code: str):
    d = _eread(); d[f"vc_lang_{gid}"] = lang_code; _ewrite(d)

def _parse_voice_text(raw: str) -> tuple:
    """Return (subcommand, text, override_lang_code, noai).
    Last token = lang override if it's a known VOICE_LANGS key.
    noai = stripped from anywhere in the string."""
    parts = raw.strip().split(None, 1)
    sub   = parts[0].lower() if parts else ""
    rest  = parts[1].strip() if len(parts) > 1 else ""
    noai  = False
    if re.search(r'(?i)\bnoai\b', rest):
        rest = re.sub(r'(?i)\bnoai\b', '', rest).strip(); noai = True
    # Check trailing lang override (last word only)
    override_lang = None
    words = rest.split()
    if words and words[-1].lower() in VOICE_LANGS:
        override_lang = VOICE_LANGS[words[-1].lower()]
        rest = " ".join(words[:-1]).strip()
    return sub, rest, override_lang, noai

@bot.command(name="setvoice")
async def cmd_setvoice(ctx, *, lang: str = ""):
    """!setvoice <language> — set global TTS accent for this server. BC/MCC only."""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    if ctx.channel.id not in ALL_BC | ALL_MCC:
        await ctx.send("❌ Use `!setvoice` in the Bot Command or MCC channel."); return
    if not lang:
        cur      = _get_server_lang(ctx.guild.id)
        cur_name = VOICE_LANG_NAMES.get(cur, cur)
        langs    = " · ".join(sorted({k for k in VOICE_LANGS if k.isalpha() and len(k) > 2}))
        await ctx.send(f"🎙️ Current global accent: **{cur_name}**\n"
                       f"`!setvoice <language>` to change.\n**Available:** {langs}"); return
    code = VOICE_LANGS.get(lang.lower().strip())
    if not code:
        await ctx.send("❌ Unknown language. Use `!setvoice` with no args to see the list."); return
    _set_server_lang(ctx.guild.id, code)
    name = VOICE_LANG_NAMES.get(code, code)
    await ctx.send(f"✅ Global voice accent → **{name}**!")
    await send_mcc(ctx.guild.id, f"🎙️ Voice accent → **{name}** set by {ctx.author}")

@bot.command(name="voice")
async def cmd_voice(ctx, *, raw: str = ""):
    """!voice <subcommand> [lang_override]
    !voice news               — speak today's news
    !voice say Hello everyone — speak any text (no brackets needed)
    !voice say Hello spa      — speak in Spanish (one-time override)
    !voice summary            — speak today's full summary
    !voice all                — speak everything announced today
    !voice announcement Hi    — @here announcement + spoken
    !voice polls              — refer to polls channel
    !voice events             — speak active events
    !voice vcnews : text      — speak custom news
    Lang at end = one-time override. Use !setvoice for permanent change."""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    if ctx.channel.id not in ALL_BC | ALL_MCC:
        await ctx.send("❌ Use `!voice` commands in the Bot Command or MCC channel."); return
    if not raw:
        cur  = _get_server_lang(ctx.guild.id)
        name = VOICE_LANG_NAMES.get(cur, cur)
        await ctx.send(f"🎙️ Accent: **{name}** | `!setvoice <lang>` to change\n"
                       f"`!voice news` · `!voice say <text>` · `!voice summary` · `!voice all`\n"
                       f"`!voice announcement <text>` · `!voice polls` · `!voice events`\n"
                       f"`!voice vcnews : <text>` · Add lang code at end for one-time override"); return

    gid = ctx.guild.id
    sub, text, override_lang, noai = _parse_voice_text(raw)

    if sub == "set":
        code = VOICE_LANGS.get(text.lower().strip(), "en")
        _set_server_lang(gid, code)
        await ctx.send(f"✅ Voice → **{VOICE_LANG_NAMES.get(code,code)}** (tip: `!setvoice`)"); return

    # Always read fresh — guaranteed not to forget
    server_lang   = _get_server_lang(gid)
    speak_lang    = override_lang or server_lang
    lang_name     = VOICE_LANG_NAMES.get(speak_lang, speak_lang)
    override_note = f" *(one-time: {lang_name})*" if override_lang else ""

    vc = await _vc_connect(ctx)
    if not vc: return

    tts_flag = "🔊 TTS" if _TTS_AVAILABLE else "📝 Text only"
    await ctx.send(f"🎙️ In **{vc.channel.name}** | {tts_flag} | "
                   f"Voice: **{lang_name}**{override_note}")

    if sub in ("news", ""):
        w    = await ctx.send("⏳ Fetching news…")
        arts = await fetch_news(page_size=3); wd = await get_weather("London")
        items = []
        if wd: items.append(f"London weather: {wd['weather'][0]['description']}, {wd['main']['temp']:.0f} degrees.")
        if arts:
            for a in arts[:3]: items.append(a.get("title",""))
        else:
            items.append(await ai("Give 3 short current news headlines.",
                                  system=_groq_date_system(), max_tokens=120))
        spoken = await ai("Rewrite as friendly 3-sentence spoken broadcast. Plain text only:\n" +
                          "\n".join(items), max_tokens=200)
        nc = bot.get_channel(get_news_ch(gid))
        if nc: await nc.send(f"🎙️ **VC News — {uk_now().strftime('%d %b %Y')}**\n\n{spoken}")
        _track_announcement(gid, "news", spoken)
        await _speak(vc, spoken, lang=speak_lang)
        await w.edit(content="✅ News spoken and posted.")

    elif sub == "summary":
        anns = _today_announced.get(gid, [])
        if not anns: await ctx.send("📭 Nothing announced today yet."); return
        lines  = [f"[{a['type'].upper()}] {a['text'][:80]}" for a in anns[-10:]]
        raw    = "\n".join(lines)
        spoken = await ai(
            f"Turn this list of server announcements into a friendly spoken broadcast summary. "
            f"Natural speech, use no markdown or bullet points, just flowing sentences. Under 150 words:\n{raw}",
            max_tokens=220)
        await ctx.send(f"📢 **Today's Summary:**\n{spoken}")
        await _speak(vc, spoken, lang=speak_lang)

    elif sub == "all":
        anns = _today_announced.get(gid, [])
        if not anns: await ctx.send("📭 Nothing announced today."); return
        all_text = ". ".join(a["text"][:100] for a in anns[-15:])
        await ctx.send(f"🔊 Speaking all {len(anns)} announcement(s)…")
        await _speak(vc, f"Here is everything announced today. {all_text}", lang=speak_lang)

    elif sub == "say":
        # text = everything after 'say', trailing lang already stripped
        if not text:
            await ctx.send("Usage: `!voice say Hello everyone` or `!voice say Hello spa` for Spanish"); return
        await _speak(vc, text, lang=speak_lang)
        await ctx.send(f"🔊 **{lang_name}**: `{text[:80]}`")

    elif sub == "announcement":
        if not text: await ctx.send("Usage: `!voice announcement <text>`"); return
        nc = bot.get_channel(get_news_ch(gid))
        if nc:
            e = discord.Embed(title="📢 VC Announcement", description=text,
                color=0xe74c3c, timestamp=uk_now())
            await nc.send("@here", embed=e, allowed_mentions=discord.AllowedMentions(everyone=True))
        _track_announcement(gid, "announcement", text)
        await _speak(vc, f"Announcement! {text}", lang=speak_lang)
        await ctx.send("✅ Announced and spoken.")

    elif sub == "polls":
        msg = "Check the latest polls in the polls channel!"
        await _speak(vc, msg, lang=speak_lang); await ctx.send(f"🎙️ {msg}")

    elif sub == "events":
        guild = bot.get_guild(gid)
        evs   = list(getattr(guild, "scheduled_events", []))
        if not evs:
            await _speak(vc, "No active server events right now.", lang=speak_lang)
            await ctx.send("📅 No active events."); return
        event_list = ". ".join(e.name for e in evs[:5])
        await _speak(vc, f"Active server events: {event_list}.", lang=speak_lang)
        await ctx.send(f"📅 Spoken: {event_list}")

    elif sub == "vcnews":
        if ":" in raw: text = raw.split(":", 1)[1].strip()
        if not text: await ctx.send("Usage: `!voice vcnews : your text here`"); return
        spoken = text if noai else await ai(
            f"Polish for spoken broadcast. Plain text:\n{text}", max_tokens=200)
        nc = bot.get_channel(get_news_ch(gid))
        if nc: await nc.send(f"🎙️ {random.choice(NORMAL_OPENINGS)}\n\n{spoken}")
        _track_announcement(gid, "vcnews", spoken)
        await _speak(vc, spoken, lang=speak_lang)
        await ctx.send("✅ VC news spoken and posted.")

    else:
        await ctx.send("Unknown subcommand. Use `!voice` with no args for help.")

@bot.command(name="joinvoice")
async def cmd_joinvoice(ctx):
    """Join VC and speak today's news summary. BC/MCC only."""
    if not valid_guild(ctx.guild): return
    if ctx.channel.id not in ALL_BC | ALL_MCC:
        await ctx.send("❌ Use `!joinvoice` in the Bot Command or MCC channel."); return
    await cmd_voice.callback(ctx, raw="news")

@bot.command(name="stopvoice")
async def cmd_stopvoice(ctx):
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    if ctx.channel.id not in ALL_BC | ALL_MCC:
        await ctx.send("❌ Use `!stopvoice` in the Bot Command or MCC channel."); return
    if ctx.voice_client:
        if ctx.voice_client.is_playing(): ctx.voice_client.stop()
        await ctx.voice_client.disconnect(); await ctx.send("🔇 Left voice channel.")
    else:
        await ctx.send("❌ Not in a voice channel.")

@bot.command(name="vcstop")
async def cmd_vcstop(ctx):
    """Stop TTS without leaving VC. BC/MCC only."""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    if ctx.channel.id not in ALL_BC | ALL_MCC:
        await ctx.send("❌ Use `!vcstop` in the Bot Command or MCC channel."); return
    if ctx.voice_client and ctx.voice_client.is_playing():
        ctx.voice_client.stop(); await ctx.send("⏹️ Stopped.")
    else:
        await ctx.send("❌ Nothing playing.")
    """Parse !voice args. Returns dict with sub, override_lang, noai, text.
    Language at END of command overrides server lang for this call only.
    Text comes after ':' separator. Everything else before ':' is parsed for flags."""
    parts  = raw.strip().split()
    result = {"sub":"", "override_lang":None, "noai":False, "text":""}
    if not parts: return result
    result["sub"] = parts[0].lower()
    remaining = parts[1:]

    # Split on ':' for text
    colon_idx = None
    for i, p in enumerate(remaining):
        if p == ":":
            colon_idx = i; break
    if colon_idx is not None:
        text_parts = remaining[colon_idx+1:]
        flag_parts = remaining[:colon_idx]
    else:
        text_parts = []; flag_parts = remaining

    # Parse flags (noai, lang override)
    leftover_text = []
    i = 0
    while i < len(flag_parts):
        tok = flag_parts[i].lower()
        if tok == "noai":
            result["noai"] = True
        elif tok in VOICE_LANGS:
            result["override_lang"] = VOICE_LANGS[tok]
        elif "/" in tok:
            # e.g. ukr/eng — take first recognised lang as override
            for part in tok.split("/"):
                if part in VOICE_LANGS:
                    result["override_lang"] = VOICE_LANGS[part]; break
        else:
            leftover_text.append(flag_parts[i])
        i += 1

    # If no ':' separator, all leftover words after known flags are the text
    if colon_idx is None:
        result["text"] = " ".join(leftover_text)
    else:
        result["text"] = " ".join(text_parts)

    return result




    if sub in ("news", ""):
        w = await ctx.send("⏳ Fetching news…")
        arts = await fetch_news(page_size=3); wd = await get_weather("London")
        items = []
        if wd: items.append(f"London weather: {wd['weather'][0]['description']}, {wd['main']['temp']:.0f} degrees.")
        if arts:
            for a in arts[:3]: items.append(a.get("title",""))
        else:
            items.append(await ai("Give 3 short current news headlines.", system=_groq_date_system(), max_tokens=120))
        spoken = await ai("Rewrite as a friendly 3-sentence spoken broadcast. Plain text, no markdown:\n" + "\n".join(items), max_tokens=200)
        nc = bot.get_channel(get_news_ch(gid))
        if nc: await nc.send(f"🎙️ **VC News — {uk_now().strftime('%d %b %Y')}**\n\n{spoken}")

# ── Server rules & automatic penalty detection ─────────────────────────────────
# Rules are checked alongside content filter. Bot detects patterns and suggests penalties.
SERVER_RULES = [
    {
        "id": 1, "name": "Be Kind and Respectful",
        "keywords": {"idiot","stupid","loser","dumb","fool","moron","ugly","weirdo","retard","imbecile"},
        "penalty": -7, "label": "Rule 1 — Kindness",
        "desc": "No rudeness, racism, or bad vibes.",
    },
    {
        "id": 2, "name": "No Unprompted Mentions",
        "keywords": set(),  # detected separately via @mention pattern
        "penalty": -5, "label": "Rule 2 — Mentions",
        "desc": "Don't ping people for no reason, especially 8PM–7AM UK time.",
    },
    {
        # Rule 3 uses regex in _check_rules for age pattern; phrase keywords below
        "id": 3, "name": "Keep Personal Info Private",
        "keywords": {"my address","my postcode","my zip","i live at","i live in","my road",
                     "my street","my city is","my town is","my school is","my number is",
                     "call me at","my phone","phone number","postcode","zip code"},
        "penalty": -10, "label": "Rule 3 — Privacy",
        "desc": "Never share personal info without permission.",
    },
    {
        # Rule 4 — only clear server-item begging, NOT normal polite phrases
        "id": 4, "name": "No Begging",
        "keywords": {"give me tokens","give me role","give me robux","i want free tokens",
                     "can i have tokens","give me items","free tokens please","give me mega"},
        "penalty": -3, "label": "Rule 4 — No Begging",
        "desc": "Don't beg for roles, tokens, or items.",
    },
    {
        "id": 5, "name": "No Spamming",
        "keywords": set(),  # detected separately via message frequency
        "penalty": -4, "label": "Rule 5 — No Spam",
        "desc": "Don't spam messages, emojis, or mentions.",
    },
]

# Track message frequency for spam detection (user_id -> list of timestamps)
_msg_timestamps: dict = {}

def _check_rules(message: discord.Message) -> Optional[dict]:
    """Check message against server rules. Returns the first violated rule or None."""
    content_lower = message.content.lower()
    uid = message.author.id
    now_ts = time.time()

    # Rule 1 — Kindness (whole-word match to avoid false positives)
    rule1 = next(r for r in SERVER_RULES if r["id"] == 1)
    for kw in rule1["keywords"]:
        if re.search(rf'\b{re.escape(kw)}\b', content_lower):
            return rule1

    # Rule 3 — Privacy (phrase match + regex for age disclosure)
    rule3 = next(r for r in SERVER_RULES if r["id"] == 3)
    for kw in rule3["keywords"]:
        if kw in content_lower:
            return rule3
    # Age disclosure pattern: "i am 14 years old", "i am 9 years old" etc
    if re.search(r'\bi\s+am\s+\d{1,2}\s+years?\s+old\b', content_lower):
        return rule3

    # Rule 4 — Begging (only exact phrase matches — no normal phrases caught)
    rule4 = next(r for r in SERVER_RULES if r["id"] == 4)
    for kw in rule4["keywords"]:
        if kw in content_lower:
            return rule4

    # Rule 2 — Unprompted mentions (detect @mentions in message)
    if message.mentions and not any(w in content_lower for w in ("help","question","urgent","emergency")):
        now_uk = uk_now()
        # Extra strict 8PM–7AM UK time
        if 20 <= now_uk.hour or now_uk.hour < 7:
            return next(r for r in SERVER_RULES if r["id"] == 2)

    # Rule 5 — Spam detection: 5+ messages in 10 seconds
    _msg_timestamps.setdefault(uid, [])
    _msg_timestamps[uid] = [t for t in _msg_timestamps[uid] if now_ts - t < 10]
    _msg_timestamps[uid].append(now_ts)
    if len(_msg_timestamps[uid]) >= 5:
        return next(r for r in SERVER_RULES if r["id"] == 5)

    return None

@bot.command(name="tokens")
async def cmd_tokens(ctx):
    """Show how to earn tokens in the server."""
    if not valid_guild(ctx.guild): return
    embed = discord.Embed(
        title="💰 How to Earn Discord Tokens",
        description="Here are all the ways you can earn and lose tokens in this server!",
        color=0xf1c40f, timestamp=uk_now())
    embed.add_field(name="✅ Earning Tokens",
        value=("• Being active and friendly in chat\n"
               "• Participating in polls and events\n"
               "• Winning games and quizzes\n"
               "• Special rewards from Den\n"
               "• Birthday bonus 🎂\n"
               "• Event participation rewards"),
        inline=False)
    embed.add_field(name="❌ Losing Tokens (Rule Penalties)",
        value=("• Rule 1 (Rude/Disrespectful) → **−7 tokens**\n"
               "• Rule 2 (Bad mentions) → **−5 tokens**\n"
               "• Rule 3 (Personal info) → **−10 tokens**\n"
               "• Rule 4 (Begging) → **−3 tokens** (deal = −7 + 5-day ban)\n"
               "• Rule 5 (Spamming) → **−4 tokens**"),
        inline=False)
    embed.add_field(name="💎 Mega Tokens",
        value="Convert 50 regular tokens → 1 Mega Token with `!convert 50`",
        inline=False)
    embed.add_field(name="📋 Commands",
        value="`!balance` · `!shop` · `!leaderboard` · `!convert <amount>`",
        inline=False)
    embed.set_footer(text="ＮｅｗＮｅｗｓ™ | Stay kind, earn more! 🌟")
    await ctx.send(embed=embed)

# ── Help ───────────────────────────────────────────────────────────────────────
@bot.command(name="help")
async def cmd_help(ctx):
    """Short public help — QA, BC, MCC."""
    if not valid_guild(ctx.guild): return
    e = discord.Embed(
        title="📖 ＮｅｗＮｅｗｓ™ — Quick Help",
        description="Here's what you can do! For more detail use `!myhelp`.",
        color=0x3498db)
    e.add_field(name="💬 Info",
        value="`!ask <question>` · `!weather <city>` · `!time` · `!todaysummary`",
        inline=False)
    e.add_field(name="💰 Tokens",
        value="`!balance` · `!shop` · `!buy <n>` · `!tokens` · `!leaderboard`",
        inline=False)
    e.add_field(name="🎮 Games & Fun",
        value="`!quiz [easy|medium|hard] <topic>` · `!quizanswer 1 A 2 B 3 C` · `!game` · `!shortstory`",
        inline=False)
    e.add_field(name="🎟️ Events",
        value="`!eventshop` · `!eventbalance` · `!advent` · `!findegg` · `!trickortreat`",
        inline=False)
    e.add_field(name="📋 More",
        value="`!myhelp` (full guide) · `!myrules` · `!helpvoice` (voice commands)",
        inline=False)
    e.set_footer(text="ＮｅｗＮｅｗｓ™ | Ukraine 🇺🇦 & England 🇬🇧 | Built by Den")
    await ctx.send(embed=e)

@bot.command(name="myhelp")
async def cmd_myhelp(ctx):
    """Full public help — QA, BC, MCC."""
    if not valid_guild(ctx.guild): return
    cur      = _get_server_lang(ctx.guild.id)
    cur_name = VOICE_LANG_NAMES.get(cur, cur)
    e = discord.Embed(
        title="📖 ＮｅｗＮｅｗｓ™ — Full Member Guide",
        description="Everything you can use as a member of this server.",
        color=0x3498db)
    e.add_field(name="💬 Chat & Info",
        value=("`!ask <question>` — ask the bot anything, it replies to you.\n"
               "`!weather <city>` — live weather e.g. `!weather London`.\n"
               "`!time` — current UK time, season, and quiet hours status.\n"
               "`!todaysummary` — everything announced today in one embed."),
        inline=False)
    e.add_field(name="💰 Tokens & Shop",
        value=("`!balance [@user]` · `!shop` · `!buy <n>` · `!convert <amount>` · `!paycredit <amt>`\n"
               "`!leaderboard` · `!tokens` (how to earn/lose) · `!myrules` (rule penalties)"),
        inline=False)
    e.add_field(name="🎮 Fun & Games",
        value=("`!quiz [easy|medium|hard] <topic>` — answers hidden, you guess!\n"
               "`!quizanswer 1 A 2 B 3 C` — answer all 3 at once or one at a time.\n"
               "`!game <idea>` · `!gameanswer <answer>` · `!shortstory <topic>`"),
        inline=False)
    e.add_field(name="🎟️ Events",
        value=("`!eventshop` · `!eventbalance [@user]` · `!eventleaderboard` · `!convertevent <amt>`\n"
               "`!advent` (Christmas) · `!findegg` (Easter) · `!trickortreat` (Halloween)\n"
               "`!challenge @user` (Game Night) · `!submitsong` (Music event)"),
        inline=False)
    e.add_field(name="🧠 Learning",
        value="`!learnaboutus <fact>` — tell the bot something about yourself, goes to admin review.",
        inline=False)
    e.add_field(name="🎙️ Voice & TTS",
        value=(f"`!joinvoice` · `!voice news` · `!voice say Hello` · `!voice summary` · `!voice all`\n"
               f"Current accent: **{cur_name}** — use `!helpvoice` for the full voice guide."),
        inline=False)
    e.add_field(name="📋 Useful",
        value="`!myrules` · `!time` · `!stats` · `!help` (short version)",
        inline=False)
    e.set_footer(text="ＮｅｗＮｅｗｓ™ | Ukraine 🇺🇦 & England 🇬🇧 | Built by Den")
    await ctx.send(embed=e)

@bot.command(name="helpvoice")
async def cmd_helpvoice(ctx):
    """Voice command guide — QA, BC, MCC."""
    if not valid_guild(ctx.guild): return
    cur      = _get_server_lang(ctx.guild.id)
    cur_name = VOICE_LANG_NAMES.get(cur, cur)
    e = discord.Embed(
        title="🎙️ ＮｅｗＮｅｗｓ™ — Voice Guide",
        description=(f"TTS speaks in **{cur_name}** by default.\n"
                     f"Admins change global accent with `!setvoice <language>`.\n"
                     f"One-time override: add lang code at end of any command."),
        color=0x8e44ad)
    e.add_field(name="🔊 Basic Commands",
        value=("`!joinvoice` — join VC and speak today's news\n"
               "`!voice news` — same as above\n"
               "`!voice say Hello everyone` — speak any text\n"
               "`!voice say Hello spa` — speak in Spanish just this once\n"
               "`!stopvoice` — leave the voice channel\n"
               "`!vcstop` — stop speaking without leaving"),
        inline=False)
    e.add_field(name="📰 Content Commands",
        value=("`!voice summary` — speak today's summary\n"
               "`!voice all` — speak everything announced today\n"
               "`!voice announcement <text>` — @here announcement + spoken\n"
               "`!voice vcnews : <text>` — speak custom news and post it\n"
               "`!voice polls` — refer to polls channel\n"
               "`!voice events` — speak active server events"),
        inline=False)
    e.add_field(name="🌍 Language / Accent",
        value=("`!setvoice <language>` — set global accent (admin)\n"
               "`!setvoice english` — reset to default\n"
               "One-time: `!voice say Hello ukr` speaks in Ukrainian just this once"),
        inline=False)
    langs = " · ".join(sorted({k for k in VOICE_LANGS if k.isalpha() and len(k) > 3}))
    e.add_field(name="🗣️ Available Languages",
        value=langs, inline=False)
    e.set_footer(text=f"Current accent: {cur_name} | ＮｅｗＮｅｗｓ™")
    await ctx.send(embed=e)

@bot.command(name="helpbc")
async def cmd_helpbc(ctx):
    """Full admin/Den Team command reference — BC and MCC only."""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins/Den Team only."); return
    cur      = _get_server_lang(ctx.guild.id)
    cur_name = VOICE_LANG_NAMES.get(cur, cur)
    e1 = discord.Embed(title="📋 Admin Reference (1/3) — News & Openings", color=0x2c3e50)
    e1.add_field(name="📰 News Commands",
        value=("**!news** [tiny/small/sm/mid/mb/big/huge] [opening] [NoAI] [lang] : text\n"
               "Opening codes: `nor` `mid` `eme` `sir` `rand` `airan` or any game name/code\n"
               "Game names work in full: `doors` `minecraft` `grow a garden` `forsaken` etc.\n"
               "**!shortnews** · **!newsr** · **!newsrb** · **!newsma** · **!newsre** · **!realnews**\n"
               "**!summary** [length] [opening] [lang] [NoAI] : text — post update/summary to news channel\n"
               "**!announcement** [ai] : text · **!realtimenews** [stop|mins] · **!todaysummary**\n"
               "**!countdown** Title | Desc | DD/MM/YYYY HH:MM [interval_mins]\n"
               "BC → pending MCC approval. MCC → posts directly.\n"
               "`NoAI` = use your text as-is, AI mirrors emoji style of your input."),
        inline=False)
    e1.add_field(name="🎲 Openings",
        value=("**!rand** [context] — AI picks best from all openings\n"
               "**!rand1** normal · **!rand2** middle(@here) · **!rand3** emergency · **!rand4** siren\n"
               "**!airan** [ctx] — AI generates brand new opening · **!airan1–4** style-locked versions\n"
               "All rand/airan: AI picks intelligently, mirrors emoji style of your context."),
        inline=False)
    e1.add_field(name="🧠 Learning",
        value=("**!learn** [qa/news/all/vc:] fact · **!learntalk** text · **!learnaboutus** text\n"
               "**!whatuknow** [remove <ID> | pending]"),
        inline=False)
    e1.add_field(name="✅ Approvals",
        value=("**!accept <ID>** — approve submission OR accept mod penalty (user warned)\n"
               "**!reject <ID> [reason]** — deny submission OR dismiss mod flag (user told all good)\n"
               "**!edit <ID> <text>** — edit pending item before posting"),
        inline=False)
    await ctx.send(embed=e1)

    e2 = discord.Embed(title="📋 Admin Reference (2/3) — Economy, Mod & Events", color=0x2c3e50)
    e2.add_field(name="💰 Economy",
        value=("**!givegift @user <amt>** · **!credit @user <amt>** · **!leaderboard**\n"
               "**!addnegative / !removenegative @user [amt]**\n"
               "**!addmeganegative / !removemeganegative @user [amt]**\n"
               "**!seerecommendations** · **!giveeventtokens @user <amt>** · **!convertevent <amt>**"),
        inline=False)
    e2.add_field(name="🗳️ Polls & Letters",
        value=("**!poll** Q | A | B [|C..F] · **!letter** [ai] [@user] text\n"
               "**!letterpoll** [ai :] Q | A | B [|..F] — private poll, votes → MCC"),
        inline=False)
    e2.add_field(name="🛡️ Moderation",
        value=("ALL rule breaks → MCC always, any time, any channel.\n"
               "QA only: warns user publicly. Other channels: silent MCC log.\n"
               "Quiet hours (10pm–8am): MCC still logs with 🌙 note.\n"
               "**!checkdidbad [@user]** · **!stopmoderation** · **!gomoderation**"),
        inline=False)
    e2.add_field(name="🎭 Events & Mood",
        value=("**!setmood <keyword>** · **!setevent <keyword>** · **!endevent**\n"
               "**!addeventitem** Name|Price|Desc · **!helpevent** — full keyword list"),
        inline=False)
    e2.add_field(name="📌 Utility",
        value=("**!pin <msg>** · **!remind @user <10m/2h/1d> <msg>** · **!birthday @user DD/MM**\n"
               "**!stats** · **!time** · **!todaysummary** · **!checkautonews**"),
        inline=False)
    await ctx.send(embed=e2)

    e3 = discord.Embed(title="📋 Admin Reference (3/3) — Voice & Control", color=0x2c3e50)
    e3.add_field(name="🎙️ Voice & TTS",
        value=(f"Current accent: **{cur_name}** · **!setvoice <language>** to change globally\n"
               f"**!joinvoice** · **!voice news/summary/all/say/announcement/vcnews/polls/events**\n"
               f"**!stopvoice** · **!vcstop** · **!helpvoice** — full voice guide (public)\n"
               f"One-time lang override: add lang code at end e.g. `!voice say Hello spa`\n"
               f"Languages: english · ukrainian · spanish · german · arabic · urdu · french\n"
               f"hindi · polish · japanese · turkish · portuguese · italian · russian · dutch · korean\n"
               f"⚠️ Needs: `py -3.11 -m pip install 'discord.py[voice]' gTTS` + FFmpeg in PATH"),
        inline=False)
    e3.add_field(name="🛑 Control",
        value="**!stop** · **!goagain** · **!stopautonews** · **!checkautonews** · **!restartalldata**",
        inline=False)
    e3.set_footer(text="Den Team & Admins | ＮｅｗＮｅｗｓ™")
    await ctx.send(embed=e3)

@bot.command(name="myrules")
async def cmd_myrules(ctx):
    """Show server rules in the channel. Use !myrules dm to also send to DMs."""
    if not valid_guild(ctx.guild): return
    embed = discord.Embed(title="🌐 Server Rules — Den's Server",
        description="Please read carefully! 💖",
        color=0x3498db, timestamp=uk_now())
    embed.add_field(name="💖 Rule 1 — Be Kind & Respectful",
        value="Be nice to everyone. No rudeness or bad vibes.\nTell Den or Gio if upset — no drama!\n🔻 **−7 tokens**", inline=False)
    embed.add_field(name="🔔 Rule 2 — No Unprompted Mentions",
        value="Don't ping people unnecessarily, especially **8PM–7AM UK time**.\n🔻 **−5 tokens**", inline=False)
    embed.add_field(name="🔒 Rule 3 — Keep Personal Info Private",
        value="Never share personal info without Den's permission.\n🔻 **−10 tokens**", inline=False)
    embed.add_field(name="🙅 Rule 4 — No Begging",
        value="Ask politely once — no repeated begging for roles/gifts.\n💬 Begging = **−3t** | Secret deal = **−7t + 5-day ban**", inline=False)
    embed.add_field(name="💬 Rule 5 — No Spamming",
        value="Don't spam messages, emojis or mentions.\n🔻 **−4 tokens**", inline=False)
    embed.set_footer(text="Use !tokens to see how to earn tokens | ＮｅｗＮｅｗｓ™")
    await ctx.send(embed=embed)

@bot.command(name="time")
async def cmd_time(ctx):
    """UK time with accurate BST detection. Works anywhere."""
    if not valid_guild(ctx.guild): return
    now_utc = datetime.now(timezone.utc)

    def last_sunday(year: int, month: int) -> int:
        """Return the day number of the last Sunday in a given month."""
        import calendar
        last_day = calendar.monthrange(year, month)[1]
        for d in range(last_day, last_day - 7, -1):
            if datetime(year, month, d).weekday() == 6:  # 6 = Sunday
                return d
        return last_day

    y, m, d, h = now_utc.year, now_utc.month, now_utc.day, now_utc.hour
    bst_start = last_sunday(y, 3)   # last Sunday in March at 01:00 UTC
    bst_end   = last_sunday(y, 10)  # last Sunday in October at 01:00 UTC

    if m < 3 or m > 10:
        is_bst = False
    elif m == 3:
        is_bst = (d > bst_start) or (d == bst_start and h >= 1)
    elif m == 10:
        is_bst = (d < bst_end) or (d == bst_end and h < 1)
    else:
        is_bst = True  # April–September always BST

    now    = now_utc + timedelta(hours=1 if is_bst else 0)
    tz_lbl = "BST (UTC+1)" if is_bst else "GMT (UTC+0)"
    day_names   = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]
    month_names = ["","January","February","March","April","May","June",
                   "July","August","September","October","November","December"]
    hour12 = now.hour % 12 or 12
    ampm   = "AM" if now.hour < 12 else "PM"
    mn     = now.month
    season = "❄️ Winter" if mn in (12,1,2) else "🌸 Spring" if mn in (3,4,5) else "☀️ Summer" if mn in (6,7,8) else "🍂 Autumn"
    quiet  = "🌙 Quiet hours (8PM–7AM) — avoid pinging!" if (now.hour >= 20 or now.hour < 7) else "✅ Active hours"
    embed  = discord.Embed(
        title="🕐 ＮｅｗＮｅｗｓ™ Clock",
        description=f"**{day_names[now.weekday()]}, {now.day} {month_names[now.month]} {now.year}**",
        color=0x3498db, timestamp=now_utc)
    embed.add_field(name="🇬🇧 UK Time", value=f"**{hour12:02d}:{now.minute:02d}:{now.second:02d} {ampm}** {tz_lbl}", inline=True)
    embed.add_field(name="🌍 UTC",       value=f"{now_utc.strftime('%H:%M')} UTC", inline=True)
    embed.add_field(name="🗓️ Season",    value=season, inline=True)
    embed.add_field(name="📅 Week",      value=f"Week {now.isocalendar()[1]}", inline=True)
    embed.add_field(name="🔔 Status",    value=quiet, inline=False)
    embed.set_footer(text="ＮｅｗＮｅｗｓ™ | Always UK time")
    await ctx.send(embed=embed)

@bot.command(name="summary")
async def cmd_summary(ctx, *, raw: str = ""):
    """Post a summary/update to news channel — works exactly like !news but labelled as a summary.
    BC/MCC only. BC → MCC approval first. MCC → posts directly.
    Usage: !summary [length] [opening] [lang] [NoAI] : <your update text>
    Examples:
      !summary ukr/eng small rand : New update dropped — here are the patch notes...
      !summary 2nor eng : Grow a Garden just got a huge seasonal event!
      !summary NoAI nor : My own text exactly as written."""
    if not valid_guild(ctx.guild) or BOT_PAUSED: return
    if ctx.channel.id not in ALL_BC | ALL_MCC:
        await ctx.send("❌ Use `!summary` in the Bot Command or MCC channel."); return
    if not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not raw:
        await ctx.send(
            "Usage: `!summary [length] [opening] [lang] [NoAI] : <text>`\n"
            "Example: `!summary small rand ukr/eng : New update — patch notes here...`"); return

    # Extract NoAI flag
    noai      = "noai" in raw.lower()
    raw_clean = re.sub(r'(?i)\bnoai\b', '', raw).strip()
    args      = parse_news_args(raw_clean)

    if not args["text"]:
        await ctx.send("❌ Please provide text after the colon. Example: `!summary small rand : your text here`"); return

    gid = ctx.guild.id

    # Pick opening
    opening_text, mention = pick_opening(args["opening_code"])
    if not opening_text:
        opening_text, mention = await generate_airan(args["opening_code"], args["text"])

    # Mention string
    mention_str = ""
    if mention == "@everyone": mention_str = "@everyone\n"
    elif mention == "@here":   mention_str = "@here\n"

    # Build body
    if noai:
        body    = args["text"]
        mention_str = ""  # NoAI disables mass mentions
    else:
        mem  = get_memory_context(gid, scope="news")
        user_text = args["text"]
        has_emoji = any(ord(c) > 127 for c in user_text)
        emoji_instruction = ("Match the emoji style of the original text — if the original has no emojis do not add them."
                             if user_text else "Add relevant emojis.")
        body = await ai(
            f"Write a clear update/summary post based on: {user_text}",
            system=(f"You are ＮｅｗＮｅｗｓ™ news bot. Polish the text, be factual. "
                    f"{emoji_instruction} Keep the same tone. {mem}"),
            max_tokens=LENGTH_TOKENS[args["length"]])

    # Build multi-lang output
    parts = [f"**{LANG_NAMES['eng']}:**\n{opening_text}\n\n{body}"]
    for lang in args["langs"]:
        if lang == "eng": continue
        o_loc = await translate_text(opening_text, lang)
        b_loc = await translate_text(body, lang)
        parts.append(f"**{LANG_NAMES[lang]}:**\n{o_loc}\n\n{b_loc}")
    full_text = mention_str + "\n\n---\n\n".join(parts)

    nc = bot.get_channel(get_news_ch(gid))
    if not nc:
        await ctx.send("❌ News channel not found."); return

    am = discord.AllowedMentions(everyone=(mention_str != ""))
    _track_announcement(gid, "summary", f"{opening_text[:60]} — {body[:80]}")

    if ctx.channel.id in ALL_MCC:
        # MCC → post directly to news channel
        for chunk in [full_text[i:i+1990] for i in range(0, len(full_text), 1990)]:
            await nc.send(chunk, allowed_mentions=am)
        noai_note = " `NoAI`" if noai else ""
        await ctx.send(f"✅ Summary posted to news! `{args['length']}` | `{', '.join(args['langs'])}`{noai_note}")
    else:
        # BC → send to MCC for approval
        pid = pending_add({"type":"news","opening_text":opening_text,"body":body,
                            "mention":mention,"langs":args["langs"],"guild_id":gid,
                            "user_id":ctx.author.id,"user_name":str(ctx.author),
                            "noai":noai,"preview":(opening_text+"\n\n"+body)[:500]})
        await send_mcc(gid, embed=discord.Embed(title="📋 Summary Pending",
            description=(f"**From:** {ctx.author}\n**Length:** {args['length']}"
                         f"{' | **NoAI**' if noai else ''}\n\n"
                         f"{(opening_text+chr(10)*2+body)[:400]}\n\n"
                         f"📋 ID `{pid}` — `!accept {pid}` / `!reject {pid}` / `!edit {pid} <text>`"),
            color=0xe67e22, timestamp=uk_now()))
        await ctx.send(f"📋 Summary sent to MCC for approval. ID: `{pid}`")

@bot.command(name="todaysummary")
async def cmd_todaysummary(ctx):
    """AI summary of today's announcements — QA/BC/MCC."""
    if not valid_guild(ctx.guild): return
    gid  = ctx.guild.id
    anns = _today_announced.get(gid, [])
    if not anns: await ctx.send("📭 Nothing announced today yet."); return
    by_type: dict = {}
    for a in anns: by_type.setdefault(a["type"],[]).append(a["text"][:80])
    icons   = {"news":"📰","announcement":"📢","vcnews":"🎙️","poll":"🗳️","event":"📅"}
    raw_lines = [f"{t.upper()}: " + " | ".join(tx[-3:]) for t, tx in by_type.items()]
    polished = await ai(
        f"Write a short friendly summary of today's server announcements. Use emojis. Under 200 words:\n" +
        "\n".join(raw_lines), max_tokens=250)
    embed = discord.Embed(
        title=f"📋 Today's Activity — {uk_now().strftime('%d %b %Y')}",
        description=polished, color=0x3498db, timestamp=uk_now())
    for atype, texts in by_type.items():
        embed.add_field(name=f"{icons.get(atype,'📌')} {atype.upper()} ({len(texts)})",
            value="\n".join(f"• {t}" for t in texts[-5:]), inline=False)
    embed.set_footer(text="!voice summary to hear it | ＮｅｗＮｅｗｓ™")
    await ctx.send(embed=embed)

@bot.command(name="convertevent")
async def cmd_convertevent(ctx, amount: str = "2"):
    """Convert event tokens → normal tokens (2:1). !convertevent 10"""
    if not valid_guild(ctx.guild): return
    d = _eread()
    if not d.get("event"): await ctx.send("❌ No active event right now."); return
    if not amount.isdigit(): await ctx.send("Usage: `!convertevent <amount>` e.g. `!convertevent 10`"); return
    amt = int(amount)
    if amt < 2: await ctx.send("❌ Minimum 2 event tokens."); return
    bal = get_event_tokens(ctx.author.id)
    if bal < amt: await ctx.send(f"❌ Not enough. You have **{bal}** 🎟️, need **{amt}**."); return
    normal = amt // 2; leftover = amt % 2
    add_event_tokens(ctx.author.id, -(amt - leftover))
    add_tokens(ctx.author.id, ctx.guild.id, normal)
    await ctx.send(f"🔄 **{amt - leftover}** 🎟️ → **{normal}** 💰 tokens!\n"
                   f"Event tokens left: **{get_event_tokens(ctx.author.id)}** 🎟️")

# ── Reminder system ────────────────────────────────────────────────────────────
REMINDER_FILE = DATA / "reminders.json"
_ensure(REMINDER_FILE, {"reminders": []})

@bot.command(name="remind")
async def cmd_remind(ctx, member: discord.Member = None, delay: str = "", *, message: str = ""):
    """!remind @user <time> <message>
    Time format: 10m (minutes), 2h (hours), 1d (day)
    e.g. !remind @Den 30m Check the shop!"""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    if not member or not delay or not message:
        await ctx.send("Usage: `!remind @user <time> <message>`\nTime: `10m` `2h` `1d`"); return
    # Parse delay
    units = {"m": 60, "h": 3600, "d": 86400}
    unit  = delay[-1].lower() if delay[-1].lower() in units else None
    if not unit or not delay[:-1].isdigit():
        await ctx.send("❌ Invalid time. Use `10m`, `2h`, `1d`."); return
    seconds    = int(delay[:-1]) * units[unit]
    remind_at  = uk_now().timestamp() + seconds
    remind_id  = make_id()
    d = _read(REMINDER_FILE)
    d.setdefault("reminders", []).append({
        "id": remind_id, "user_id": member.id, "user_name": str(member),
        "message": message, "remind_at": remind_at,
        "channel_id": ctx.channel.id, "guild_id": ctx.guild.id,
        "set_by": str(ctx.author)
    })
    _write(REMINDER_FILE, d)
    readable = f"{delay[:-1]} {'minute(s)' if unit=='m' else 'hour(s)' if unit=='h' else 'day(s)'}"
    await ctx.send(f"⏰ Reminder set! {member.mention} will be reminded in **{readable}**. ID: `{remind_id}`")

@tasks.loop(seconds=30)
async def reminder_check():
    now = uk_now().timestamp()
    d   = _read(REMINDER_FILE)
    due = [r for r in d.get("reminders", []) if r["remind_at"] <= now]
    if not due: return
    keep = [r for r in d.get("reminders", []) if r["remind_at"] > now]
    d["reminders"] = keep; _write(REMINDER_FILE, d)
    for r in due:
        ch = bot.get_channel(r.get("channel_id"))
        if ch:
            try:
                await ch.send(f"⏰ Reminder for <@{r['user_id']}>!\n"
                              f"📝 **{r['message']}**\n"
                              f"*Set by {r['set_by']}*")
            except Exception as e:
                log.error("Reminder send failed: %s", e)

# ── Birthday system ────────────────────────────────────────────────────────────
BIRTHDAY_FILE = DATA / "birthdays.json"
_ensure(BIRTHDAY_FILE, {"birthdays": {}})

@bot.command(name="birthday")
async def cmd_birthday(ctx, member: discord.Member = None, *, date: str = ""):
    """!birthday @user DD/MM — register birthday for auto bonus tokens.
    !birthday list — show all registered birthdays."""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    if not member:
        # List mode
        d     = _read(BIRTHDAY_FILE)
        bdays = d.get("birthdays", {})
        if not bdays: await ctx.send("No birthdays registered yet!"); return
        lines = []
        for uid, bday in bdays.items():
            m = ctx.guild.get_member(int(uid))
            name = m.display_name if m else f"User {uid}"
            lines.append(f"• **{name}** — {bday}")
        await ctx.send("🎂 **Registered Birthdays:**\n" + "\n".join(lines)); return
    if not date: await ctx.send("Usage: `!birthday @user DD/MM`"); return
    # Validate date
    try:
        parts = date.strip().split("/")
        day, month = int(parts[0]), int(parts[1])
        if not (1 <= day <= 31 and 1 <= month <= 12):
            raise ValueError
    except Exception:
        await ctx.send("❌ Invalid date. Use `DD/MM` e.g. `25/12`"); return
    d = _read(BIRTHDAY_FILE)
    d.setdefault("birthdays", {})[str(member.id)] = f"{day:02d}/{month:02d}"
    _write(BIRTHDAY_FILE, d)
    await ctx.send(f"🎂 Birthday registered for {member.mention}: **{day:02d}/{month:02d}**!")

@tasks.loop(hours=24)
async def birthday_check():
    """Check birthdays daily at midnight and give bonus tokens."""
    now = uk_now()
    if now.hour != 0: return
    d     = _read(BIRTHDAY_FILE)
    bdays = d.get("birthdays", {})
    today = f"{now.day:02d}/{now.month:02d}"
    for gid in (SERVER_ID, SERVER2_ID):
        guild = bot.get_guild(gid)
        if not guild: continue
        for uid, bday in bdays.items():
            if bday != today: continue
            member = guild.get_member(int(uid))
            if not member: continue
            add_tokens(int(uid), gid, 50)
            nc = bot.get_channel(get_news_ch(gid))
            if nc:
                await nc.send(f"🎂 **Happy Birthday {member.mention}!** 🎉\n"
                              f"You've been gifted **50 tokens** as a birthday bonus! 🎁")
            await send_mcc(gid, f"🎂 Birthday tokens sent to {member} (+50 tokens)")

# ── Stats ──────────────────────────────────────────────────────────────────────
@bot.command(name="stats")
async def cmd_stats(ctx):
    """Show server activity stats."""
    if not valid_guild(ctx.guild): return
    gid   = ctx.guild.id
    facts = learn_list(gid)
    pend  = pending_get_all()
    users = _read(_tpath(gid)).get("users", {})
    mdata = _read(MOD_FILE); off = mdata.get("offenders", {})
    letters = _read(_sf("letters", gid)).get("letters", [])
    total_tokens = sum(u.get("tokens", 0) for u in users.values())
    total_mega   = sum(u.get("mega_tokens", 0) for u in users.values())
    d_ev = _eread(); event = d_ev.get("event")
    event_tokens_total = sum(d_ev.get("event_tokens", {}).values())
    embed = discord.Embed(
        title=f"📊 Server Stats — {ctx.guild.name}",
        color=0x3498db, timestamp=uk_now())
    embed.add_field(name="👥 Members",       value=str(ctx.guild.member_count), inline=True)
    embed.add_field(name="🧠 Facts Stored",  value=str(len(facts)),             inline=True)
    embed.add_field(name="📋 Pending",        value=str(len(pend)),              inline=True)
    embed.add_field(name="💰 Total Tokens",  value=f"{total_tokens:,}",         inline=True)
    embed.add_field(name="💎 Total Mega",    value=f"{total_mega:,}",           inline=True)
    embed.add_field(name="👤 Economy Users", value=str(len(users)),             inline=True)
    embed.add_field(name="🛡️ Offenders",    value=str(len(off)),               inline=True)
    embed.add_field(name="📜 Letters Sent",  value=str(len(letters)),           inline=True)
    embed.add_field(name="🎟️ Event Tokens", value=f"{event_tokens_total:,} ({'active' if event else 'no event'})", inline=True)
    embed.set_footer(text="ＮｅｗＮｅｗｓ™ Stats")
    await ctx.send(embed=embed)

# ── Pin ────────────────────────────────────────────────────────────────────────
@bot.command(name="pin")
async def cmd_pin(ctx, *, message: str = ""):
    """!pin <message> — pin important news/message to rules channel."""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    if not message: await ctx.send("Usage: `!pin <important message>`"); return
    rc = bot.get_channel(get_rules_ch(ctx.guild.id))
    if not rc: await ctx.send("❌ Rules channel not found."); return
    embed = discord.Embed(
        title="📌 Pinned Notice",
        description=message, color=0xe74c3c, timestamp=uk_now())
    embed.set_footer(text=f"Pinned by {ctx.author.display_name} | ＮｅｗＮｅｗｓ™")
    sent = await rc.send(embed=embed)
    try:
        await sent.pin()
        await ctx.send(f"📌 Pinned to rules channel!")
    except discord.Forbidden:
        await ctx.send(f"📌 Posted to rules channel (no permission to pin — give bot Manage Messages).")
    await send_mcc(ctx.guild.id, f"📌 Message pinned by {ctx.author}: `{message[:80]}`")

# ── Countdown system ───────────────────────────────────────────────────────────
COUNTDOWN_FILE = DATA / "countdown.json"
_ensure(COUNTDOWN_FILE, {})

def _parse_countdown_dt(date_str: str, time_str: str) -> Optional[datetime]:
    """Parse DD/MM/YYYY HH:MM (UK local time) into UTC datetime."""
    try:
        parts = date_str.split("/")
        day, month, year = int(parts[0]), int(parts[1]), int(parts[2])
        h, m = map(int, time_str.split(":"))
        # Determine if that date is in BST or GMT and convert to UTC
        probe   = datetime(year, month, day, h, m, tzinfo=timezone.utc)
        offset  = timedelta(hours=1 if _is_bst(probe) else 0)
        return probe - offset
    except Exception:
        return None

@bot.command(name="countdown")
async def cmd_countdown(ctx, *, raw: str = ""):
    """!countdown <title> | <description> | <DD/MM/YYYY> <HH:MM> [interval_mins]
    !countdown stop — cancel active countdown.
    e.g. !countdown Server Update | Big patch coming! | 25/12/2026 20:00
    Optional: add interval in minutes at end (default 60): 25/12/2026 20:00 30"""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    gid = ctx.guild.id
    if raw.strip().lower() == "stop":
        d = _read(COUNTDOWN_FILE)
        if str(gid) in d:
            del d[str(gid)]; _write(COUNTDOWN_FILE, d)
            await ctx.send("⏹️ Countdown stopped.")
        else:
            await ctx.send("❌ No active countdown.")
        return
    # Parse with | separator for title | description | date time [interval]
    if "|" in raw:
        parts_pipe = [p.strip() for p in raw.split("|")]
        title       = parts_pipe[0]
        description = parts_pipe[1] if len(parts_pipe) > 1 else ""
        datetime_part = parts_pipe[2] if len(parts_pipe) > 2 else ""
    else:
        # Fallback: last 2 tokens are date + time
        parts = raw.strip().split()
        title = " ".join(parts[:-2]); description = ""; datetime_part = " ".join(parts[-2:])
    # Parse date/time and optional interval
    dt_tokens = datetime_part.strip().split()
    interval_mins = 60
    if len(dt_tokens) >= 3 and dt_tokens[-1].isdigit():
        interval_mins = max(5, int(dt_tokens[-1]))
        dt_tokens = dt_tokens[:-1]
    date_str = dt_tokens[0] if dt_tokens else ""
    time_str = dt_tokens[1] if len(dt_tokens) > 1 else "00:00"
    target_dt = _parse_countdown_dt(date_str, time_str)
    if not target_dt:
        await ctx.send("❌ Invalid date/time. Use `DD/MM/YYYY HH:MM`\n"
                       "Full format: `!countdown Title | Description | DD/MM/YYYY HH:MM [interval_mins]`"); return
    if target_dt <= uk_now():
        await ctx.send("❌ That date is in the past!"); return
    nc = bot.get_channel(get_news_ch(gid))
    if not nc: await ctx.send("❌ News channel not found."); return
    diff    = target_dt - uk_now()
    days    = diff.days; hours = diff.seconds // 3600; minutes = (diff.seconds % 3600) // 60
    mood    = get_mood(gid)
    embed = discord.Embed(
        title=f"⏳ COUNTDOWN: {title}",
        description=(f"{description}\n\n" if description else "") +
                    f"📅 **{days} days, {hours} hours, {minutes} minutes** remaining\n"
                    f"🎯 Target: **{date_str} at {time_str} UK time**\n"
                    f"{mood['emoji']} Updates every **{interval_mins} minute(s)**",
        color=mood["color"], timestamp=uk_now())
    embed.set_footer(text="ＮｅｗＮｅｗｓ™ Countdown | !countdown stop to cancel")
    msg = await nc.send(embed=embed)
    d = _read(COUNTDOWN_FILE)
    d[str(gid)] = {
        "title": title, "description": description,
        "target": target_dt.isoformat(), "channel_id": nc.id, "message_id": msg.id,
        "date_str": date_str, "time_str": time_str, "interval_mins": interval_mins
    }
    _write(COUNTDOWN_FILE, d)
    await ctx.send(f"⏳ Countdown started! **{title}** → {date_str} {time_str} | Updates every {interval_mins}min")


@tasks.loop(minutes=1)
async def countdown_task():
    """Check every minute, update based on each countdown's interval_mins."""
    d = _read(COUNTDOWN_FILE)
    if not d: return
    now = uk_now(); to_delete = []
    for gid_str, data in list(d.items()):
        try:
            interval = data.get("interval_mins", 60)
            last_upd = data.get("last_updated")
            if last_upd:
                elapsed = (now - datetime.fromisoformat(last_upd)).total_seconds() / 60
                if elapsed < interval: continue
            target = datetime.fromisoformat(data["target"])
            nc = bot.get_channel(data["channel_id"])
            if not nc: continue
            diff = target - now
            mood = MOOD_DATA.get(_eread().get("mood","normal"), MOOD_DATA["normal"])
            if diff.total_seconds() <= 0:
                try:
                    msg = await nc.fetch_message(data["message_id"])
                    done = discord.Embed(
                        title=f"🎉 {data['title']} — IT'S TIME!",
                        description=(f"{data.get('description','')}\n\n" if data.get("description") else "") +
                                    "The countdown has reached zero! 🎊",
                        color=0x2ecc71, timestamp=now)
                    done.set_footer(text="ＮｅｗＮｅｗｓ™")
                    await msg.edit(embed=done)
                except Exception: pass
                await nc.send(f"@here 🎉 **{data['title']}** is happening NOW! 🎊",
                              allowed_mentions=discord.AllowedMentions(everyone=True))
                to_delete.append(gid_str); continue
            days = diff.days; s = diff.seconds
            hrs  = s // 3600; mins = (s % 3600) // 60
            desc = (f"{data.get('description','')}\n\n" if data.get("description") else "")
            embed = discord.Embed(
                title=f"⏳ COUNTDOWN: {data['title']}",
                description=(desc +
                             f"📅 **{days}d {hrs}h {mins}m** remaining\n"
                             f"🎯 Target: **{data['date_str']} at {data['time_str']} UK time**\n"
                             f"{mood['emoji']} Updates every **{interval}** minute(s)"),
                color=mood["color"], timestamp=now)
            embed.set_footer(text="ＮｅｗＮｅｗｓ™ | !countdown stop to cancel")
            try:
                msg = await nc.fetch_message(data["message_id"])
                await msg.edit(embed=embed)
            except Exception: pass
            data["last_updated"] = now.isoformat()
            d[gid_str] = data
        except Exception as e:
            log.error("countdown_task: %s", e)
    for k in to_delete: del d[k]
    _write(COUNTDOWN_FILE, d)

# ── Real-time news ─────────────────────────────────────────────────────────────
REALTIMENEWS_FILE = DATA / "realtimenews.json"
_ensure(REALTIMENEWS_FILE, {})

_RT_VIBES = ["🔴 LIVE","📡 Transmitting","⚡ Breaking","🌍 Worldwide",
             "🗞️ Fresh Off The Press","🎙️ On Air","📺 Live Coverage","🚨 Alert"]
_rt_vibe_idx: dict = {}

def _build_realtimenews_embed(arts: list, wd: Optional[dict], gid: int = 0) -> discord.Embed:
    now   = uk_now()
    ev_d  = _eread()
    mood  = MOOD_DATA.get(ev_d.get("mood","normal"), MOOD_DATA["normal"])
    idx   = _rt_vibe_idx.get(gid, 0)
    vibe  = _RT_VIBES[idx % len(_RT_VIBES)]
    _rt_vibe_idx[gid] = idx + 1
    embed = discord.Embed(
        title=f"{mood['emoji']} {vibe} | ＮｅｗＮｅｗｓ™ Live Feed",
        description=(f"*{now.strftime('%d %b %Y — %H:%M')} UK* | Mood: **{mood['label']}**\n"
                     f"━━━━━━━━━━━━━━━━━━━━━━━"),
        color=mood["color"], timestamp=now)
    if wd:
        embed.add_field(name="🌦️ London Weather", value=fmt_weather(wd), inline=False)
    if arts:
        headlines = "\n".join(f"• {(a.get('title') or '')[:70]}" for a in arts[:4])
        embed.add_field(name="📰 Latest Headlines", value=headlines or "Nothing yet.", inline=False)
    else:
        embed.add_field(name="📰 Headlines", value="No fresh headlines right now.", inline=False)
    # Today's announced summary by type
    anns = _today_announced.get(gid, [])
    by_type: dict = {}
    for a in anns: by_type.setdefault(a["type"],[]).append(a["text"][:60])
    icons = {"news":"📰","announcement":"📢","vcnews":"🎙️","poll":"🗳️"}
    for atype, texts in list(by_type.items())[:3]:
        embed.add_field(
            name=f"{icons.get(atype,'📌')} Today's {atype.capitalize()}s ({len(texts)})",
            value="\n".join(f"• {t}" for t in texts[-3:]), inline=True)
    # Active countdown
    cd = _read(COUNTDOWN_FILE).get(str(gid))
    if cd:
        target = datetime.fromisoformat(cd["target"])
        diff   = target - now
        if diff.total_seconds() > 0:
            embed.add_field(name=f"⏳ {cd['title']}",
                value=f"{diff.days}d {diff.seconds//3600}h remaining", inline=True)
    # Scheduled events
    guild = bot.get_guild(gid) if gid else None
    if guild:
        ev_list = [e.name for e in (guild.scheduled_events or [])][:3]
        if ev_list:
            embed.add_field(name="📅 Server Events",
                value="\n".join(f"• {e}" for e in ev_list), inline=True)
    embed.set_footer(text="ＮｅｗＮｅｗｓ™ Live | !realtimenews stop to end")
    return embed

@bot.command(name="realtimenews")
async def cmd_realtimenews(ctx, *, flag: str = ""):
    """!realtimenews [stop|<interval_mins>] — live news embed, auto-updates.
    !realtimenews 5  — update every 5 minutes
    !realtimenews stop — stop updates (default interval 30 min)"""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): return
    gid = ctx.guild.id
    d   = _read(REALTIMENEWS_FILE)
    if flag.strip().lower() == "stop":
        if str(gid) in d:
            del d[str(gid)]; _write(REALTIMENEWS_FILE, d)
            await ctx.send("⏹️ Real-time news stopped.")
        else:
            await ctx.send("❌ No active real-time news.")
        return
    interval = max(3, int(flag.strip())) if flag.strip().isdigit() else 30
    nc = bot.get_channel(get_news_ch(gid))
    if not nc: await ctx.send("❌ News channel not found."); return
    arts  = await fetch_news(page_size=5)
    wd    = await get_weather("London")
    embed = _build_realtimenews_embed(arts, wd, gid)
    msg   = await nc.send(embed=embed)
    d[str(gid)] = {"channel_id":nc.id,"message_id":msg.id,
                   "last_update":uk_now().isoformat(),"interval":interval,"update_count":0}
    _write(REALTIMENEWS_FILE, d)
    await ctx.send(f"✅ Live news started in <#{nc.id}>! Updates every **{interval} min**.")

@tasks.loop(minutes=1)
async def realtimenews_task():
    """Update live news embeds based on each server's interval."""
    d   = _read(REALTIMENEWS_FILE)
    if not d: return
    now = uk_now(); to_delete = []
    for gid_str, data in list(d.items()):
        try:
            interval = data.get("interval", 30)
            last_upd = data.get("last_update")
            if last_upd:
                elapsed = (now - datetime.fromisoformat(last_upd)).total_seconds() / 60
                if elapsed < interval: continue
            gid = int(gid_str)
            nc  = bot.get_channel(data["channel_id"])
            mcc = bot.get_channel(get_mcc_ch(gid))
            if not nc: to_delete.append(gid_str); continue
            arts  = await fetch_news(page_size=5)
            wd    = await get_weather("London")
            embed = _build_realtimenews_embed(arts, wd, gid)
            try:
                msg = await nc.fetch_message(data["message_id"])
                await msg.edit(embed=embed)
            except Exception:
                msg = await nc.send(embed=embed)
                data["message_id"] = msg.id
            count = data.get("update_count", 0) + 1
            data.update({"update_count":count,"last_update":now.isoformat()})
            d[gid_str] = data
            if count >= 6:
                to_delete.append(gid_str)
                if mcc: await mcc.send("⏹️ Live news auto-stopped after 6 updates. `!realtimenews` to restart.")
                continue
            if mcc and count % 2 == 0:
                await mcc.send(f"📰 Live news updated ({count}×). `!realtimenews stop` to end.")
        except Exception as e:
            log.error("realtimenews_task: %s", e)
    for k in to_delete: del d[k]
    _write(REALTIMENEWS_FILE, d)



# ── DM flag helpers ────────────────────────────────────────────────────────────
async def _send_or_dm(ctx, embed: discord.Embed, flag: str, confirm_msg: str = ""):
    """Send embed in channel. If flag=='dm' also send to user's DMs."""
    await ctx.send(embed=embed)
    if flag.lower() == "dm":
        try:
            await ctx.author.send(embed=embed)
            if confirm_msg:
                await ctx.send(confirm_msg, delete_after=5)
        except Exception:
            pass


@bot.command(name="seerecommendations")
async def cmd_seerecommendations(ctx):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    gid  = ctx.guild.id
    data = _read(MOD_FILE); off = data.get("offenders", {})
    now  = uk_now().timestamp()
    cutoff_24h  = now - 86400
    cutoff_week = now - 604800
    pos_recs = []  # users to reward
    neg_recs = []  # users to penalise
    # Check violations
    for uid, rec in off.items():
        events = rec.get("events", [])
        recent_24h   = [e for e in events if datetime.fromisoformat(e["time"]).timestamp() > cutoff_24h]
        recent_week  = [e for e in events if datetime.fromisoformat(e["time"]).timestamp() > cutoff_week]
        has_sexual   = any(e.get("reason") == "sexual" for e in recent_week)
        rude_count   = sum(1 for e in recent_24h if e.get("reason") == "rude")
        m = ctx.guild.get_member(int(uid))
        name = m.display_name if m else f"User {uid}"
        if has_sexual:
            neg_recs.append((name, uid, "🔴 18+ content this week", "!addmeganegative"))
        elif rude_count >= 3:
            neg_recs.append((name, uid, f"🟠 {rude_count} rude messages in 24h", "!addnegative"))
        elif rude_count >= 1:
            neg_recs.append((name, uid, f"🟡 {rude_count} rude message(s) today", "consider !addnegative"))
    # Check token earners — top quiz scorers and active buyers
    token_data = _read(_tpath(gid)).get("users", {})
    for uid, u in token_data.items():
        m = ctx.guild.get_member(int(uid))
        if not m: continue
        # Suggest reward if no violations and decent token activity
        uid_str = str(uid)
        if uid_str not in off and u.get("tokens", 0) > 10:
            pos_recs.append((m.display_name, uid, "✅ Active member, no violations"))
    embed = discord.Embed(
        title=f"📊 Daily Token Recommendations — {uk_now().strftime('%d %b %Y')}",
        description="Based on today's activity and rule violations:",
        color=0x3498db, timestamp=uk_now())
    if neg_recs:
        neg_lines = []
        for name, uid, reason, cmd in neg_recs:
            neg_lines.append(f"• **{name}** — {reason}\n  → `{cmd} <@{uid}> 1`")
        embed.add_field(name="❌ Negative Token Recommendations",
            value="\n".join(neg_lines[:8]), inline=False)
    else:
        embed.add_field(name="❌ Negative Tokens", value="No violations detected today! 🎉", inline=False)
    if pos_recs:
        pos_lines = [f"• **{name}** — {reason}" for name, uid, reason in pos_recs[:8]]
        embed.add_field(name="✅ Positive Token Suggestions",
            value="\n".join(pos_lines) + "\n\nUse `!givegift @user <amount>` to reward.", inline=False)
    embed.set_footer(text="These are suggestions only — you decide! ＮｅｗＮｅｗｓ™")
    await ctx.send(embed=embed)

@bot.command(name="myhelpcommand")
async def cmd_myhelpcommand(ctx):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    e1 = discord.Embed(title="⚙️ Admin Guide (1/3)", color=0xe74c3c)
    e1.add_field(name="📰 !news [opts] : text",
        value=("Lengths: `tiny`/`small`/`sm`/`middle`/`mb`/`big`/`huge`\n"
               "Openings: `nor`/`mid`/`eme`/`sir`/`rand`/`1nor`/`airan`/`2airan`\n"
               "Langs: `eng`/`ukr`/`spa`/`ger`/`arb`/`pak`/`all`/`eng/ukr`\n"
               "Example: `!news middle 2nor eng/ukr : Roblox updated!`\n"
               "BC → MCC approval. MCC → posts directly.\n\n"
               "Also: `!shortnews` `!newsr` `!newsma` `!newsre` `!realnews`"), inline=False)
    e1.add_field(name="📢 !announcement [ai] [opts] : text",
        value="Post @here to news channel. Add `ai` for AI-written.", inline=False)
    e1.add_field(name="📜 !letter [ai] <text>",
        value="Post to rules channel. Add `ai` for AI-written.", inline=False)
    e1.add_field(name="⚡ RAND / 🌌 AIRAN",
        value="`!rand`–`!rand4` pick existing | `!airan`–`!airan4` AI-generates new", inline=False)
    await ctx.send(embed=e1)
    e2 = discord.Embed(title="⚙️ Admin Guide (2/3)", color=0xe74c3c)
    e2.add_field(name="🧠 Learning (ALWAYS needs approval)",
        value=("`!learn <fact>` (owner) · `!learntalk <text>` (owner)\n"
               "`!learnaboutus <text>` (everyone in QA)\n"
               "`!whatuknow` · `remove <ID>` · `pending`"), inline=False)
    e2.add_field(name="✅ Approvals (ID system)",
        value=("`!accept <ID>` · `!reject <ID>` · `!edit <ID> <text>`\n"
               "`!accept` with no ID → list all pending\n"
               "Works for: news, polls, learn, purchases, moderation"), inline=False)
    e2.add_field(name="🛡️ Moderation",
        value=("MCC logs ALL rule breaks from ANY channel + all purchases\n"
               "QA: also warns user in channel\n"
               "`!stopmoderation` / `!gomoderation` / `!checkdidbad [@user]`"), inline=False)
    e2.add_field(name="💰 Economy",
        value=("`!balance [@user]` · `!shop` · `!buy <n>` · `!convert <tokens>`\n"
               "`!givegift @user <amt>` · `!credit @user <amt>` (owner)\n"
               "`!paycredit <amt>` · `!leaderboard`"), inline=False)
    await ctx.send(embed=e2)
    e3 = discord.Embed(title="⚙️ Admin Guide (3/3)", color=0xe74c3c)
    e3.add_field(name="🎮 AI Fun",
        value=("`!quiz <topic>` · `!quizanswer <n> <A-D>`\n"
               "`!game` · `!gameanswer` · `!shortstory`\n"
               "`!photo <desc>` (Unsplash) · `!describephoto` · `!autoidea`"), inline=False)
    e3.add_field(name="🗳️ Polls",
        value="`!poll Q | A | B [| C...]` — BC needs approval, MCC posts directly.", inline=False)
    e3.add_field(name="🎙️ Voice",
        value=("`!joinvoice` — join VC and speak today's news\n"
               "`!voice say Hello` · `!voice news` · `!voice summary`\n"
               "`!voice announcement <text>` · `!stopvoice` · `!vcstop`\n"
               "`!setvoice <language>` — change TTS accent"), inline=False)
    e3.add_field(name="🛑 Control",
        value=("`!stop` · `!goagain` · `!stopautonews` · `!checkautonews`\n"
               "`!info [ID]` · `!restartalldata`"), inline=False)
    e3.set_footer(text="AI: OpenRouter → Groq → HuggingFace | Photos: Unsplash | Built by Den")
    await ctx.send(embed=e3)

# ── Discord scheduled events ───────────────────────────────────────────────────
@bot.event
async def on_scheduled_event_create(event: discord.ScheduledEvent):
    nc = bot.get_channel(get_news_ch(event.guild_id))
    if not nc: return
    e = discord.Embed(title=f"📅 New Event: {event.name}",
        description=event.description or "A new event has been scheduled!",
        color=0x9b59b6, timestamp=event.start_time)
    e.add_field(name="📍 Location", value=str(event.location or "Discord"), inline=True)
    e.add_field(name="🕐 Starts", value=f"<t:{int(event.start_time.timestamp())}:F>", inline=True)
    await nc.send("@here 📅 **New event scheduled!**", embed=e,
                  allowed_mentions=discord.AllowedMentions(everyone=True))

@bot.event
async def on_scheduled_event_update(before, after):
    nc = bot.get_channel(get_news_ch(after.guild_id))
    if not nc: return
    if after.status == discord.EventStatus.active and before.status != discord.EventStatus.active:
        e = discord.Embed(title=f"🟢 Event Started: {after.name}",
            description=after.description or "Now live!", color=0x2ecc71, timestamp=uk_now())
        await nc.send("@here 🟢 **Event is LIVE!**", embed=e,
                      allowed_mentions=discord.AllowedMentions(everyone=True))
    elif after.status == discord.EventStatus.ended:
        e = discord.Embed(title=f"🔴 Event Ended: {after.name}",
            description="Thanks for joining!", color=0xe74c3c, timestamp=uk_now())
        await nc.send("@here 🔴 Event ended. Thanks everyone!", embed=e,
                      allowed_mentions=discord.AllowedMentions(everyone=True))

# ── AutoNews task ──────────────────────────────────────────────────────────────
@tasks.loop(minutes=1)
async def autonews_task():
    if AUTONEWS_PAUSED or BOT_PAUSED: return
    now = uk_now()
    if now.weekday() != 5 or now.hour != 13 or now.minute != 30: return
    d = _read(LAST_NEWS_FILE); last = d.get("last_run")
    if last:
        try:
            if (now - datetime.fromisoformat(last)).total_seconds() < 3600*6: return
        except: pass
    for gid in (SERVER_ID, SERVER2_ID):
        nc = bot.get_channel(get_news_ch(gid))
        if not nc: continue
        try:
            arts = await fetch_news(page_size=3); wd = await get_weather("London")
            ws   = fmt_weather(wd) if wd else ""
            opening = random.choice(ALL_OPENINGS)
            if opening in EMERGENCY_OPENINGS or opening in SIREN_OPENINGS:
                mention = "@everyone\n"; am = discord.AllowedMentions(everyone=True)
            elif opening in MIDDLE_OPENINGS:
                mention = "@here\n";    am = discord.AllowedMentions(everyone=True)
            else:
                mention = "";           am = discord.AllowedMentions.none()
            lines = [mention+opening,""]
            if ws: lines += ["🌦️ **London Weather Today:**", ws,""]
            if arts:
                lines.append("📰 **This Week's Highlights:**")
                for a in arts[:3]: lines += [fmt_article(a),""]
            else:
                lines.append(await ai("Write a short weekly news summary for a Discord community.", max_tokens=350))
            lines.append("\n⚠️ *Always check your sources and stay kind!*")
            text = "\n".join(lines)
            for chunk in [text[i:i+1990] for i in range(0,len(text),1990)]: await nc.send(chunk, allowed_mentions=am)
        except Exception as e:
            log.error("autonews guild %s: %s", gid, e)
    d["last_run"] = now.isoformat(); _write(LAST_NEWS_FILE, d)
    for gid in (SERVER_ID, SERVER2_ID):
        await send_mcc(gid, f"📰 Auto-news posted {now.strftime('%Y-%m-%d %H:%M')} UTC")

# ── Backup ─────────────────────────────────────────────────────────────────────
@tasks.loop(hours=12)
async def backup_task():
    try:
        for gid in (SERVER_ID, SERVER2_ID):
            for base in ("memory","tokens"):
                f = _sf(base, gid)
                if f.exists(): f.with_name(f.stem+"_backup.json").write_bytes(f.read_bytes())
        log.info("Backup completed.")
    except Exception as e:
        log.error("backup_task: %s", e)

# ── Credit tick ────────────────────────────────────────────────────────────────
@tasks.loop(hours=72)
async def credit_tick():
    for gid in (SERVER_ID, SERVER2_ID):
        p = _tpath(gid); d = _read(p); users = d.get("users",{}); changed = []
        for uid, u in users.items():
            if u.get("credit",0) > 0: u["credit"] += 1; changed.append(uid)
        if changed: _write(p, d); await send_mcc(gid, f"📝 Credit tick: {len(changed)} user(s) owed +1 debt.")

@tasks.loop(minutes=1)
async def daily_recommendation_task():
    """Posts token recommendations to MCC at 8am AND 7pm UK time daily.
    Includes both negative (rule-breakers) and positive (clean active members) suggestions."""
    now = uk_now()
    # Only fire at 8am or 7pm, on the :00 minute
    if now.minute != 0 or now.hour not in (8, 19): return

    data    = _read(MOD_FILE); off = data.get("offenders", {})
    now_ts  = now.timestamp()
    cutoff_24h  = now_ts - 86400
    cutoff_week = now_ts - 604800
    period_label = "🌅 Morning" if now.hour == 8 else "🌆 Evening"

    for gid in (SERVER_ID, SERVER2_ID):
        guild = bot.get_guild(gid)
        if not guild: continue
        neg_recs = []
        positive_uids = set()

        # Negative recommendations
        for uid, rec in off.items():
            events      = rec.get("events", [])
            recent_24h  = [e for e in events if datetime.fromisoformat(e["time"]).timestamp() > cutoff_24h]
            recent_week = [e for e in events if datetime.fromisoformat(e["time"]).timestamp() > cutoff_week]
            has_sexual  = any(e.get("reason") == "sexual" for e in recent_week)
            rude_count  = sum(1 for e in recent_24h if e.get("reason") in ("rude","mild"))
            m    = guild.get_member(int(uid))
            name = m.display_name if m else f"User {uid}"
            if has_sexual:
                neg_recs.append(f"🔴 **{name}** — 18+ content this week | `!addmeganegative <@{uid}> 1`")
            elif rude_count >= 3:
                neg_recs.append(f"🟠 **{name}** — {rude_count} violations in 24h | `!addnegative <@{uid}> 1`")
            elif rude_count >= 1:
                neg_recs.append(f"🟡 **{name}** — {rude_count} flag(s) today | consider `!addnegative <@{uid}> 1`")
            # Track offenders to exclude from positive list
            if uid not in positive_uids and (has_sexual or rude_count >= 1):
                positive_uids.add(uid)

        # Positive recommendations — active members with no violations in 24h
        token_data = _read(_tpath(gid)).get("users", {})
        pos_recs = []
        for uid, u in token_data.items():
            if uid in positive_uids: continue
            m = guild.get_member(int(uid))
            if not m or m.bot: continue
            tokens = u.get("tokens", 0)
            if tokens > 5:
                pos_recs.append(f"✅ **{m.display_name}** — {tokens} tokens, no violations → `!givegift <@{uid}> <amount>`")

        lines = [f"📊 **{period_label} Recommendations — {now.strftime('%d %b %Y %H:%M')} UK**\n"]
        if neg_recs:
            lines.append("**❌ Negative Token Suggestions:**")
            lines.extend(neg_recs[:8])
        else:
            lines.append("**❌ No violations in the last 24h!** 🎉")
        lines.append("")
        if pos_recs:
            lines.append("**✅ Positive Token Suggestions (active, clean members):**")
            lines.extend(pos_recs[:5])
        else:
            lines.append("**✅ No active clean members to highlight right now.**")
        lines.append(f"\nUse `!seerecommendations` for the full detailed report.")

        await send_mcc(gid, "\n".join(lines))

# ══════════════════════════════════════════════════════════════════════════════
# ON_MESSAGE — SPAM FIX IS HERE
# Root cause: bot in 2 guilds, on_message fires once per guild = 2x.
# Fix: _seen_msgs set tracks message.id globally. Each ID processed only once.
# ══════════════════════════════════════════════════════════════════════════════
@bot.event
async def on_message(message: discord.Message):
    # Step 1: ignore bots
    if message.author.bot: return
    # Step 2: ignore unknown guilds
    if not valid_guild(message.guild): return
    # Step 3: SPAM FIX — skip if already processed
    if message.id in _seen_msgs: return
    _seen_msgs.add(message.id)
    if len(_seen_msgs) > 2000:
        _seen_msgs.clear()  # clear entirely — sets have no order guarantee

    if BOT_PAUSED: await bot.process_commands(message); return

    content = message.content or ""
    status  = check_content(content)
    is_qa   = message.channel.id in ALL_QA
    gid     = message.guild.id

    def _blur_msg(text: str) -> str:
        """Blur offensive words — replace middle letters with * for display."""
        words = text.split()
        blurred = []
        for w in words:
            clean = re.sub(r'[^a-zA-Z]', '', w.lower())
            if clean in SEXUAL_WORDS or clean in RUDE_WORDS:
                if len(w) <= 2: blurred.append("*" * len(w))
                else: blurred.append(w[0] + "*" * (len(w)-2) + w[-1])
            else:
                blurred.append(w)
        return " ".join(blurred)

    def _recent_violation_count(uid: int) -> int:
        data = _read(MOD_FILE); off = data.get("offenders",{})
        events = off.get(str(uid), {}).get("events", [])
        cutoff = uk_now().timestamp() - 86400
        return sum(1 for e in events
                   if datetime.fromisoformat(e["time"]).timestamp() > cutoff)

    if status == "sexual":
        if is_qa:
            try: await message.delete()
            except: pass
            try: await message.author.send("🚫 Your message was removed — 18+ content is not allowed.")
            except: pass
        if mod_is_on() and not MOD_PAUSED:
            eid = mod_log(message.author.id, str(message.author), message.channel.name, content[:200], "sexual")
            now = uk_now(); quiet = 22 <= now.hour or now.hour < 8
            blurred = _blur_msg(content[:300])
            rec_count = _recent_violation_count(message.author.id)
            rec_text = (f"\n💡 **Recommended action:** `!addnegative {message.author.mention} 1`"
                        f"{' or `!addmeganegative` for repeat offender' if rec_count >= 3 else ''}")
            quiet_note = "\n🌙 *Quiet hours — no ping sent.*" if quiet else ""
            # Always send to MCC regardless of time — quiet hours only adds a note
            await send_mcc(gid, embed=discord.Embed(title="🚫 18+ Content Detected",
                description=f"**User:** {message.author} (`{message.author.id}`)\n"
                            f"**Channel:** {message.channel.mention}\n"
                            f"**Message:** `{blurred}`\n"
                            f"🔑 Event ID: `{eid}` | Violations (24h): **{rec_count}**\n"
                            f"{'*Auto-deleted in QA.*' if is_qa else '*Not deleted (not in QA).*'}"
                            f"{rec_text}{quiet_note}",
                color=0xe74c3c, timestamp=uk_now()))
            # Also store in overnight log as backup record
            d = _read(MOD_FILE); d.setdefault("overnight",[]).append(
                {"user":str(message.author),"channel":message.channel.name,
                 "reason":"sexual","time":uk_now().isoformat()})
            _write(MOD_FILE, d)

    elif status in ("rude","mild"):
        if mod_is_on() and not MOD_PAUSED:
            eid = mod_log(message.author.id, str(message.author), message.channel.name, content[:200], status)
            now = uk_now(); quiet = 22 <= now.hour or now.hour < 8
            # ONLY warn in QA, silent everywhere else
            if is_qa:
                warn = "⚠️ Please keep it friendly! Your message was flagged." if status=="rude" else "💛 Please keep things appropriate!"
                try: await message.channel.send(warn)
                except: pass
            # Always build blurred message and send to MCC regardless of time
            blurred = _blur_msg(content[:300])
            rec_count = _recent_violation_count(message.author.id)
            rec_text = ""
            if rec_count >= 3:
                rec_text = f"\n💡 **Recommend:** `!addnegative {message.author.mention} 1` — **{rec_count} violations in 24h!**"
            elif status == "rude" and rec_count >= 2:
                rec_text = f"\n💡 **Consider:** `!addnegative {message.author.mention} 1` — {rec_count} recent violations"
            quiet_note = "\n🌙 *Quiet hours — no ping sent.*" if quiet else ""
            pid = pending_add({"type":"moderation","user_id":message.author.id,
                                "user_name":str(message.author),"channel":message.channel.name,
                                "message":content[:200],"reason":status,"event_id":eid,"guild_id":gid})
            # Always send to MCC regardless of time
            await send_mcc(gid, embed=discord.Embed(
                title=f"⚠️ {'Rude' if status=='rude' else 'Mild'} Content Detected",
                description=f"**User:** {message.author} (`{message.author.id}`)\n"
                            f"**Channel:** {message.channel.mention}\n"
                            f"**Message:** `{blurred}`\n"
                            f"🔑 Event `{eid}` | Violations (24h): **{rec_count}** | 📋 Pending `{pid}`\n"
                            f"`!accept {pid}` → **apply penalty + warn user** · `!reject {pid}` → **dismiss (no action)**"
                            f"{rec_text}{quiet_note}",
                color=0xf39c12, timestamp=uk_now()))
            # Also store in overnight log as backup record
            d = _read(MOD_FILE); d.setdefault("overnight",[]).append(
                {"user":str(message.author),"channel":message.channel.name,
                 "reason":status,"time":uk_now().isoformat()})
            _write(MOD_FILE, d)

    # ── Server rules check (runs for ALL messages, any channel) ──────────────
    # Only check if content filter didn't already flag it (avoid double-logging)
    if status == "ok" and mod_is_on() and not MOD_PAUSED and not message.author.bot:
        rule_hit = _check_rules(message)
        if rule_hit:
            blurred_r = _blur_msg(content[:300])
            eid_r     = mod_log(message.author.id, str(message.author),
                                message.channel.name, content[:200], f"rule_{rule_hit['id']}")
            rec_count_r = _recent_violation_count(message.author.id)
            penalty_cmd = (f"`!addnegative {message.author.mention} "
                           f"{abs(rule_hit['penalty'])}`")
            now_r = uk_now(); quiet_r = "\n🌙 *Quiet hours — no ping sent.*" if (22 <= now_r.hour or now_r.hour < 8) else ""
            # Always send to MCC regardless of time
            await send_mcc(gid, embed=discord.Embed(
                title=f"📋 Rule {rule_hit['id']} Violation — {rule_hit['label']}",
                description=(f"**User:** {message.author} (`{message.author.id}`)\n"
                             f"**Channel:** {message.channel.mention}\n"
                             f"**Message:** `{blurred_r}`\n"
                             f"**Rule:** {rule_hit['desc']}\n"
                             f"🔑 Event `{eid_r}` | Violations (24h): **{rec_count_r}**\n\n"
                             f"💡 Suggested penalty: {penalty_cmd} "
                             f"(**{rule_hit['penalty']} tokens**){quiet_r}"),
                color=0xe67e22, timestamp=uk_now()))
            # Warn user in QA only
            if is_qa:
                try:
                    await message.channel.send(
                        f"⚠️ {message.author.mention} — please follow **{rule_hit['label']}**! "
                        f"{rule_hit['desc']}")
                except Exception:
                    pass

    # 8am overnight report
    now = uk_now()
    if now.hour == 8 and now.minute == 0:
        d = _read(MOD_FILE); overnight = d.get("overnight",[])
        if overnight:
            lines = [f"• {e['user']} in #{e['channel']} ({e['reason']}) at {e['time'][:16]}"
                     for e in overnight]
            await send_mcc(gid, f"🌅 **Overnight Report** ({len(overnight)} events):\n" + "\n".join(lines))
            d["overnight"] = []; _write(MOD_FILE, d)

    # Only dispatch commands once — prevents double-fire when bot is in 2 guilds
    if message.content.startswith("!") and not _already_ran(message.id):
        await bot.process_commands(message)


# ══════════════════════════════════════════════════════════════════════════════
# EVENT SYSTEM
# Commands: !setmood, !setevent, !endevent, !eventshop, !addeventitem,
#           !buyevent, !eventbalance, !eventleaderboard, !helpevent,
#           !advent, !trickortreat, !findegg, !submitsong, !songvote,
#           !challenge, !acceptchallenge
# ══════════════════════════════════════════════════════════════════════════════

EVENT_FILE = DATA / "event.json"
_ensure(EVENT_FILE, {
    "mood": "normal", "event": None,
    "event_shop": [], "event_tokens": {},
    "advent": {}, "song_submissions": [],
    "egg_claims": {}, "trick_claims": {},
    "quiz_battles": {},
})

def _eread() -> dict:
    return _read(EVENT_FILE)

def _ewrite(data: dict):
    _write(EVENT_FILE, data)

# ── Mood / Event themes ────────────────────────────────────────────────────────
MOOD_DATA = {
    # ── Core ──────────────────────────────────────────────────────────────────
    "normal":      {"emoji":"📰","color":0x3498db,"label":"Normal",
                    "topics":["general knowledge"],"desc":"Regular mode.",
                    "presence":"📡 Broadcasting ＮｅｗＮｅｗｓ™"},
    # ── Seasons ───────────────────────────────────────────────────────────────
    "spring":      {"emoji":"🌸","color":0x2ecc71,"label":"Spring 🌸",
                    "topics":["nature","flowers","spring"],"desc":"Spring is in the air!",
                    "presence":"🌸 Blooming with fresh news | ＮｅｗＮｅｗｓ™"},
    "summer":      {"emoji":"☀️","color":0xf39c12,"label":"Summer ☀️",
                    "topics":["summer activities","beach","travel"],"desc":"Summer vibes!",
                    "presence":"☀️ Hot takes & sunny updates | ＮｅｗＮｅｗｓ™"},
    "fall":        {"emoji":"🍂","color":0xe67e22,"label":"Autumn 🍂",
                    "topics":["autumn","harvest","cozy"],"desc":"Cosy autumn!",
                    "presence":"🍂 Falling leaves & fresh news | ＮｅｗＮｅｗｓ™"},
    "autumn":      {"emoji":"🍂","color":0xe67e22,"label":"Autumn 🍂",
                    "topics":["autumn","harvest","cozy"],"desc":"Cosy autumn!",
                    "presence":"🍂 Falling leaves & fresh news | ＮｅｗＮｅｗｓ™"},
    "winter":      {"emoji":"❄️","color":0x5dade2,"label":"Winter ❄️",
                    "topics":["winter activities","snow"],"desc":"Bundle up!",
                    "presence":"❄️ Freezing cold news | ＮｅｗＮｅｗｓ™"},
    "rain":        {"emoji":"🌧️","color":0x85929e,"label":"Rainy Day 🌧️",
                    "topics":["cozy indoors","rain facts"],"desc":"Cosy day in!",
                    "presence":"🌧️ Rainy day dispatches | ＮｅｗＮｅｗｓ™"},
    # ── Holidays / Religious ──────────────────────────────────────────────────
    "christmas":   {"emoji":"🎄","color":0xe74c3c,"label":"Christmas 🎄",
                    "topics":["Christmas trivia","holiday","winter"],"desc":"Ho ho ho! 🎅",
                    "presence":"🎄 Delivering gifts & news | ＮｅｗＮｅｗｓ™"},
    "december":    {"emoji":"🎄","color":0xe74c3c,"label":"December 🎄",
                    "topics":["Christmas trivia","winter","December"],"desc":"December is here!",
                    "presence":"🎄 December festive news | ＮｅｗＮｅｗｓ™"},
    "jesus":       {"emoji":"✝️","color":0xf1c40f,"label":"Christmas ✝️",
                    "topics":["Christmas","Christian faith","Jesus"],"desc":"Celebrating Christmas!",
                    "presence":"✝️ Faith & festive news | ＮｅｗＮｅｗｓ™"},
    "christian":   {"emoji":"✝️","color":0xf1c40f,"label":"Christian ✝️",
                    "topics":["Christian faith","Bible","holidays"],"desc":"Christian theme!",
                    "presence":"✝️ Faith-inspired broadcasts | ＮｅｗＮｅｗｓ™"},
    "easter":      {"emoji":"🐣","color":0xf1c40f,"label":"Easter 🐣",
                    "topics":["Easter trivia","spring","chocolate"],"desc":"Happy Easter! 🐰",
                    "presence":"🐣 Egg hunt & Easter news | ＮｅｗＮｅｗｓ™"},
    "halloween":   {"emoji":"🎃","color":0xe67e22,"label":"Halloween 🎃",
                    "topics":["horror trivia","scary","Halloween"],"desc":"Spooky! 👻",
                    "presence":"👻 Spooky news from the shadows | ＮｅｗＮｅｗｓ™"},
    "birthday":    {"emoji":"🎂","color":0x9b59b6,"label":"Birthday 🎂",
                    "topics":["fun facts","party games"],"desc":"Party time! 🎉",
                    "presence":"🎂 Birthday broadcasts & surprises | ＮｅｗＮｅｗｓ™"},
    "newyear":     {"emoji":"🎆","color":0xf1c40f,"label":"New Year 🎆",
                    "topics":["new year trivia","resolutions","2026"],"desc":"Happy New Year! 🥂",
                    "presence":"🎆 Counting down to fresh news | ＮｅｗＮｅｗｓ™"},
    "new year":    {"emoji":"🎆","color":0xf1c40f,"label":"New Year 🎆",
                    "topics":["new year trivia","resolutions"],"desc":"Happy New Year!",
                    "presence":"🎆 Counting down to fresh news | ＮｅｗＮｅｗｓ™"},
    "aprilfools":  {"emoji":"🤡","color":0xf39c12,"label":"April Fools 🤡",
                    "topics":["jokes","pranks","funny facts"],"desc":"April Fools! 😂",
                    "presence":"🤡 Definitely real news | ＮｅｗＮｅｗｓ™"},
    "april fools": {"emoji":"🤡","color":0xf39c12,"label":"April Fools 🤡",
                    "topics":["jokes","pranks","April Fools"],"desc":"Prank mode!",
                    "presence":"🤡 Definitely real news | ＮｅｗＮｅｗｓ™"},
    "valentine":   {"emoji":"💕","color":0xe91e8c,"label":"Valentine's 💕",
                    "topics":["love trivia","romance","Valentine"],"desc":"Love is in the air!",
                    "presence":"💕 Spreading love & good news | ＮｅｗＮｅｗｓ™"},
    "valentines":  {"emoji":"💝","color":0xe91e8c,"label":"Valentine's 💝",
                    "topics":["love trivia","romance"],"desc":"Love is in the air!",
                    "presence":"💝 Love is in the air | ＮｅｗＮｅｗｓ™"},
    "romance":     {"emoji":"💕","color":0xe91e8c,"label":"Romance 💕",
                    "topics":["love trivia","romance","cute facts"],"desc":"Romantic vibes!",
                    "presence":"💕 Spreading love & good news | ＮｅｗＮｅｗｓ™"},
    # ── Gaming ────────────────────────────────────────────────────────────────
    "minecraft":   {"emoji":"⛏️","color":0x27ae60,"label":"Minecraft ⛏️",
                    "topics":["Minecraft trivia","gaming","building"],"desc":"Craft, build, survive!",
                    "presence":"⛏️ Mining for news | ＮｅｗＮｅｗｓ™"},
    "roblox":      {"emoji":"🟥","color":0xe74c3c,"label":"Roblox 🟥",
                    "topics":["Roblox trivia","Roblox games"],"desc":"Everything Roblox!",
                    "presence":"🟥 Roblox live | ＮｅｗＮｅｗｓ™"},
    "gamenight":   {"emoji":"🎮","color":0x2c3e50,"label":"Game Night 🎮",
                    "topics":["gaming trivia","video games"],"desc":"Game night!",
                    "presence":"🎮 GG | Live gaming news | ＮｅｗＮｅｗｓ™"},
    "game":        {"emoji":"🎮","color":0x2c3e50,"label":"Game Night 🎮",
                    "topics":["gaming trivia","video games"],"desc":"Game night!",
                    "presence":"🎮 GG | Live gaming news | ＮｅｗＮｅｗｓ™"},
    "gaming":      {"emoji":"🎮","color":0x2c3e50,"label":"Gaming 🎮",
                    "topics":["gaming trivia","esports"],"desc":"Gaming mode!",
                    "presence":"🎮 GG | Live gaming news | ＮｅｗＮｅｗｓ™"},
    # ── Other moods ───────────────────────────────────────────────────────────
    "music":       {"emoji":"🎵","color":0x8e44ad,"label":"Music 🎵",
                    "topics":["music trivia","songs","artists"],"desc":"Music contest mode!",
                    "presence":"🎵 Tune in for musical news | ＮｅｗＮｅｗｓ™"},
    "sport":       {"emoji":"⚽","color":0x27ae60,"label":"Sport ⚽",
                    "topics":["sports trivia","football","Olympics"],"desc":"Sports mode!",
                    "presence":"⚽ Sports updates live | ＮｅｗＮｅｗｓ™"},
    "sports":      {"emoji":"⚽","color":0x27ae60,"label":"Sport ⚽",
                    "topics":["sports trivia","football"],"desc":"Sports mode!",
                    "presence":"⚽ Sports updates live | ＮｅｗＮｅｗｓ™"},
    "sad":         {"emoji":"💙","color":0x5dade2,"label":"Comfort Mode 💙",
                    "topics":["mental health tips","comfort","cozy activities"],"desc":"Sending comfort 💙",
                    "presence":"💙 Warm & comforting news | ＮｅｗＮｅｗｓ™"},
    "happy":       {"emoji":"😊","color":0xf1c40f,"label":"Happy Mode 😊",
                    "topics":["good news","fun facts","positivity"],"desc":"Good vibes only! 😊",
                    "presence":"😊 Spreading happiness | ＮｅｗＮｅｗｓ™"},
    "anime":       {"emoji":"🌸","color":0xff69b4,"label":"Anime 🌸",
                    "topics":["anime trivia","manga","Japanese culture"],"desc":"Anime mode activated!",
                    "presence":"🌸 Otaku news broadcast | ＮｅｗＮｅｗｓ™"},
    "cooking":     {"emoji":"🍳","color":0xe67e22,"label":"Cooking 🍳",
                    "topics":["recipes","food facts","world cuisines"],"desc":"Time to cook! 🍳",
                    "presence":"🍳 Fresh recipes & food news | ＮｅｗＮｅｗｓ™"},
    "travel":      {"emoji":"✈️","color":0x3498db,"label":"Travel ✈️",
                    "topics":["world geography","landmarks","cultures"],"desc":"Let's explore! ✈️",
                    "presence":"✈️ World news from every corner | ＮｅｗＮｅｗｓ™"},
    "party":       {"emoji":"🎉","color":0x9b59b6,"label":"Party 🎉",
                    "topics":["party games","celebrations","fun"],"desc":"Party time! 🎉",
                    "presence":"🎉 Party broadcast live | ＮｅｗＮｅｗｓ™"},
    "school":      {"emoji":"📚","color":0x2980b9,"label":"School 📚",
                    "topics":["history","science","maths trivia"],"desc":"Learning mode! 📚",
                    "presence":"📚 Educational broadcasts | ＮｅｗＮｅｗｓ™"},
    "space":       {"emoji":"🚀","color":0x1a1a2e,"label":"Space 🚀",
                    "topics":["astronomy","NASA","planets"],"desc":"To infinity! 🚀",
                    "presence":"🚀 Reporting from outer space | ＮｅｗＮｅｗｓ™"},
    "pride":       {"emoji":"🌈","color":0xff6b6b,"label":"Pride 🌈",
                    "topics":["LGBTQ+ history","inclusivity","diversity"],"desc":"Love is love! 🌈",
                    "presence":"🌈 Broadcasting with pride | ＮｅｗＮｅｗｓ™"},
    "discord":     {"emoji":"💬","color":0x5865f2,"label":"Discord 💬",
                    "topics":["Discord tips","bots","community"],"desc":"Discord mode! 💬",
                    "presence":"💬 Your friendly Discord newsbot | ＮｅｗＮｅｗｓ™"},
}

EVENT_SHOP_TEMPLATES = {
    "christmas": [
        {"name":"Santa Hat Role","price":20,"desc":"Wear a 🎅 Santa Hat role for 7 days"},
        {"name":"Elf Helper Role","price":15,"desc":"Be an elf for the Christmas event"},
        {"name":"Mystery Gift Box","price":30,"desc":"Random reward: 10–50 event tokens"},
        {"name":"Christmas Carol","price":10,"desc":"Bot sings a carol in VC for you"},
        {"name":"Advent Streak Bonus","price":0,"desc":"FREE if you claimed 7 days straight"},
    ],
    "easter": [
        {"name":"Bunny Role","price":15,"desc":"Hop around with a 🐰 Bunny role for 5 days"},
        {"name":"Golden Egg","price":25,"desc":"Mystery box: 15–60 event tokens"},
        {"name":"Chocolate Box","price":10,"desc":"A sweet token bonus of +10 tokens"},
        {"name":"Easter Chick Role","price":8,"desc":"🐣 Chick role for 3 days"},
    ],
    "halloween": [
        {"name":"Ghost Role","price":20,"desc":"👻 Haunt the server for 7 days"},
        {"name":"Pumpkin Frame","price":15,"desc":"🎃 Pumpkin avatar role for the event"},
        {"name":"Trick or Treat Box","price":5,"desc":"50/50 — tokens or neg tokens!"},
        {"name":"Witch Hat Role","price":12,"desc":"🧙 Witch Hat role for 5 days"},
        {"name":"Spooky Mystery Box","price":35,"desc":"Big mystery reward or big scare!"},
    ],
    "birthday": [
        {"name":"Birthday Crown","price":0,"desc":"FREE crown role on your birthday week"},
        {"name":"Party Popper","price":10,"desc":"🎉 +15 bonus event tokens"},
        {"name":"Birthday Cake Slice","price":5,"desc":"🎂 +8 event tokens"},
        {"name":"VIP Birthday Pass","price":25,"desc":"VIP role for 3 days"},
    ],
    "gamenight": [
        {"name":"Champion Role","price":30,"desc":"🏆 Champion role if you win 3 quiz battles"},
        {"name":"Double XP Pass","price":20,"desc":"2x event tokens for 2 hours"},
        {"name":"Game Master Role","price":25,"desc":"🎮 Host special game sessions"},
    ],
    "roblox": [
        {"name":"Roblox Pro Role","price":20,"desc":"⭐ Roblox Pro role for the event"},
        {"name":"Obby Champion","price":15,"desc":"🏅 Complete the quiz gauntlet"},
        {"name":"Robux Vibes Role","price":10,"desc":"💰 Flex with this role for 5 days"},
    ],
    "minecraft": [
        {"name":"Diamond Miner Role","price":20,"desc":"💎 Diamond tier role for event"},
        {"name":"Creeper Survivor","price":15,"desc":"💥 Survived the Minecraft quiz!"},
        {"name":"Steve Role","price":8,"desc":"⛏️ Be Steve for 3 days"},
    ],
    "music": [
        {"name":"DJ Crown","price":25,"desc":"🎧 DJ role if your song wins the vote"},
        {"name":"Concert VIP","price":20,"desc":"🎤 VIP access to music event"},
        {"name":"Playlist Pick","price":10,"desc":"🎵 Your song goes in the playlist"},
    ],
    "newyear": [
        {"name":"New Year Crown","price":20,"desc":"🎆 Ring in the new year with this crown role"},
        {"name":"Countdown Champion","price":15,"desc":"⏳ For those who stayed up for midnight!"},
        {"name":"Fireworks Pass","price":10,"desc":"🎇 Special fireworks emoji role for 7 days"},
        {"name":"Resolution Setter","price":0,"desc":"FREE — set your 2026 resolution in the bot"},
        {"name":"New Year Mystery Box","price":30,"desc":"🎁 Mystery reward to start the year right"},
    ],
    "valentines": [
        {"name":"Cupid Role","price":15,"desc":"💘 Spread love as Cupid for 5 days"},
        {"name":"Love Letter","price":10,"desc":"💌 Bot writes a personalised letter to someone"},
        {"name":"Heart Badge","price":8,"desc":"💕 Heart role for Valentine's week"},
        {"name":"Golden Rose","price":25,"desc":"🌹 Exclusive golden rose role for the event"},
        {"name":"Mystery Gift","price":20,"desc":"🎁 Secret gift — could be tokens or a surprise role"},
    ],
    "aprilfools": [
        {"name":"Jester Crown","price":15,"desc":"🤡 Wear the jester crown for 3 days"},
        {"name":"Prank Pass","price":10,"desc":"🃏 One approved prank on a server member (Den decides)"},
        {"name":"Chaos Box","price":20,"desc":"🎲 50% chance of +30 tokens, 50% chance of −10 tokens"},
        {"name":"Fake Winner Role","price":5,"desc":"🏆 A role that says Winner but means nothing 😂"},
        {"name":"April Fool VIP","price":25,"desc":"👑 VIP for 3 days... or is it? (it is, relax)"},
    ],
}

def get_mood(gid: int) -> dict:
    d = _eread()
    mood_key = d.get("mood", "normal")
    return MOOD_DATA.get(mood_key, MOOD_DATA["normal"])

def get_event(gid: int) -> Optional[str]:
    return _eread().get("event")

def get_event_tokens(uid: int) -> int:
    d = _eread()
    return d.get("event_tokens", {}).get(str(uid), 0)

def add_event_tokens(uid: int, amount: int):
    d = _eread()
    et = d.setdefault("event_tokens", {})
    et[str(uid)] = max(0, et.get(str(uid), 0) + amount)
    _ewrite(d)

# ── !setmood ──────────────────────────────────────────────────────────────────
@bot.command(name="setmood")
async def cmd_setmood(ctx, *, mood: str = ""):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    mood = mood.lower().strip().replace(" ", "")
    if mood not in MOOD_DATA:
        keys = ", ".join(f"`{k}`" for k in MOOD_DATA)
        await ctx.send(f"❌ Unknown mood. Available: {keys}"); return
    d = _eread(); d["mood"] = mood; _ewrite(d)
    mdata = MOOD_DATA[mood]
    await ctx.send(f"{mdata['emoji']} **Mood set to {mdata['label']}!** {mdata['desc']}")
    await send_mcc(ctx.guild.id, f"{mdata['emoji']} Mood → **{mdata['label']}** by {ctx.author}")
    await bot.change_presence(activity=discord.Game(name=mdata.get("presence", f"📡 Broadcasting ＮｅｗＮｅｗｓ™")))

# ── !setevent ─────────────────────────────────────────────────────────────────
@bot.command(name="setevent")
async def cmd_setevent(ctx, *, event_name: str = ""):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    event_name = event_name.lower().strip().replace(" ", "")
    if event_name not in MOOD_DATA:
        keys = ", ".join(f"`{k}`" for k in MOOD_DATA)
        await ctx.send(f"❌ Unknown event. Available: {keys}"); return
    d = _eread()
    d["event"] = event_name
    d["mood"]  = event_name
    # Load event shop template if available
    template = EVENT_SHOP_TEMPLATES.get(event_name, [])
    d["event_shop"] = [dict(item, id=make_id()) for item in template]
    d["event_tokens"] = {}
    d["egg_claims"]   = {}
    d["trick_claims"] = {}
    d["advent"]       = d.get("advent", {})
    d["song_submissions"] = []
    _ewrite(d)
    mdata = MOOD_DATA[event_name]
    nc = bot.get_channel(get_news_ch(ctx.guild.id))
    if nc:
        embed = discord.Embed(
            title=f"{mdata['emoji']} EVENT STARTED: {mdata['label']}!",
            description=(f"{mdata['desc']}\n\n"
                         f"🎯 **Event features active:**\n"
                         f"• Themed quizzes (`!quiz`)\n"
                         f"• Event shop (`!eventshop`)\n"
                         f"• Event tokens (`!eventbalance`)\n"
                         f"• Special commands — see `!helpevent`\n\n"
                         f"Good luck everyone! 🌟"),
            color=mdata["color"], timestamp=uk_now())
        embed.set_footer(text="ＮｅｗＮｅｗｓ™ Events")
        await nc.send("@here", embed=embed, allowed_mentions=discord.AllowedMentions(everyone=True))
    await ctx.send(f"✅ Event **{mdata['label']}** started! Shop loaded with {len(template)} items.")
    await send_mcc(ctx.guild.id, f"{mdata['emoji']} Event **{mdata['label']}** started by {ctx.author}")
    await bot.change_presence(activity=discord.Game(name=mdata.get("presence", f"{mdata['emoji']} {mdata['label']} Event!")))

# ── !endevent ─────────────────────────────────────────────────────────────────
@bot.command(name="endevent")
async def cmd_endevent(ctx):
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    d = _eread()
    prev = d.get("event", "none")
    # Show final leaderboard before ending
    et = d.get("event_tokens", {})
    if et:
        sorted_et = sorted(et.items(), key=lambda x: x[1], reverse=True)
        lines = []
        for i, (uid, amount) in enumerate(sorted_et[:10], 1):
            m = ctx.guild.get_member(int(uid))
            name = m.display_name if m else f"User {uid}"
            lines.append(f"**{i}.** {name} — {amount} 🎟️")
        await send_mcc(ctx.guild.id,
            f"🏆 **Final Event Leaderboard ({prev}):**\n" + "\n".join(lines))
    d["event"] = None; d["mood"] = "normal"
    d["event_shop"] = []; d["event_tokens"] = {}
    d["egg_claims"] = {}; d["trick_claims"] = {}
    d["song_submissions"] = []
    _ewrite(d)
    await ctx.send(f"✅ Event **{prev}** ended. Mood reset to normal.")
    await bot.change_presence(activity=discord.Game(name="📡 Broadcasting ＮｅｗＮｅｗｓ™"))
    nc = bot.get_channel(get_news_ch(ctx.guild.id))
    if nc:
        await nc.send(f"🏁 **The {prev} event has ended!** Thanks for participating everyone! 🎉")

# ── !eventshop ────────────────────────────────────────────────────────────────
@bot.command(name="eventshop")
async def cmd_eventshop(ctx):
    if not valid_guild(ctx.guild): return
    d = _eread()
    event = d.get("event")
    items = d.get("event_shop", [])
    if not event or not items:
        await ctx.send("❌ No active event shop right now. Wait for an event to start!"); return
    mdata = MOOD_DATA.get(event, MOOD_DATA["normal"])
    embed = discord.Embed(
        title=f"{mdata['emoji']} {mdata['label']} Event Shop",
        description="Use `!buyevent <ID>` to purchase an item!\nPrices are in 🎟️ **event tokens**.",
        color=mdata["color"], timestamp=uk_now())
    for item in items:
        price = "FREE" if item["price"] == 0 else f"{item['price']} 🎟️"
        embed.add_field(
            name=f"**{item['name']}** — {price}",
            value=f"{item['desc']}\n`ID: {item['id']}`",
            inline=False)
    embed.set_footer(text="Earn event tokens by playing quizzes, games and special commands!")
    await ctx.send(embed=embed)

# ── !addeventitem ─────────────────────────────────────────────────────────────
@bot.command(name="addeventitem")
async def cmd_addeventitem(ctx, *, raw: str = ""):
    """!addeventitem Name | Price | Description"""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    parts = [p.strip() for p in raw.split("|") if p.strip()]
    if len(parts) < 3:
        await ctx.send("Usage: `!addeventitem Name | Price | Description`\nExample: `!addeventitem Bunny Role | 15 | Hop around for 5 days`"); return
    name, price_str, desc = parts[0], parts[1], parts[2]
    if not price_str.isdigit():
        await ctx.send("❌ Price must be a number (event tokens)."); return
    d = _eread()
    if not d.get("event"):
        await ctx.send("❌ No active event. Start one with `!setevent <name>` first."); return
    item_id = make_id()
    d.setdefault("event_shop", []).append({
        "id": item_id, "name": name, "price": int(price_str), "desc": desc
    })
    _ewrite(d)
    await ctx.send(f"✅ Added **{name}** to event shop. ID: `{item_id}`")

# ── !buyevent ─────────────────────────────────────────────────────────────────
@bot.command(name="buyevent")
async def cmd_buyevent(ctx, item_id: str = ""):
    if not valid_guild(ctx.guild): return
    d = _eread()
    if not d.get("event"):
        await ctx.send("❌ No active event right now."); return
    item = next((i for i in d.get("event_shop", []) if i["id"] == item_id), None)
    if not item:
        await ctx.send(f"❌ Item `{item_id}` not found. Use `!eventshop` to see items."); return
    uid   = ctx.author.id
    bal   = get_event_tokens(uid)
    price = item["price"]
    if price > 0 and bal < price:
        await ctx.send(f"❌ Not enough event tokens. You have **{bal}** 🎟️, need **{price}** 🎟️."); return
    if price > 0:
        add_event_tokens(uid, -price)
    pid = pending_add({"type":"event_purchase","user_id":uid,"user_name":str(ctx.author),
                        "item_name":item["name"],"item_id":item_id,
                        "price":price,"guild_id":ctx.guild.id})
    await send_mcc(ctx.guild.id, embed=discord.Embed(
        title="🎟️ Event Shop Purchase",
        description=(f"**User:** {ctx.author}\n**Item:** {item['name']}\n"
                     f"**Price:** {price} 🎟️\n**Remaining:** {get_event_tokens(uid)} 🎟️\n\n"
                     f"📋 ID `{pid}` — deliver item then `!accept {pid}`"),
        color=0xf39c12, timestamp=uk_now()))
    await ctx.send(f"✅ Purchased **{item['name']}**! ⏳ Waiting for delivery.")

# ── !eventbalance ─────────────────────────────────────────────────────────────
@bot.command(name="eventbalance")
async def cmd_eventbalance(ctx, member: discord.Member = None):
    if not valid_guild(ctx.guild): return
    target = member or ctx.author
    d = _eread(); event = d.get("event")
    bal = get_event_tokens(target.id)
    if not event:
        await ctx.send(f"🎟️ **{target.display_name}** has **{bal}** event token(s). (No active event)"); return
    mdata = MOOD_DATA.get(event, MOOD_DATA["normal"])
    await ctx.send(f"{mdata['emoji']} **{target.display_name}'s Event Balance:** {bal} 🎟️\n"
                   f"Event: **{mdata['label']}** | Use `!eventshop` to spend them!")

# ── !eventleaderboard ─────────────────────────────────────────────────────────
@bot.command(name="eventleaderboard")
async def cmd_eventleaderboard(ctx):
    if not valid_guild(ctx.guild): return
    d  = _eread(); event = d.get("event")
    et = d.get("event_tokens", {})
    if not et:
        await ctx.send("No event tokens earned yet!"); return
    mdata = MOOD_DATA.get(event, MOOD_DATA["normal"]) if event else MOOD_DATA["normal"]
    sorted_et = sorted(et.items(), key=lambda x: x[1], reverse=True)
    lines = []
    medals = ["🥇","🥈","🥉"]
    for i, (uid, amount) in enumerate(sorted_et[:10], 1):
        m = ctx.guild.get_member(int(uid))
        name  = m.display_name if m else f"User {uid}"
        medal = medals[i-1] if i <= 3 else f"**{i}.**"
        lines.append(f"{medal} {name} — {amount} 🎟️")
    embed = discord.Embed(
        title=f"{mdata['emoji']} Event Leaderboard — {mdata['label']}",
        description="\n".join(lines),
        color=mdata["color"], timestamp=uk_now())
    await ctx.send(embed=embed)

# ── !advent ───────────────────────────────────────────────────────────────────
@bot.command(name="advent")
async def cmd_advent(ctx):
    """Daily advent calendar reward (December 1–25, Christmas event only)."""
    if not valid_guild(ctx.guild): return
    d = _eread()
    if d.get("event") != "christmas":
        await ctx.send("🎄 Advent calendar only available during the Christmas event!"); return
    now   = uk_now()
    if now.month != 12 or now.day > 25:
        await ctx.send("🎄 Advent calendar runs December 1–25 only!"); return
    uid   = str(ctx.author.id)
    day   = str(now.day)
    claimed = d.setdefault("advent", {}).get(uid, [])
    if day in claimed:
        await ctx.send(f"🎄 You already claimed Day **{now.day}** today! Come back tomorrow!"); return
    reward = random.randint(5, 25)
    streak_bonus = 5 if len(claimed) >= 6 else 0  # bonus for 7-day streak
    total = reward + streak_bonus
    add_event_tokens(ctx.author.id, total)
    d["advent"].setdefault(uid, []).append(day)
    _ewrite(d)
    streak_msg = f" (+{streak_bonus} streak bonus! 🔥)" if streak_bonus else ""
    await ctx.send(f"🎄 **Advent Day {now.day}!** You received **{total}** 🎟️{streak_msg}\n"
                   f"Days claimed: {len(d['advent'][uid])}/25 | Total this event: {get_event_tokens(ctx.author.id)} 🎟️")

# ── !trickortreat ─────────────────────────────────────────────────────────────
@bot.command(name="trickortreat")
async def cmd_trickortreat(ctx):
    """Halloween: 50/50 chance of tokens or neg tokens. Once per day."""
    if not valid_guild(ctx.guild): return
    d = _eread()
    if d.get("event") != "halloween":
        await ctx.send("🎃 Trick or Treat only available during the Halloween event!"); return
    uid   = str(ctx.author.id)
    today = uk_now().strftime("%Y-%m-%d")
    claims = d.setdefault("trick_claims", {})
    if claims.get(uid) == today:
        await ctx.send("🎃 You already trick-or-treated today! Come back tomorrow!"); return
    claims[uid] = today; _ewrite(d)
    if random.random() < 0.5:
        reward = random.randint(10, 30)
        add_event_tokens(ctx.author.id, reward)
        await ctx.send(f"🍬 **TREAT!** You got **{reward}** 🎟️ event tokens! 🎉")
    else:
        penalty = random.randint(3, 10)
        add_event_tokens(ctx.author.id, -penalty)
        await ctx.send(f"👻 **TRICK!** You lost **{penalty}** 🎟️ event tokens! 😱 Better luck next time!")

# ── !findegg ──────────────────────────────────────────────────────────────────
@bot.command(name="findegg")
async def cmd_findegg(ctx):
    """Easter: find a hidden egg once per day for bonus tokens."""
    if not valid_guild(ctx.guild): return
    d = _eread()
    if d.get("event") != "easter":
        await ctx.send("🐣 Egg hunt only available during the Easter event!"); return
    uid   = str(ctx.author.id)
    today = uk_now().strftime("%Y-%m-%d")
    claims = d.setdefault("egg_claims", {})
    if claims.get(uid) == today:
        await ctx.send("🥚 You already found your egg today! Come back tomorrow!"); return
    claims[uid] = today; _ewrite(d)
    eggs = ["🥚 a plain egg","🐣 a hatching chick egg","🪺 a golden egg","🌈 a rainbow egg","💎 a diamond egg"]
    weights = [0.4, 0.3, 0.15, 0.1, 0.05]
    from itertools import accumulate
    acc = list(accumulate(weights))
    roll = random.random()
    idx  = next(i for i, a in enumerate(acc) if roll < a)
    rewards = [5, 10, 20, 30, 60]
    reward  = rewards[idx]
    add_event_tokens(ctx.author.id, reward)
    await ctx.send(f"🐣 You found {eggs[idx]}! You received **{reward}** 🎟️ event tokens!\n"
                   f"Total: {get_event_tokens(ctx.author.id)} 🎟️")

# ── !submitsong / !songvote ───────────────────────────────────────────────────
@bot.command(name="submitsong")
async def cmd_submitsong(ctx, *, song: str = ""):
    """Music event: submit a song for the contest. !submitsong Artist - Song Name"""
    if not valid_guild(ctx.guild): return
    d = _eread()
    if d.get("event") != "music":
        await ctx.send("🎵 Song submission only available during the Music event!"); return
    if not song:
        await ctx.send("Usage: `!submitsong Artist - Song Name`"); return
    uid = ctx.author.id
    subs = d.setdefault("song_submissions", [])
    if any(s["user_id"] == uid for s in subs):
        await ctx.send("🎵 You already submitted a song! Wait for the vote."); return
    subs.append({"user_id": uid, "user_name": str(ctx.author), "song": song, "votes": 0})
    _ewrite(d)
    await ctx.send(f"🎵 **Submitted:** {song}\nWait for `!songvote` to start!")
    await send_mcc(ctx.guild.id, f"🎵 Song submitted by {ctx.author}: **{song}**")

@bot.command(name="songvote")
async def cmd_songvote(ctx):
    """Music event: show all submitted songs and start a poll vote."""
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author): return
    d = _eread()
    if d.get("event") != "music":
        await ctx.send("🎵 Song vote only during Music event!"); return
    subs = d.get("song_submissions", [])
    if not subs:
        await ctx.send("🎵 No song submissions yet!"); return
    options  = [s["song"][:50] for s in subs[:4]]
    question = "🎵 Music Contest Vote — Which song should win?"
    view     = PollView(question, options)
    polls_ch = bot.get_channel(get_polls_ch(ctx.guild.id))
    if polls_ch:
        embed = discord.Embed(title=question, description="\n".join(f"• {o}" for o in options),
                              color=0x8e44ad, timestamp=uk_now())
        await polls_ch.send(embed=embed, view=view)
    await ctx.send("✅ Song vote posted to polls!")

# ── !challenge / !acceptchallenge ────────────────────────────────────────────
@bot.command(name="challenge")
async def cmd_challenge(ctx, member: discord.Member = None):
    """Game Night: challenge another member to a quiz battle!"""
    if not valid_guild(ctx.guild): return
    d = _eread()
    if d.get("event") != "gamenight" and d.get("mood") != "gamenight":
        await ctx.send("🎮 Quiz battles only available during Game Night event!"); return
    if not member:
        await ctx.send("Usage: `!challenge @user`"); return
    if member.id == ctx.author.id:
        await ctx.send("❌ You can't challenge yourself!"); return
    battles = d.setdefault("quiz_battles", {})
    bid = make_id()
    battles[bid] = {
        "challenger": ctx.author.id, "challenger_name": str(ctx.author),
        "opponent": member.id, "opponent_name": str(member),
        "status": "pending", "time": uk_now().isoformat()
    }
    _ewrite(d)
    await ctx.send(f"⚔️ **{ctx.author.display_name}** challenges **{member.display_name}** to a quiz battle!\n"
                   f"{member.mention} use `!acceptchallenge {bid}` to accept!")

@bot.command(name="acceptchallenge")
async def cmd_acceptchallenge(ctx, bid: str = ""):
    """Accept a quiz battle challenge."""
    if not valid_guild(ctx.guild): return
    if not bid:
        await ctx.send("Usage: `!acceptchallenge <battle ID>`"); return
    d = _eread(); battles = d.get("quiz_battles", {})
    battle = battles.get(bid)
    if not battle:
        await ctx.send(f"❌ No battle with ID `{bid}`."); return
    if battle["opponent"] != ctx.author.id:
        await ctx.send("❌ This challenge isn't for you!"); return
    if battle["status"] != "pending":
        await ctx.send("❌ This battle already started or ended."); return
    battle["status"] = "active"; _ewrite(d)
    # Generate a quiz battle
    mdata = get_mood(ctx.guild.id)
    topic = random.choice(mdata["topics"])
    quiz  = await ai(
        f"Create a 3-question multiple choice quiz about {topic} for a competition. "
        f"Format: Q1: ... A) ... B) ... C) ... D) ... ANSWERS: 1-X 2-X 3-X",
        max_tokens=400)
    challenger = ctx.guild.get_member(battle["challenger"])
    embed = discord.Embed(
        title=f"⚔️ Quiz Battle! {battle['challenger_name']} vs {ctx.author.display_name}",
        description=f"{quiz}\n\nBoth players: use `!quizanswer 1 A 2 B 3 C` to answer!\nFirst correct answer wins! 🏆",
        color=0xe74c3c, timestamp=uk_now())
    await ctx.send(embed=embed)
    if challenger:
        try: await challenger.send(embed=embed)
        except Exception: pass
    # Store quiz for both players
    p = _sf("quiz", ctx.guild.id); qd = _read(p)
    for uid in (battle["challenger"], battle["opponent"]):
        qd[str(uid)] = {"quiz": quiz, "topic": topic, "battle_id": bid}
    _write(p, qd)

# ── Custom Event System ────────────────────────────────────────────────────────
CUSTOM_EVENTS_FILE = DATA / "custom_events.json"
_ensure(CUSTOM_EVENTS_FILE, {"events": {}})

def _ce_read() -> dict:  return _read(CUSTOM_EVENTS_FILE)
def _ce_write(d: dict):   _write(CUSTOM_EVENTS_FILE, d)

def _ce_save(name: str, data: dict):
    d = _ce_read(); d.setdefault("events", {})[name.lower().strip()] = data; _ce_write(d)

def _ce_get(name: str) -> Optional[dict]:
    return _ce_read().get("events", {}).get(name.lower().strip())

def _ce_list() -> dict:
    return _ce_read().get("events", {})

def _ce_delete(name: str) -> bool:
    d = _ce_read(); ev = d.get("events", {})
    if name.lower().strip() not in ev: return False
    del ev[name.lower().strip()]; _ce_write(d); return True

# Interactive Q&A helper
async def _ask_step(ctx, question: str, timeout: float = 300.0,
                    optional: bool = False) -> Optional[str]:
    """Ask one question and wait for the user's reply. Returns None on timeout or 'skip'."""
    skip_note = " *(type `skip` to leave blank)*" if optional else ""
    await ctx.send(f"❓ {question}{skip_note}")
    def check(m): return m.author == ctx.author and m.channel == ctx.channel
    try:
        msg = await ctx.bot.wait_for("message", check=check, timeout=timeout)
        val = msg.content.strip()
        if val.lower() in ("skip","none","-","n/a") and optional:
            return None
        return val
    except asyncio.TimeoutError:
        await ctx.send("⏰ Timed out. Use `!addevent` to start again."); return "TIMEOUT"

async def _ask_shop_items(ctx) -> list:
    """Collect shop items one by one until user types 'done'."""
    items = []
    await ctx.send("🛍️ **Shop items** — type each item as `Name | Price | Description`, then type `done` when finished. Type `skip` to add no items.")
    def check(m): return m.author == ctx.author and m.channel == ctx.channel
    while True:
        try:
            msg = await ctx.bot.wait_for("message", check=check, timeout=300.0)
            val = msg.content.strip()
            if val.lower() in ("done","skip","none",""): break
            parts = [p.strip() for p in val.split("|")]
            if len(parts) < 3:
                await ctx.send("❌ Format: `Name | Price | Description` — try again or type `done`"); continue
            if not parts[1].isdigit():
                await ctx.send("❌ Price must be a number — try again or type `done`"); continue
            items.append({"id": make_id(), "name": parts[0], "price": int(parts[1]), "desc": parts[2]})
            await ctx.send(f"✅ Added: **{parts[0]}** ({parts[1]} 🎟️) — type next item or `done`")
        except asyncio.TimeoutError:
            await ctx.send("⏰ Shop item entry timed out."); break
    return items

@bot.command(name="addevent")
async def cmd_addevent(ctx, *, ai_mode: str = ""):
    """Interactive step-by-step custom event creator. BC/MCC only.
    Add 'ai' at the end to let AI polish and enhance your inputs.
    Usage: !addevent        — manual mode
           !addevent ai     — AI-enhanced mode"""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return

    use_ai  = "ai" in ai_mode.lower()
    gid     = ctx.guild.id
    creator = str(ctx.author)

    await ctx.send(
        f"🎉 **Custom Event Creator** {'🤖 AI Mode ON' if use_ai else '📝 Manual Mode'}\n"
        f"Answer each question. Type `skip` on optional ones. Times out after 5 min per question.\n"
        f"Type `cancel` at any point to stop.\n━━━━━━━━━━━━━━━━━━━━━━━")

    def cancelled(v): return v is None or v == "TIMEOUT" or str(v).lower() == "cancel"

    # ── Step 1 — Basic info ───────────────────────────────────────────────────
    v = await _ask_step(ctx, "**[1/19] Event name** — what is this event called?")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    name = v

    v = await _ask_step(ctx, "**[2/19] Short tagline** — one sentence describing the event (shown in embeds)")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    tagline = v

    v = await _ask_step(ctx, "**[3/19] Full description** — longer text for the announcement post")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    description = v

    v = await _ask_step(ctx, "**[4/19] Start date & time** — format: DD/MM/YYYY HH:MM (UK time)")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    start_dt_str = v

    v = await _ask_step(ctx, "**[5/19] End date & time** — format: DD/MM/YYYY HH:MM (or skip)", optional=True)
    if v == "TIMEOUT": await ctx.send("❌ Timed out."); return
    end_dt_str = v

    v = await _ask_step(ctx, f"**[6/19] Creator/host name** — who is running this event? (default: {creator})", optional=True)
    if v == "TIMEOUT": await ctx.send("❌ Timed out."); return
    host = v or creator

    # ── Step 2 — Theme / mood ─────────────────────────────────────────────────
    mood_keys = " · ".join(sorted(MOOD_DATA.keys()))
    v = await _ask_step(ctx,
        f"**[7/19] Theme/mood keyword** — pick an existing keyword or type `custom` to create your own.\n"
        f"Available: {mood_keys}")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    mood_choice = v.lower().strip()
    custom_mood_data: Optional[dict] = None
    if mood_choice == "custom":
        await ctx.send("🎨 **Creating custom mood** — answer the next few questions:")
        cm_emoji = await _ask_step(ctx, "Custom mood **emoji** — e.g. 🦄")
        if cancelled(cm_emoji): await ctx.send("❌ Cancelled."); return
        cm_label = await _ask_step(ctx, "Custom mood **label** — e.g. `Unicorn Party 🦄`")
        if cancelled(cm_label): await ctx.send("❌ Cancelled."); return
        cm_desc = await _ask_step(ctx, "Custom mood **description** — one sentence e.g. `A magical party theme!`")
        if cancelled(cm_desc): await ctx.send("❌ Cancelled."); return
        cm_presence = await _ask_step(ctx, "Custom mood **bot activity text** — what the bot shows as its status e.g. `🦄 Unicorn Party live | ＮｅｗＮｅｗｓ™`")
        if cancelled(cm_presence): await ctx.send("❌ Cancelled."); return
        cm_colour = await _ask_step(ctx, "Custom mood **colour** — hex code e.g. `#ff69b4` (or skip for default blue)", optional=True)
        if cm_colour == "TIMEOUT": await ctx.send("❌ Timed out."); return
        cm_topics = await _ask_step(ctx, "Custom mood **quiz topics** — comma separated e.g. `unicorns, magic, fantasy`", optional=True)
        if cm_topics == "TIMEOUT": await ctx.send("❌ Timed out."); return
        try: colour_int = int((cm_colour or "#3498db").lstrip("#"), 16)
        except Exception: colour_int = 0x3498db
        custom_mood_data = {
            "emoji": cm_emoji, "label": cm_label, "desc": cm_desc,
            "presence": cm_presence, "color": colour_int,
            "topics": [t.strip() for t in (cm_topics or "general knowledge").split(",")]
        }
        mood_choice = name.lower().replace(" ","")  # use event name as mood key

    # ── Step 3 — Activity & voice ─────────────────────────────────────────────
    v = await _ask_step(ctx,
        "**[8/19] Bot activity status** — what should the bot show as its Discord activity during this event?\n"
        "e.g. `🎉 Summer Splash is LIVE | ＮｅｗＮｅｗｓ™`")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    bot_activity = v

    v = await _ask_step(ctx,
        "**[9/19] Announcement text** — what should the bot post to the news channel when the event starts?\n"
        "(This is the main event announcement message)")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    announcement_text = v

    v = await _ask_step(ctx,
        "**[10/19] VC announcement** — what should the bot SAY OUT LOUD in voice chat when the event starts?\n"
        "e.g. `Hey everyone, Summer Splash has officially started! Get ready for fun!` (or skip)", optional=True)
    if v == "TIMEOUT": await ctx.send("❌ Timed out."); return
    vc_announcement = v

    v = await _ask_step(ctx,
        "**[11/19] Event vibe/music description** — describe the music vibe or atmosphere of this event.\n"
        "e.g. `Upbeat tropical music, summer energy, beach party vibes` (shown in event info)", optional=True)
    if v == "TIMEOUT": await ctx.send("❌ Timed out."); return
    vibe_description = v

    v = await _ask_step(ctx,
        "**[12/19] End announcement** — what should the bot say when the event ENDS?\n"
        "e.g. `Summer Splash has ended! Thanks for joining everyone! 🌊` (or skip)", optional=True)
    if v == "TIMEOUT": await ctx.send("❌ Timed out."); return
    end_announcement = v

    # ── Step 4 — Gameplay ─────────────────────────────────────────────────────
    v = await _ask_step(ctx,
        "**[13/19] Quiz topics** — what topics should quizzes use during this event?\n"
        "Comma separated e.g. `summer activities, beach, tropical animals` (or skip to use mood default)", optional=True)
    if v == "TIMEOUT": await ctx.send("❌ Timed out."); return
    quiz_topics = [t.strip() for t in v.split(",")] if v else []

    v = await _ask_step(ctx,
        "**[14/19] Token reward per activity** — how many event tokens do players earn per quiz/game win?\n"
        "e.g. `5` (default is 3)", optional=True)
    if v == "TIMEOUT": await ctx.send("❌ Timed out."); return
    try: token_reward = int(v) if v else 3
    except Exception: token_reward = 3

    v = await _ask_step(ctx,
        "**[15/19] Daily special command** — which special command unlocks during this event?\n"
        "Options: `advent` `findegg` `trickortreat` or type `none`", optional=True)
    if v == "TIMEOUT": await ctx.send("❌ Timed out."); return
    special_cmd = v.lower() if v and v.lower() in ("advent","findegg","trickortreat") else None

    # ── Step 5 — Shop ─────────────────────────────────────────────────────────
    # Step 16 is the shop items collection
    await ctx.send("**[16/19] Shop items** — next you'll add items one by one.")
    shop_items = await _ask_shop_items(ctx)

    # ── Step 6 — Scheduling ───────────────────────────────────────────────────
    v = await _ask_step(ctx,
        "**[17/19] Repeat** — how often does this event repeat?\n"
        "Options: `once` `weekly` `monthly` `yearly`")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    repeat = v.lower() if v and v.lower() in ("once","weekly","monthly","yearly") else "once"

    v = await _ask_step(ctx,
        "**[18/19] Auto-announce** — should the bot automatically post the announcement at start time?\n"
        "Type `yes` or `no`")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    auto_announce = bool(v) and v.lower().startswith("y")

    v = await _ask_step(ctx,
        "**[19/19] Start a live countdown?** — should the bot show a countdown to this event in the news channel?\n"
        "Type `yes` or `no`")
    if cancelled(v): await ctx.send("❌ Cancelled."); return
    do_countdown = bool(v) and v.lower().startswith("y")

    # ── AI Enhancement (optional) ─────────────────────────────────────────────
    await ctx.send("⏳ Processing your event" + (" — AI enhancing..." if use_ai else "..."))

    if use_ai:
        enhancement_prompt = (
            f"Enhance this Discord server event for ＮｅｗＮｅｗｓ™. "
            f"Make the texts more exciting, add emojis naturally, keep the same meaning. "
            f"Return as JSON with keys: tagline, description, announcement_text, vc_announcement, end_announcement, vibe_description.\n"
            f"Original data:\n"
            f"tagline: {tagline}\n"
            f"description: {description}\n"
            f"announcement_text: {announcement_text}\n"
            f"vc_announcement: {vc_announcement or 'none'}\n"
            f"end_announcement: {end_announcement or 'none'}\n"
            f"vibe_description: {vibe_description or 'none'}"
        )
        ok_resp = await ai(enhancement_prompt, max_tokens=600)
        try:
            import json as _json
            clean = re.sub(r'```json|```','', ok_resp).strip()
            enhanced = _json.loads(clean)
            tagline          = enhanced.get("tagline", tagline)
            description      = enhanced.get("description", description)
            announcement_text = enhanced.get("announcement_text", announcement_text)
            if vc_announcement:
                vc_announcement  = enhanced.get("vc_announcement", vc_announcement)
            if end_announcement:
                end_announcement = enhanced.get("end_announcement", end_announcement)
            if vibe_description:
                vibe_description = enhanced.get("vibe_description", vibe_description)
            await ctx.send("🤖 AI enhanced your event texts!")
        except Exception:
            await ctx.send("⚠️ AI enhancement failed — using your original texts.")

    # ── Register custom mood if created ──────────────────────────────────────
    if custom_mood_data:
        MOOD_DATA[mood_choice] = custom_mood_data
        if shop_items:
            EVENT_SHOP_TEMPLATES[mood_choice] = shop_items
        await ctx.send(f"🎨 Custom mood `{mood_choice}` registered for this session!")

    # ── Build and save event ──────────────────────────────────────────────────
    event_data = {
        "name":              name,
        "tagline":           tagline,
        "description":       description,
        "start":             start_dt_str,
        "end":               end_dt_str,
        "host":              host,
        "mood":              mood_choice,
        "custom_mood":       custom_mood_data,
        "bot_activity":      bot_activity,
        "announcement_text": announcement_text,
        "vc_announcement":   vc_announcement,
        "vibe_description":  vibe_description,
        "end_announcement":  end_announcement,
        "quiz_topics":       quiz_topics,
        "token_reward":      token_reward,
        "special_cmd":       special_cmd,
        "shop_items":        shop_items,
        "repeat":            repeat,
        "auto_announce":     auto_announce,
        "do_countdown":      do_countdown,
        "created_by":        creator,
        "created_at":        uk_now().isoformat(),
        "guild_id":          gid,
        "ai_enhanced":       use_ai,
    }
    _ce_save(name, event_data)

    # ── Preview embed ─────────────────────────────────────────────────────────
    mdata   = MOOD_DATA.get(mood_choice, MOOD_DATA["normal"])
    preview = discord.Embed(
        title=f"{mdata['emoji']} Event Created: {name}",
        description=f"*{tagline}*\n\n{description[:300]}{'…' if len(description)>300 else ''}",
        color=mdata.get("color", 0x3498db), timestamp=uk_now())
    preview.add_field(name="📅 Schedule",
        value=(f"Start: `{start_dt_str}`\n"
               f"End: `{end_dt_str or 'Not set'}`\n"
               f"Repeat: `{repeat}`"), inline=True)
    preview.add_field(name="🎭 Theme",
        value=(f"Mood: `{mood_choice}`\n"
               f"Activity: `{bot_activity[:50]}`\n"
               f"Vibe: `{(vibe_description or 'Not set')[:40]}`"), inline=True)
    preview.add_field(name="🎮 Gameplay",
        value=(f"Token reward: `{token_reward}` per win\n"
               f"Special cmd: `!{special_cmd}`" if special_cmd else f"Token reward: `{token_reward}` per win\nSpecial cmd: `none`"),
        inline=True)
    preview.add_field(name="🛍️ Shop items", value=str(len(shop_items)), inline=True)
    preview.add_field(name="🤖 AI enhanced", value="Yes ✅" if use_ai else "No", inline=True)
    preview.add_field(name="📢 Auto-announce", value="Yes ✅" if auto_announce else "No", inline=True)
    preview.add_field(name="⏳ Countdown", value="Yes ✅" if do_countdown else "No", inline=True)
    preview.add_field(name="👤 Host", value=host, inline=True)
    preview.set_footer(text=f"Use `!runevent {name}` to start · `!listevents` to see all · ＮｅｗＮｅｗｓ™")
    await ctx.send(embed=preview)
    await send_mcc(gid, embed=discord.Embed(
        title=f"📋 New Custom Event Saved: {name}",
        description=f"Created by {ctx.author} | Use `!runevent {name}` to start it.",
        color=0x2ecc71, timestamp=uk_now()))


@bot.command(name="runevent")
async def cmd_runevent(ctx, *, name: str = ""):
    """Start a saved custom event. BC/MCC only.
    Usage: !runevent <event name>"""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    if not name: await ctx.send("Usage: `!runevent <event name>` · See all with `!listevents`"); return

    ev = _ce_get(name)
    if not ev:
        await ctx.send(f"❌ No event named `{name}`. Use `!listevents` to see saved events."); return

    gid   = ctx.guild.id
    mdata = MOOD_DATA.get(ev.get("mood","normal"), MOOD_DATA["normal"])

    # Register custom mood if it was a custom one
    if ev.get("custom_mood"):
        MOOD_DATA[ev["mood"]] = ev["custom_mood"]

    # Set mood and event in event.json
    d = _eread()
    d["mood"]  = ev.get("mood","normal")
    d["event"] = ev.get("mood","normal")
    d["event_tokens"] = {}
    d["egg_claims"]   = {}
    d["trick_claims"] = {}
    d["song_submissions"] = []
    # Load shop items if any
    if ev.get("shop_items"):
        d["event_shop"] = ev["shop_items"]
        EVENT_SHOP_TEMPLATES[ev["mood"]] = ev["shop_items"]
    _ewrite(d)

    # Update bot activity
    activity = ev.get("bot_activity") or mdata.get("presence","📡 Broadcasting ＮｅｗＮｅｗｓ™")
    await bot.change_presence(activity=discord.Game(name=activity))

    # Post announcement to news channel
    nc = bot.get_channel(get_news_ch(gid))
    if nc and ev.get("announcement_text"):
        embed = discord.Embed(
            title=f"{mdata['emoji']} {ev['name']} — Event Started!",
            description=(f"*{ev.get('tagline','')}*\n\n{ev.get('announcement_text','')}"),
            color=mdata.get("color", 0x3498db), timestamp=uk_now())
        embed.add_field(name="📅 Schedule",
            value=f"Start: `{ev.get('start','?')}`\nEnd: `{ev.get('end','TBD')}`", inline=True)
        if ev.get("vibe_description"):
            embed.add_field(name="🎵 Vibe", value=ev["vibe_description"][:100], inline=True)
        embed.add_field(name="🎮 Token reward", value=f"`{ev.get('token_reward',3)}` per win", inline=True)
        embed.add_field(name="👤 Host", value=ev.get("host","?"), inline=True)
        if ev.get("special_cmd"):
            embed.add_field(name="⚡ Special command", value=f"`!{ev['special_cmd']}`", inline=True)
        embed.set_footer(text=f"Created by {ev.get('created_by','?')} | ＮｅｗＮｅｗｓ™")
        await nc.send("@here", embed=embed, allowed_mentions=discord.AllowedMentions(everyone=True))

    # Start countdown if requested
    if ev.get("do_countdown") and ev.get("start") and nc:
        try:
            start_parts = ev["start"].split()
            if len(start_parts) >= 2:
                target_dt = _parse_countdown_dt(start_parts[0], start_parts[1])
                if target_dt and target_dt > uk_now():
                    cd = _read(COUNTDOWN_FILE)
                    msg_id_holder = [None]
                    c_embed = discord.Embed(
                        title=f"⏳ COUNTDOWN: {ev['name']}",
                        description=f"{ev.get('tagline','')}",
                        color=mdata.get("color",0x3498db), timestamp=uk_now())
                    c_msg = await nc.send(embed=c_embed)
                    cd[str(gid)] = {
                        "title": ev["name"], "description": ev.get("tagline",""),
                        "target": target_dt.isoformat(), "channel_id": nc.id,
                        "message_id": c_msg.id, "date_str": start_parts[0],
                        "time_str": start_parts[1], "interval_mins": 60
                    }
                    _write(COUNTDOWN_FILE, cd)
        except Exception as e:
            log.warning("runevent countdown error: %s", e)

    # Speak in VC if requested
    if ev.get("vc_announcement"):
        vc_ch = bot.get_channel(get_vc_ch(gid))
        if vc_ch and isinstance(vc_ch, discord.VoiceChannel):
            try:
                vc = await asyncio.wait_for(vc_ch.connect(), timeout=15)
                await _speak(vc, ev["vc_announcement"], lang=_get_server_lang(gid))
            except Exception as e:
                log.warning("runevent vc error: %s", e)

    _track_announcement(gid, "event", f"{ev['name']} started")
    await ctx.send(f"✅ Event **{ev['name']}** started! Mood set, announcement posted.")
    await send_mcc(gid, f"🎉 Event `{ev['name']}` started by {ctx.author}")


@bot.command(name="listevents")
async def cmd_listevents(ctx):
    """List all saved custom event templates. BC/MCC/QA."""
    if not valid_guild(ctx.guild): return
    events = _ce_list()
    if not events:
        await ctx.send("📭 No custom events saved yet. Use `!addevent` to create one."); return
    embed = discord.Embed(title="📅 Saved Custom Events", color=0x9b59b6, timestamp=uk_now())
    for ev_name, ev in list(events.items())[:15]:
        mdata = MOOD_DATA.get(ev.get("mood","normal"), MOOD_DATA["normal"])
        embed.add_field(
            name=f"{mdata['emoji']} {ev.get('name', ev_name)}",
            value=(f"*{ev.get('tagline','No tagline')}*\n"
                   f"📅 `{ev.get('start','?')}` | 🔁 `{ev.get('repeat','once')}`\n"
                   f"👤 {ev.get('host','?')} | 🛍️ {len(ev.get('shop_items',[]))} items\n"
                   f"`!runevent {ev.get('name', ev_name)}`"),
            inline=False)
    embed.set_footer(text="!runevent <name> · !deleteevent <name> · !addevent to create | ＮｅｗＮｅｗｓ™")
    await ctx.send(embed=embed)


@bot.command(name="deleteevent")
async def cmd_deleteevent(ctx, *, name: str = ""):
    """Delete a saved custom event template. BC/MCC only."""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    if not is_owner_or_admin(ctx.author): await ctx.send("❌ Admins only."); return
    if not name: await ctx.send("Usage: `!deleteevent <event name>`"); return
    if _ce_delete(name):
        await ctx.send(f"✅ Event `{name}` deleted.")
        await send_mcc(ctx.guild.id, f"🗑️ Custom event `{name}` deleted by {ctx.author}")
    else:
        await ctx.send(f"❌ No event named `{name}`. Use `!listevents` to see saved events.")


@bot.command(name="eventinfo")
async def cmd_eventinfo(ctx, *, name: str = ""):
    """Show full details of a saved custom event. BC/MCC/QA."""
    if not valid_guild(ctx.guild): return
    if not name: await ctx.send("Usage: `!eventinfo <event name>`"); return
    ev = _ce_get(name)
    if not ev:
        await ctx.send(f"❌ No event named `{name}`. Use `!listevents` to see all."); return
    mdata = MOOD_DATA.get(ev.get("mood","normal"), MOOD_DATA["normal"])
    e = discord.Embed(
        title=f"{mdata['emoji']} {ev['name']}",
        description=f"*{ev.get('tagline','')}*\n\n{ev.get('description','')[:400]}",
        color=mdata.get("color",0x3498db), timestamp=uk_now())
    e.add_field(name="📅 Start",       value=ev.get("start","?"),           inline=True)
    e.add_field(name="🏁 End",         value=ev.get("end","TBD"),           inline=True)
    e.add_field(name="🔁 Repeat",      value=ev.get("repeat","once"),       inline=True)
    e.add_field(name="👤 Host",        value=ev.get("host","?"),            inline=True)
    e.add_field(name="🎭 Mood",        value=ev.get("mood","normal"),       inline=True)
    e.add_field(name="🎮 Token reward",value=str(ev.get("token_reward",3)), inline=True)
    e.add_field(name="⚡ Special cmd", value=f"!{ev['special_cmd']}" if ev.get("special_cmd") else "none", inline=True)
    e.add_field(name="🛍️ Shop items",  value=str(len(ev.get("shop_items",[]))), inline=True)
    e.add_field(name="📢 Auto-announce",value="Yes" if ev.get("auto_announce") else "No", inline=True)
    e.add_field(name="⏳ Countdown",   value="Yes" if ev.get("do_countdown") else "No", inline=True)
    e.add_field(name="🤖 AI enhanced", value="Yes" if ev.get("ai_enhanced") else "No", inline=True)
    if ev.get("vibe_description"):
        e.add_field(name="🎵 Vibe", value=ev["vibe_description"][:100], inline=False)
    if ev.get("announcement_text"):
        e.add_field(name="📣 Announcement preview",
            value=ev["announcement_text"][:200]+"…" if len(ev["announcement_text"])>200 else ev["announcement_text"],
            inline=False)
    if ev.get("vc_announcement"):
        e.add_field(name="🎙️ VC says", value=ev["vc_announcement"][:100], inline=False)
    e.set_footer(text=f"Created by {ev.get('created_by','?')} | ＮｅｗＮｅｗｓ™")
    await ctx.send(embed=e)


# ── Auto-run scheduled custom events ──────────────────────────────────────────
@tasks.loop(minutes=1)
async def custom_event_scheduler():
    """Check every minute if any saved custom event should auto-start."""
    now = uk_now()
    events = _ce_list()
    for ev_name, ev in events.items():
        if not ev.get("auto_announce"): continue
        start_str = ev.get("start","")
        try:
            parts = start_str.split()
            if len(parts) < 2: continue
            target = _parse_countdown_dt(parts[0], parts[1])
            if not target: continue
            # Fire if within the current minute
            diff = abs((target.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)).total_seconds())
            if diff > 60: continue
            # Already fired today? Check last_run
            last = ev.get("last_run","")
            today = now.strftime("%Y-%m-%d %H:%M")
            if last == today: continue
            # Update last_run
            d = _ce_read(); d["events"][ev_name]["last_run"] = today; _ce_write(d)
            # Fire for each guild this event belongs to
            gid = ev.get("guild_id")
            if not gid or not bot.get_guild(gid): continue
            # Simulate running the event
            guild = bot.get_guild(gid)
            if not guild: continue
            nc = bot.get_channel(get_news_ch(gid))
            mdata = MOOD_DATA.get(ev.get("mood","normal"), MOOD_DATA["normal"])
            if nc and ev.get("announcement_text"):
                embed = discord.Embed(
                    title=f"{mdata['emoji']} {ev['name']} — Starting NOW!",
                    description=(f"*{ev.get('tagline','')}*\n\n{ev.get('announcement_text','')}"),
                    color=mdata.get("color",0x3498db), timestamp=uk_now())
                await nc.send("@here", embed=embed,
                              allowed_mentions=discord.AllowedMentions(everyone=True))
            log.info("Auto-started event: %s for guild %s", ev_name, gid)
        except Exception as e:
            log.error("custom_event_scheduler error for %s: %s", ev_name, e)

# ── !helpevent ────────────────────────────────────────────────────────────────
@bot.command(name="helpevent")
async def cmd_helpevent(ctx, *, flag: str = ""):
    """Full event system help. BC/MCC only. Add 'dm' to also send to DMs."""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_BC | ALL_MCC: return
    d      = _eread()
    event  = d.get("event")
    mood   = d.get("mood", "normal")
    mdata  = MOOD_DATA.get(event or mood, MOOD_DATA["normal"])

    # Build the complete keyword list grouped by type from MOOD_DATA
    mood_only_keys   = []  # moods with no event shop template
    event_keys       = []  # moods that also have an event shop
    for k, v in MOOD_DATA.items():
        if k in EVENT_SHOP_TEMPLATES:
            event_keys.append(f"`{k}` {v['emoji']}")
        else:
            mood_only_keys.append(f"`{k}` {v['emoji']}")

    e1 = discord.Embed(
        title=f"{mdata['emoji']} Event & Mood System — Full Guide",
        description=(f"**Current mood:** {mdata['label']} | **Active event:** {event or 'None'}\n"
                     f"Mood affects: bot presence, quiz topics, news style, openings."),
        color=mdata["color"])
    e1.add_field(name="🎭 Commands (Admin)",
        value=("`!setmood <keyword>` — set mood theme (no shop, just style change)\n"
               "`!setevent <keyword>` — start full event (shop, tokens, special commands)\n"
               "`!endevent` — end event, post final leaderboard\n"
               "`!addeventitem Name | Price | Desc` — add custom item to event shop\n"
               "`!giveeventtokens @user <amt>` — give event tokens manually"),
        inline=False)
    e1.add_field(name="🎫 Mood-only keywords (style change, no shop)",
        value=" · ".join(mood_only_keys) or "None",
        inline=False)
    e1.add_field(name="🎉 Event keywords (shop + special commands)",
        value=" · ".join(event_keys) or "None",
        inline=False)
    e1.add_field(name="🛍️ Shop Commands (during active event)",
        value=("`!eventshop` — browse items · `!buyevent <ID>` — purchase\n"
               "`!eventbalance [@user]` — check tokens · `!eventleaderboard` — top holders\n"
               "`!convertevent <amt>` — convert 2 event tokens → 1 normal token"),
        inline=False)
    await ctx.send(embed=e1)

    e2 = discord.Embed(title=f"{mdata['emoji']} Special Event Commands", color=mdata["color"])
    e2.add_field(name="🎄 Christmas (`christmas` / `december`)",
        value="`!advent` — daily reward Dec 1–25 (5–25 🎟️, streak bonus at 7 days)",
        inline=False)
    e2.add_field(name="🎃 Halloween (`halloween`)",
        value="`!trickortreat` — daily 50/50: tokens or neg tokens",
        inline=False)
    e2.add_field(name="🐣 Easter (`easter`)",
        value="`!findegg` — daily egg hunt: plain/chick/golden/rainbow/diamond egg",
        inline=False)
    e2.add_field(name="🎵 Music (`music`)",
        value=("`!submitsong Artist - Song` — enter your song\n"
               "`!songvote` — admin starts the poll vote"),
        inline=False)
    e2.add_field(name="🎮 Game Night (`gamenight` / `game` / `gaming`)",
        value=("`!challenge @user` — start a quiz battle\n"
               "`!acceptchallenge <ID>` — accept a challenge\n"
               "`!quizanswer 1 A 2 B 3 C` — answer the battle quiz\n"
               "`!equiz [topic]` — event-themed quiz"),
        inline=False)
    e2.add_field(name="💡 Earning Event Tokens 🎟️",
        value=("Daily special commands (!advent, !findegg, !trickortreat)\n"
               "Winning quiz/game battles · Admin grants via `!giveeventtokens`"),
        inline=False)
    e2.set_footer(text="ＮｅｗＮｅｗｓ™ Events | Built by Den")
    await ctx.send(embed=e2)

    if flag.strip().lower() == "dm":
        try:
            await ctx.author.send(embed=e1)
            await ctx.author.send(embed=e2)
            await ctx.send("📬 Also sent to your DMs!", delete_after=5)
        except Exception:
            pass

# ── !giveeventtokens ──────────────────────────────────────────────────────────
@bot.command(name="giveeventtokens")
async def cmd_giveeventtokens(ctx, member: discord.Member = None, amount: str = "0"):
    if not valid_guild(ctx.guild) or not is_owner_or_admin(ctx.author):
        await ctx.send("❌ Admins only."); return
    if not member: await ctx.send("Usage: `!giveeventtokens @user <amount>`"); return
    if not amount.lstrip("-").isdigit(): await ctx.send("Amount must be a number."); return
    amt = int(amount)
    add_event_tokens(member.id, amt)
    sign = "+" if amt >= 0 else ""
    await ctx.send(f"🎟️ {sign}{amt} event tokens → {member.mention}. Balance: {get_event_tokens(member.id)} 🎟️")
    await send_mcc(ctx.guild.id, f"🎟️ {ctx.author} gave {sign}{amt} event tokens to {member}")

# ── Patch !quiz to use event theme when active ────────────────────────────────
# Override quiz to use mood topic when event is active
_original_quiz = None  # store original for reference

@bot.command(name="equiz")
async def cmd_equiz(ctx, *, topic: str = ""):
    """Event-themed quiz — auto-picks topic based on current mood/event."""
    if not valid_guild(ctx.guild) or ctx.channel.id not in ALL_QA | ALL_BC | ALL_MCC: return
    mdata  = get_mood(ctx.guild.id)
    etopic = topic or random.choice(mdata["topics"])
    msg    = await ctx.send(f"⚙️ Generating {mdata['emoji']} {mdata['label']} quiz… 🧠")
    result = await ai(
        f"Create a fun 3-question multiple choice quiz about: {etopic}. "
        f"Format clearly: Q1: ... A) ... B) ... C) ... D) ... ANSWERS: 1-X 2-X 3-X",
        max_tokens=400)
    p = _sf("quiz", ctx.guild.id); d = _read(p)
    d[str(ctx.author.id)] = {"quiz": result, "topic": etopic}
    _write(p, d)
    await msg.edit(content=f"{mdata['emoji']} **{mdata['label']} Quiz: {etopic}**\n\n{result}\n\n"
                           f"Use `!quizanswer 1 A 2 B 3 C` to answer all at once!")

# ── on_ready patch: ensure event file exists ──────────────────────────────────
# (called in on_ready below)

# ── on_ready ───────────────────────────────────────────────────────────────────
@bot.event
async def on_ready():
    log.info("Logged in as %s (ID: %s)", bot.user, bot.user.id)
    # Ensure data files exist for both servers
    for gid in (SERVER_ID, SERVER2_ID):
        _ensure(_sf("memory",  gid), {"facts":[]})
        _ensure(_sf("tokens",  gid), {"users":{}})
        _ensure(_sf("games",   gid), {})
        _ensure(_sf("letters", gid), {"letters":[]})
        _ensure(_sf("quiz",    gid), {})
    try:
        await tree.sync(guild=discord.Object(id=SERVER_ID))
        await tree.sync(guild=discord.Object(id=SERVER2_ID))
        await tree.sync()
        log.info("Slash commands synced for both servers.")
    except Exception as e:
        log.error("Slash sync error: %s", e)
    if not autonews_task.is_running():           autonews_task.start()
    if not backup_task.is_running():             backup_task.start()
    if not credit_tick.is_running():             credit_tick.start()
    if not daily_recommendation_task.is_running(): daily_recommendation_task.start()
    if not reminder_check.is_running():          reminder_check.start()
    if not birthday_check.is_running():          birthday_check.start()
    if not countdown_task.is_running():          countdown_task.start()
    if not realtimenews_task.is_running():       realtimenews_task.start()
    if not custom_event_scheduler.is_running():  custom_event_scheduler.start()
    # Restore mood/event presence after restart
    try:
        d = _eread()
        event    = d.get("event")
        mood_key = d.get("mood", "normal")
        active   = event or mood_key
        mdata    = MOOD_DATA.get(active, MOOD_DATA["normal"])
        presence = mdata.get("presence", "📡 Broadcasting ＮｅｗＮｅｗｓ™")
        await bot.change_presence(activity=discord.Game(name=presence))
        if event:
            log.info("Restored event: %s | mood: %s | presence: %s", event, mood_key, presence)
        elif mood_key and mood_key != "normal":
            log.info("Restored mood: %s | presence: %s", mood_key, presence)
        else:
            log.info("Normal mode — presence: %s", presence)
    except Exception as e:
        log.error("Presence restore error: %s", e)
        await bot.change_presence(activity=discord.Game(name="📡 Broadcasting ＮｅｗＮｅｗｓ™"))
    for mcc_id in (MCC_CH, MCC2_CH):
        ch = bot.get_channel(mcc_id)
        if ch:
            try:
                d = _eread()
                ev = d.get("event"); mk = d.get("mood","normal")
                mood_note = f" | 🎭 Mood: `{mk}`" if mk and mk != "normal" else ""
                event_note = f" | 🎉 Event: `{ev}`" if ev else ""
                await ch.send(f"🟢 **ＮｅｗＮｅｗｓ™ online!**\n"
                              f"Bot: {bot.user} | {uk_now().strftime('%Y-%m-%d %H:%M')} UTC\n"
                              f"🤖 AI: OpenRouter → Groq → HuggingFace\n"
                              f"📷 Photos: Unsplash | Per-server data: ✅{mood_note}{event_note}")
            except: pass
    # NOTE: do NOT call change_presence again here — it would overwrite the restored mood/event presence

# ── Run ────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("ERROR: DISCORD_TOKEN missing. Add it to your .env file.")
    else:
        bot.run(DISCORD_TOKEN)