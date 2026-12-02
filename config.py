"""
LINKUP configuration.

Every setting the host might want to change lives here. Some can also be set
with an environment variable, for example (PowerShell):

    $env:LINKUP_MAX_FILE_MB = "100"
    python app.py
"""

import os
from pathlib import Path

# --- Network ---------------------------------------------------------------
# "0.0.0.0" = listen on every network interface of this computer, so other
# laptops on the same Wi-Fi can connect. ("127.0.0.1" would only allow this PC.)
HOST = "0.0.0.0"
PORT = int(os.environ.get("LINKUP_PORT", "5000"))

# LINKUP is meant for a local network. Requests from public internet addresses
# are refused. Only set LINKUP_ALLOW_PUBLIC=1 if your college LAN really hands
# out public IP addresses to laptops.
ALLOW_PUBLIC_CLIENTS = os.environ.get("LINKUP_ALLOW_PUBLIC") == "1"

# Every time the server starts, the chat is empty again (messages, reactions and
# shared files are removed). Set LINKUP_KEEP_HISTORY=1 to keep them between runs.
RESET_ON_START = os.environ.get("LINKUP_KEEP_HISTORY") != "1"

# --- Folders ---------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
# LINKUP_HOME moves data/uploads/logs somewhere else (handy for testing).
STORAGE_DIR = Path(os.environ.get("LINKUP_HOME") or BASE_DIR)
DATA_DIR = STORAGE_DIR / "data"
UPLOAD_DIR = STORAGE_DIR / "uploads"
LOG_DIR = STORAGE_DIR / "logs"
DATABASE_PATH = DATA_DIR / "linkup.db"

# --- Limits ----------------------------------------------------------------
MAX_USERNAME_LENGTH = 20
MAX_MESSAGE_LENGTH = 2000
MAX_FILE_SIZE_MB = int(os.environ.get("LINKUP_MAX_FILE_MB", "25"))
MAX_FILE_SIZE = MAX_FILE_SIZE_MB * 1024 * 1024
HISTORY_LIMIT = 100          # messages sent to a user who joins
FILE_LIST_LIMIT = 500        # newest files shown in "Shared Files"
SEARCH_LIMIT = 50

# --- Allowed values --------------------------------------------------------
# Avatars are drawn with CSS: a colour gradient plus the user's initials. Each id
# below matches a  .avatar[data-avatar="..."]  rule in static/css/style.css.
AVATARS = ("violet", "blue", "pink", "orange", "teal", "green",
           "amber", "red", "indigo", "cyan", "lime", "rose")
DEFAULT_AVATAR = AVATARS[0]

REACTIONS = ("👍", "❤️", "😂", "👏", "🔥")

# Only these file types can be uploaded. Programs and scripts that run on a
# double-click (.exe, .bat, .msi, .ps1, .vbs, .js, .html ...) are left out on purpose.
FILE_CATEGORIES = {
    "image": ("jpg", "jpeg", "png", "gif", "webp", "bmp"),
    "pdf": ("pdf",),
    "document": ("doc", "docx", "odt", "rtf", "txt", "md"),
    "spreadsheet": ("xls", "xlsx", "ods", "csv"),
    "presentation": ("ppt", "pptx", "odp"),
    "archive": ("zip", "rar", "7z", "tar", "gz"),
    "audio": ("mp3", "wav", "ogg", "m4a"),
    "video": ("mp4", "mkv", "mov", "avi", "webm"),
    "code": ("py", "c", "cpp", "h", "java", "json", "xml", "ipynb", "pkt", "pcap", "pcapng"),
}
EXTENSION_CATEGORY = {
    extension: category
    for category, extensions in FILE_CATEGORIES.items()
    for extension in extensions
}
