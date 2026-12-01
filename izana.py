
import socket
import sys
import asyncio
import logging
import logging.handlers
import os

import discord
from dotenv import load_dotenv

# ==========================================
# SINGLE INSTANCE LOCK
# ==========================================

_INSTANCE_PORT = 47653
_instance_lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

try:
    _instance_lock.bind(("127.0.0.1", _INSTANCE_PORT))
except OSError:
    print("Bot is already running on this PC. Exiting.")
    sys.exit(1)


# ==========================================
# ENVIRONMENT CONFIGURATION
# ==========================================

load_dotenv()

from core import config
from core.bot import AmythicalBot


# ==========================================
# LOGGING
# ==========================================

def setup_logging():
    os.makedirs("logs", exist_ok=True)

    log_format = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
    )

    file_handler = logging.handlers.RotatingFileHandler(
        "logs/bot.log",
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(log_format)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(log_format)

    root = logging.getLogger()
    root.setLevel(logging.INFO)

    if not root.handlers:
        root.addHandler(file_handler)
        root.addHandler(console_handler)


# ==========================================
# MAIN BOT STARTUP
# ==========================================

async def main():
    setup_logging()

    log = logging.getLogger("Eyrie")

    token = os.getenv("DISCORD_TOKEN")

    if not token:
        raise SystemExit(
            "DISCORD_TOKEN missing. Please check your .env file."
        )

    if config.DEV_GUILD_ID:
        log.warning(
            "DEV_GUILD_ID is configured. "
            "Make sure guild-specific sync is disabled "
            "if you want global commands only."
        )

    log.info("Starting Eyrie Bot...")

    async with AmythicalBot() as bot:

        try:
            await bot.start(token)

        except discord.LoginFailure:
            raise SystemExit(
                "Invalid bot token. Reset it in the Discord Developer Portal "
                "and update DISCORD_TOKEN in your .env file."
            )

        except discord.PrivilegedIntentsRequired:
            raise SystemExit(
                "Enable Server Members Intent and Message Content Intent "
                "in the Discord Developer Portal under the Bot tab."
            )

        except discord.HTTPException:
            log.exception("Discord HTTP error occurred while starting the bot.")
            raise

        except Exception:
            log.exception("Unexpected error occurred while running the bot.")
            raise


# ==========================================
# ENTRY POINT
# ==========================================

if __name__ == "__main__":
    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        print("Bot stopped.")

    except Exception:
        logging.getLogger("amythical").exception(
            "Bot terminated because of an unexpected error."
        )
