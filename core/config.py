import os

DEFAULT_PREFIX = os.getenv("DEFAULT_PREFIX", "?")

OWNER_IDS = {
    int(x)
    for x in os.getenv("OWNER_IDS", "").replace(" ", "").split(",")
    if x.isdigit()
}

DB_PATH = os.getenv("DB_PATH", "data/bot.db")

DEV_GUILD_ID = int(os.getenv("DEV_GUILD_ID") or 0)

SYNC_ON_START = (
    os.getenv("SYNC_ON_START", "true").lower() == "true"
)

SYNC_GLOBAL = (
    os.getenv("SYNC_GLOBAL", "true").lower() == "true"
)