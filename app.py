"""
LINKUP - Offline LAN Messenger (SERVER)
=======================================
Computer Networks and Communication (CNC) mini project.

    Browsers on other laptops (clients)
            |   HTTP        : load the page, upload and download files
            |   Socket.IO   : instant messages, online list, typing, reactions
            v
    This program on ONE laptop (server), listening on 0.0.0.0:5000

HOW A BROWSER CONNECTS
  1. The user types http://<server-IP>:5000. The IP address finds the server
     laptop on the LAN; the port number (5000) finds this program on it.
  2. The browser opens a TCP connection to that IP and port and sends the HTTP
     request "GET /". We answer with the page, then it fetches the CSS and JS.
  3. The JavaScript calls io(). Socket.IO is NOT a separate transport protocol:
     it is a messaging layer that runs over HTTP long-polling at first and then
     upgrades to a WebSocket (both run over TCP/IP). If a WebSocket cannot be
     opened, it keeps using long-polling.

Clients never talk to each other directly. Everything goes through this server.
"""

import argparse
import ipaddress
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from logging.handlers import RotatingFileHandler

from flask import Flask, abort, jsonify, render_template, request, send_from_directory
from flask_socketio import SocketIO, emit, join_room
from werkzeug.exceptions import HTTPException

import config
import database

log = logging.getLogger("linkup")

app = Flask(__name__)
# Refuse request bodies bigger than one file (+1 MB for the multipart wrapping).
app.config["MAX_CONTENT_LENGTH"] = config.MAX_FILE_SIZE + 1024 * 1024

# async_mode="threading": works on Windows without extra servers (simple-websocket
# provides WebSocket support). By default only pages served by THIS server may
# open a Socket.IO connection (same-origin), whatever IP address was used.
# ping_interval / ping_timeout: how quickly a vanished client is noticed.
socketio = SocketIO(
    app,
    async_mode="threading",
    ping_interval=10,
    ping_timeout=10,
    max_http_buffer_size=100_000,   # chat events are small; files go over HTTP
)

CHAT_ROOM = "chat"                  # only users who have joined are in this room
START_TIME = time.time()

# ---------------------------------------------------------------------------
# Online users
# ---------------------------------------------------------------------------
# HOW THE ONLINE LIST IS MAINTAINED
#   Every Socket.IO connection has a unique id called "sid". After a user joins
#   we store sid -> user details here. When the connection ends we delete the
#   entry and send the new list to everybody.
online_users = {}                   # sid -> {"username", "avatar", "client_id", "token"}
users_lock = threading.Lock()
# Held while saving + broadcasting, so every screen receives messages in the same order.
message_lock = threading.Lock()

# Filled in by main(); used by the network information panel.
server_info = {"ip": None, "port": config.PORT}


# ===========================================================================
# Validation helpers - never trust data sent by a browser
# ===========================================================================
def clean_username(value):
    """Return a tidy username, or None if it is not acceptable."""
    if not isinstance(value, str):
        return None
    name = " ".join(value.split())          # trim and collapse spaces
    if not name or len(name) > config.MAX_USERNAME_LENGTH:
        return None
    # Letters (L), accents/vowel signs (M), numbers (N), space and a few symbols.
    if not all(unicodedata.category(c)[0] in "LMN" or c in " _.-'" for c in name):
        return None
    if name.casefold() in ("system", "linkup"):
        return None
    return name


def clean_avatar(value):
    """Only avatars from the fixed list in config.py are accepted."""
    return value if value in config.AVATARS else config.DEFAULT_AVATAR


def clean_message(value):
    """Keep new lines and emoji; remove other control characters. None if invalid."""
    if not isinstance(value, str):
        return None
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(
        c for c in text
        if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cs")
    ).strip()
    if not text or len(text) > config.MAX_MESSAGE_LENGTH:
        return None
    return text


def clean_filename(value):
    """
    Make the ORIGINAL file name safe to show and to offer as a download name.
    It is never used as a path on disk (the server invents its own name).
    """
    name = str(value).replace("\\", "/").rsplit("/", 1)[-1]     # drop any folders
    # Remove control and invisible "format" characters (they can disguise extensions).
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf", "Cs"))
    for forbidden in '<>:"|?*':
        name = name.replace(forbidden, "_")
    name = name.strip(" .")
    if len(name) > 150:
        stem, dot, extension = name.rpartition(".")
        name = stem[:150 - len(extension) - 1] + dot + extension if dot else name[:150]
    return name


def looks_like_image(path, extension):
    """Check the first bytes, so a renamed non-image is never previewed as a picture."""
    with open(path, "rb") as handle:
        head = handle.read(12)
    signatures = {
        "png": head.startswith(b"\x89PNG\r\n\x1a\n"),
        "jpg": head.startswith(b"\xff\xd8\xff"),
        "jpeg": head.startswith(b"\xff\xd8\xff"),
        "gif": head.startswith((b"GIF87a", b"GIF89a")),
        "webp": head[:4] == b"RIFF" and head[8:12] == b"WEBP",
        "bmp": head.startswith(b"BM"),
    }
    return signatures.get(extension, False)


def is_local_client(address):
    """True for this computer and for private / link-local network addresses."""
    if config.ALLOW_PUBLIC_CLIENTS:
        return True
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or (
        ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"))


# ===========================================================================
# HTTP: page, health check and JSON API
# ===========================================================================
@app.before_request
def only_local_network():
    if not is_local_client(request.remote_addr):
        log.warning("Refused non-local client %s", request.remote_addr)
        abort(403, "LINKUP only accepts devices on the local network.")


@app.after_request
def security_headers(response):
    # Content-Security-Policy: the browser may load scripts, styles, images and
    # connections ONLY from this server. This blocks injected scripts (XSS) and
    # also guarantees that nothing is ever fetched from the internet.
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' blob: data:; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.errorhandler(HTTPException)
def http_error(error):
    """API errors are returned as JSON so the page can show a clear message."""
    message = error.description
    if error.code == 413:
        message = f"File is too large. The limit is {config.MAX_FILE_SIZE_MB} MB per file."
        drain_request_body()
    return jsonify(ok=False, error=message), error.code


@app.errorhandler(Exception)
def unexpected_error(error):
    log.exception("Unexpected error while handling %s", request.path)
    return jsonify(ok=False, error="The server hit an unexpected error."), 500


def drain_request_body():
    """
    Read and discard the rest of an oversized upload. Without this the browser
    often reports a broken connection instead of showing our "too large" message.
    Very large bodies are not drained.
    """
    remaining = request.content_length or 0
    if remaining > 4 * app.config["MAX_CONTENT_LENGTH"]:
        return
    stream = request.environ["wsgi.input"]
    try:
        while remaining > 0:
            chunk = stream.read(min(65536, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
    except OSError:
        pass


def current_user():
    """
    The joined user who sent this HTTP request, or None. When a user joins over
    Socket.IO they get a random token; the page sends it back in a header.
    """
    token = request.headers.get("X-Linkup-Token", "")
    if not token:
        return None
    with users_lock:
        for user in online_users.values():
            if secrets.compare_digest(user["token"].encode(), token.encode("utf-8", "replace")):
                return dict(user)
    return None


def require_user():
    user = current_user()
    if user is None:
        abort(401, "Join the network first.")
    return user


@app.get("/")
def index():
    return render_template("index.html", config=config)


@app.get("/health")
def health():
    """Quick check that the server is alive: open /health in a browser."""
    with users_lock:
        count = len(online_users)
    return jsonify(status="ok", app="LINKUP", users=count,
                   uptime_seconds=int(time.time() - START_TIME))


@app.get("/api/network")
def network_information():
    refresh_server_ip()
    with users_lock:
        count = len(online_users)
    return jsonify(ip=server_info["ip"], port=server_info["port"], users=count,
                   status="Running", mode="Local network (no internet required)")


@app.get("/api/messages")
def older_messages():
    require_user()
    before = request.args.get("before", type=int)
    return jsonify(ok=True, messages=database.get_messages(before_id=before))


@app.get("/api/search")
def search():
    require_user()
    word = request.args.get("q", "").strip()[:100]
    return jsonify(ok=True, results=database.search_messages(word) if word else [])


@app.get("/api/files")
def files():
    require_user()
    word = request.args.get("q", "").strip()[:100]
    category = request.args.get("type", "")
    if category not in config.FILE_CATEGORIES:
        category = ""
    return jsonify(ok=True, files=database.list_files(word, category))


# ===========================================================================
# HTTP: file transfer
# ===========================================================================
# HOW FILES ARE TRANSFERRED
#   Upload   : the browser sends an HTTP POST (multipart/form-data) with the
#              file bytes. TCP splits them into packets and guarantees they all
#              arrive, in order. We store the file in uploads/.
#   Announce : we broadcast only the file's DETAILS (name, size, link) through
#              Socket.IO - never the file contents.
#   Download : each client that wants the file sends an HTTP GET for that link.
@app.post("/api/upload")
def upload():
    user = require_user()          # checked before the file body is read
    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        abort(400, "No file was selected.")

    original_name = clean_filename(uploaded.filename)
    extension = original_name.rsplit(".", 1)[-1].lower() if "." in original_name else ""
    category = config.EXTENSION_CATEGORY.get(extension)
    if category is None:
        log.warning("Rejected upload from %s: file type '.%s'", user["username"], extension)
        abort(415, f"Files of type '.{extension}' are not allowed." if extension
              else "Files without an extension are not allowed.")

    # The name on disk is random, so a user can never choose a path
    # (no "../..", no overwriting another file).
    stored_name = f"{uuid.uuid4().hex}.{extension}"
    final_path = config.UPLOAD_DIR / stored_name
    partial_path = config.UPLOAD_DIR / (stored_name + ".part")
    reply_to = request.form.get("reply_to", type=int)
    try:
        uploaded.save(partial_path)
        size = partial_path.stat().st_size
        if size == 0:
            abort(400, "The file is empty.")
        if size > config.MAX_FILE_SIZE:
            abort(413)
        if category == "image" and not looks_like_image(partial_path, extension):
            category = "document"           # still downloadable, but not previewed
        os.replace(partial_path, final_path)
    finally:
        partial_path.unlink(missing_ok=True)  # leftovers of a failed upload

    try:
        with message_lock:
            if reply_to and database.get_message(reply_to) is None:
                reply_to = None
            message = database.add_file_message(
                original_name, stored_name, size, category, user["username"], reply_to)
            socketio.emit("system_notice",
                          {"text": f"{user['username']} shared a file.",
                           "timestamp": message["timestamp"]}, to=CHAT_ROOM)
            socketio.emit("new_message", message, to=CHAT_ROOM)
    except Exception:
        final_path.unlink(missing_ok=True)  # do not keep a file nobody can see
        raise

    log.info("File shared by %s: %r (%d bytes)", user["username"], original_name, size)
    return jsonify(ok=True, message=message), 201


def send_stored_file(file_id, preview):
    """
    Look the file up by its NUMBER in the database. The path on disk comes from
    our database, never from the URL, and send_from_directory refuses anything
    outside the uploads folder.
    """
    record = database.get_file_record(file_id)
    if record is None or (preview and record["file_type"] != "image"):
        abort(404, "File not found.")
    if not (config.UPLOAD_DIR / record["stored_filename"]).is_file():
        abort(404, "This file is no longer stored on the server.")
    return send_from_directory(
        config.UPLOAD_DIR,
        record["stored_filename"],
        as_attachment=not preview,                 # downloads are saved, not opened
        download_name=record["original_filename"],
    )


@app.get("/files/<int:file_id>/download")
def download(file_id):
    return send_stored_file(file_id, preview=False)


@app.get("/files/<int:file_id>/preview")
def preview(file_id):
    return send_stored_file(file_id, preview=True)


# ===========================================================================
# Socket.IO: real-time events
# ===========================================================================
def public_user_list():
    with users_lock:
        users = [{"username": u["username"], "avatar": u["avatar"]}
                 for u in online_users.values()]
    return {"users": users, "count": len(users)}


def broadcast_user_list():
    socketio.emit("user_list", public_user_list(), to=CHAT_ROOM)


def notify(text, skip_sid=None):
    """A grey system line such as 'Rahul joined the network.'"""
    socketio.emit("system_notice", {"text": text, "timestamp": database.now_ms()},
                  to=CHAT_ROOM, skip_sid=skip_sid)


def joined_user():
    """The user behind the current Socket.IO event, or None if not joined."""
    with users_lock:
        return online_users.get(request.sid)


@socketio.on("connect")
def handle_connect():
    """Built-in event: a browser opened a connection. It has no username yet."""
    if not is_local_client(request.remote_addr):
        log.warning("Refused non-local socket from %s", request.remote_addr)
        return False
    log.info("Connection opened from %s", request.remote_addr)


@socketio.on("join")
def handle_join(data):
    """
    Client -> server: "let me in". The returned dictionary is sent back to that
    one client as an acknowledgement, together with the chat history.
    """
    data = data if isinstance(data, dict) else {}
    username = clean_username(data.get("username"))
    if username is None:
        return {"ok": False, "error": f"Enter a name of 1-{config.MAX_USERNAME_LENGTH} "
                                      "letters or numbers (spaces . _ - ' are allowed)."}
    avatar = clean_avatar(data.get("avatar"))
    client_id = str(data.get("client_id") or "")[:64]

    replaced_sid = None
    with users_lock:
        if request.sid in online_users:
            return {"ok": False, "error": "This tab has already joined."}
        for sid, other in online_users.items():
            if other["username"].casefold() == username.casefold():
                # The same browser tab coming back (page refresh, Wi-Fi blip) may
                # reclaim its name before the old connection has timed out.
                if client_id and other["client_id"] == client_id:
                    replaced_sid = sid
                    break
                return {"ok": False, "error": f'"{username}" is already online. Choose another name.'}
        if replaced_sid:
            del online_users[replaced_sid]
        token = secrets.token_urlsafe(24)
        online_users[request.sid] = {
            "username": username, "avatar": avatar, "client_id": client_id, "token": token,
        }

    if replaced_sid:
        socketio.emit("session_replaced", to=replaced_sid)
        socketio.server.disconnect(replaced_sid, namespace="/")

    database.save_user(username, avatar)
    # Join the room and read the history together, so no message falls in between.
    with message_lock:
        join_room(CHAT_ROOM)
        history = database.get_messages()

    log.info("%s joined from %s", username, request.remote_addr)
    if not replaced_sid:
        notify(f"{username} joined the network.")
    broadcast_user_list()
    return {
        "ok": True,
        "username": username,
        "avatar": avatar,
        "token": token,
        "history": history,
        "has_more": len(history) == config.HISTORY_LIMIT,
        **public_user_list(),
    }


@socketio.on("send_message")
def handle_send_message(data):
    """
    HOW A MESSAGE TRAVELS
      browser --(send_message)--> server: check it, save it in SQLite
      server --(new_message)---> EVERY joined browser, including the sender
    That second step is the "broadcast". It is done by the application, which
    sends a copy down each client's own TCP connection (it is not an IP-level
    broadcast packet).
    """
    user = joined_user()
    if user is None:
        return {"ok": False, "error": "Join the network first."}
    data = data if isinstance(data, dict) else {}
    text = clean_message(data.get("message"))
    if text is None:
        return {"ok": False,
                "error": f"Messages must be 1-{config.MAX_MESSAGE_LENGTH} characters."}
    reply_to = data.get("reply_to")
    if not isinstance(reply_to, int) or not 0 < reply_to < 2**62:
        reply_to = None

    with message_lock:
        if reply_to and database.get_message(reply_to) is None:
            reply_to = None
        message = database.add_message(user["username"], text, reply_to)
        socketio.emit("new_message", message, to=CHAT_ROOM)

    # Log that a message passed through, but not what it said.
    log.info("Message #%d from %s (%d characters)", message["id"], user["username"], len(text))
    return {"ok": True, "id": message["id"]}


@socketio.on("react")
def handle_react(data):
    user = joined_user()
    if user is None or not isinstance(data, dict):
        return {"ok": False, "error": "Join the network first."}
    message_id, emoji = data.get("message_id"), data.get("emoji")
    if (not isinstance(message_id, int) or not 0 < message_id < 2**62
            or emoji not in config.REACTIONS):
        return {"ok": False, "error": "Invalid reaction."}
    with message_lock:
        if database.get_message(message_id) is None:
            return {"ok": False, "error": "That message does not exist."}
        reactions = database.toggle_reaction(message_id, user["username"], emoji)
        socketio.emit("reaction_update",
                      {"message_id": message_id, "reactions": reactions}, to=CHAT_ROOM)
    return {"ok": True}


@socketio.on("typing")
def handle_typing():
    user = joined_user()
    if user:   # tell everyone except the person who is typing
        emit("user_typing", {"username": user["username"]}, to=CHAT_ROOM, include_self=False)


@socketio.on("stop_typing")
def handle_stop_typing():
    user = joined_user()
    if user:
        emit("user_stopped_typing", {"username": user["username"]},
             to=CHAT_ROOM, include_self=False)


@socketio.on("disconnect")
def handle_disconnect(*_args):
    """
    HOW DISCONNECTION IS DETECTED
      * Tab closed or "Leave": the browser closes the connection cleanly and
        this runs immediately.
      * Wi-Fi lost or laptop asleep: nothing is sent. Socket.IO exchanges small
        ping/pong packets; when they stop (about 20 seconds here) the server
        declares the connection dead and this runs.
    """
    with users_lock:
        user = online_users.pop(request.sid, None)
    if user is None:
        log.info("Connection closed from %s", request.remote_addr)
        return
    name = user["username"]
    log.info("%s disconnected", name)
    socketio.emit("user_stopped_typing", {"username": name}, to=CHAT_ROOM)
    notify(f"{name} left the network.", skip_sid=request.sid)
    broadcast_user_list()


@socketio.on_error_default
def socket_error(error):
    log.error("Socket.IO error: %s", error, exc_info=error)
    return {"ok": False, "error": "The server hit an unexpected error."}


# ===========================================================================
# Finding this computer's LAN address(es)
# ===========================================================================
PRIVATE_NETWORKS = [ipaddress.ip_network(n)
                    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
VIRTUAL_HINTS = ("virtualbox", "vmware", "vethernet", "wsl", "hyper-v", "docker",
                 "vpn", "tap", "tun", "bluetooth", "loopback", "zerotier", "tailscale")


def is_lan_ipv4(address):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in network for network in PRIVATE_NETWORKS)


def default_route_ip():
    """
    Ask the operating system which local IP it would use to reach another
    network. For UDP, connect() sends NO data; it only picks the interface.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        return None
    finally:
        probe.close()


def hostname_ips():
    try:
        return socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return []


def windows_adapters():
    """[(adapter name, IPv4)] from PowerShell, so the host can recognise Wi-Fi/hotspot."""
    command = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               "Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred | "
               "Select-Object InterfaceAlias,IPAddress | ConvertTo-Json -Compress")
    try:
        output = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, timeout=15, check=True,
        ).stdout.decode("utf-8-sig")
        entries = json.loads(output)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    if isinstance(entries, dict):       # a single result is not wrapped in a list
        entries = [entries]
    return [(e["InterfaceAlias"], e["IPAddress"]) for e in entries]


def find_lan_interfaces():
    """
    All private IPv4 addresses of this computer, most likely one first:
    [{"ip": "192.168.1.5", "name": "Wi-Fi", "virtual": False}, ...]
    Nothing here needs the internet.
    """
    pairs = windows_adapters() if os.name == "nt" else []
    if not pairs:
        pairs = [("Network adapter", ip) for ip in hostname_ips()]
        route = default_route_ip()
        if route and route not in [ip for _, ip in pairs]:
            pairs.append(("Network adapter", route))

    route = default_route_ip()
    found = {}
    for name, ip in pairs:
        if is_lan_ipv4(ip):
            virtual = any(hint in name.lower() for hint in VIRTUAL_HINTS)
            found[ip] = {"ip": ip, "name": name, "virtual": virtual}
    # Real adapters before virtual ones, then the one the OS routes through.
    return sorted(found.values(), key=lambda i: (i["virtual"], i["ip"] != route, i["name"]))


def refresh_server_ip():
    """If the Wi-Fi changed while running, stop showing the old address."""
    current = [ip for ip in hostname_ips() if is_lan_ipv4(ip)]
    if current and server_info["ip"] not in current:
        route = default_route_ip()
        server_info["ip"] = route if route in current else current[0]


def describe(interface):
    note = ""
    if interface["virtual"]:
        note = "  [virtual - usually NOT the right one]"
    elif interface["name"].startswith("Local Area Connection*"):
        note = "  [probably Windows Mobile Hotspot]"
    return f"{interface['ip']:<16} {interface['name']}{note}"


def choose_ip(interfaces, requested, may_prompt):
    """Pick the address to advertise. Ask the host only when there is more than one."""
    if requested:
        return requested
    if not interfaces:
        return None
    real = [i for i in interfaces if not i["virtual"]]
    if len(real) <= 1:
        return interfaces[0]["ip"]

    print("\nSeveral network addresses were found:\n")
    for number, interface in enumerate(interfaces, 1):
        print(f"  {number}. {describe(interface)}")
    if not may_prompt:
        print(f"\nShowing {interfaces[0]['ip']}. Use --ip to choose another.")
        return interfaces[0]["ip"]

    while True:
        try:
            answer = input("\nPick the one your teammates' Wi-Fi uses "
                           "(number or IP, Enter = 1): ").strip()
        except EOFError:
            return interfaces[0]["ip"]
        if not answer:
            return interfaces[0]["ip"]
        if answer.isdigit() and 1 <= int(answer) <= len(interfaces):
            return interfaces[int(answer) - 1]["ip"]
        try:
            return str(ipaddress.IPv4Address(answer))
        except ValueError:
            print("Please type a number from the list or an IPv4 address.")


# ===========================================================================
# Start-up
# ===========================================================================
def prepare_storage():
    for folder in (config.DATA_DIR, config.UPLOAD_DIR, config.LOG_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    for leftover in config.UPLOAD_DIR.glob("*.part"):   # uploads cut off last time
        leftover.unlink(missing_ok=True)
    database.init_db()
    if config.RESET_ON_START:
        # New run = new chat. Also remove the files that belonged to the old chat.
        database.reset_chat()
        for old_file in config.UPLOAD_DIR.iterdir():
            if old_file.is_file():
                old_file.unlink(missing_ok=True)


def setup_logging():
    formatter = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    file_handler = RotatingFileHandler(
        config.LOG_DIR / "linkup.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    console_handler = logging.StreamHandler(sys.stdout)
    for handler in (file_handler, console_handler):
        handler.setFormatter(formatter)
        log.addHandler(handler)
    log.setLevel(logging.INFO)
    # The built-in server would otherwise print a line for every single request.
    logging.getLogger("werkzeug").setLevel(logging.ERROR)


def port_is_busy(port):
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(1)
    try:
        return probe.connect_ex(("127.0.0.1", port)) == 0
    finally:
        probe.close()


def print_banner(ip, port, interfaces):
    line = "=" * 46
    print(f"\n{line}\n{'LINKUP SERVER':^46}\n{line}\n")
    print("Status: RUNNING\n")
    print(f"Local Address:\nhttp://127.0.0.1:{port}\n")
    if ip:
        print(f"LAN Address:\nhttp://{ip}:{port}\n")
    else:
        print("LAN Address:\nNot found. Connect to Wi-Fi or start Mobile Hotspot,")
        print("then restart, or run 'ipconfig' and look for 'IPv4 Address'.\n")
    others = [i for i in interfaces if i["ip"] != ip]
    if others:
        print("Other addresses on this computer:")
        for interface in others:
            print(f"  {describe(interface)}")
        print()
    print(f"Port: {port}\n")
    print("Network: Local Wi-Fi\n")
    print("Internet Required: NO\n")
    print(f"Max file size: {config.MAX_FILE_SIZE_MB} MB\n")
    print("Waiting for users to connect...   (Ctrl+C to stop)")
    print(f"\n{line}\n", flush=True)


def main():
    parser = argparse.ArgumentParser(description="LINKUP offline LAN messenger server")
    parser.add_argument("--port", type=int, default=config.PORT, help="TCP port (default 5000)")
    parser.add_argument("--ip", help="LAN IPv4 address to show to teammates")
    parser.add_argument("--no-prompt", action="store_true", help="never ask which address to use")
    args = parser.parse_args()
    if args.ip:
        try:
            ipaddress.IPv4Address(args.ip)
        except ValueError:
            parser.error(f"--ip: '{args.ip}' is not an IPv4 address")

    # A Windows console may not be able to print every character in a username.
    sys.stdout.reconfigure(errors="replace")

    if port_is_busy(args.port):
        print(f"\nPort {args.port} is already in use. Is LINKUP already running?")
        print("Close the other program, or start with:  python app.py --port 5050")
        sys.exit(1)

    prepare_storage()
    setup_logging()

    interfaces = find_lan_interfaces()
    may_prompt = not args.no_prompt and sys.stdin is not None and sys.stdin.isatty()
    server_info["ip"] = choose_ip(interfaces, args.ip, may_prompt)
    server_info["port"] = args.port

    print_banner(server_info["ip"], args.port, interfaces)
    log.info("Server started on %s:%d (LAN address %s)", config.HOST, args.port, server_info["ip"])

    try:
        # debug stays OFF: the debugger would let anyone on the LAN run code.
        # allow_unsafe_werkzeug: the built-in server is fine for a classroom LAN demo.
        socketio.run(app, host=config.HOST, port=args.port, debug=False,
                     use_reloader=False, log_output=False, allow_unsafe_werkzeug=True)
    except KeyboardInterrupt:
        pass
    except OSError as error:
        log.error("Could not start the server on port %d: %s", args.port, error)
        sys.exit(1)
    log.info("Server stopped")


if __name__ == "__main__":
    main()
