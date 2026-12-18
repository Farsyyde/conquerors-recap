"""Settings for the Wraeclast war recap pipeline.

Everything can be overridden with environment variables, so the same code
runs on a laptop, a VPS or a container without edits. No secrets live here:
the feed is public and needs no key.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FEED_URL = os.environ.get(
    "WAR_FEED_URL",
    "https://web.poecdn.com/api/endgame-castles/Conquerors%20of%20Wraeclast",
)

# One poll every 5 minutes is the most we ever ask for, as agreed for this
# project. The live feed sent Cache-Control: max-age=29 when checked, so its
# cache allows faster polling, but we stay at 300 seconds to keep load on
# GGG's servers low. Never lower this below 300.
POLL_SECONDS = max(300, int(os.environ.get("WAR_POLL_SECONDS", "300")))

# Identify the project honestly. Set WAR_CONTACT to a URL or handle so GGG
# can reach the operator if they ever need to.
CONTACT = os.environ.get("WAR_CONTACT", "")
USER_AGENT = "wraeclast-war-recap/0.1 (unofficial fan project" + (
    f"; {CONTACT})" if CONTACT else ")"
)

DB_PATH = Path(os.environ.get("WAR_DB", ROOT / "data" / "war.sqlite3"))
OUT_DIR = Path(os.environ.get("WAR_OUT", ROOT / "out"))

FAN_LABEL = "Unofficial fan project. Not affiliated with Grinding Gear Games."

# Working channel name, shown in every frame header. Change it here.
CHANNEL_NAME = os.environ.get("WAR_CHANNEL_NAME", "Wraeclast War Room")

FACTIONS = ["Karui", "Maraketh", "Ezomyte"]
