# LINKUP – Offline LAN Messenger

**Design and Development of an Offline LAN-Based Real-Time Chat and File Sharing Application**
*Computer Networks and Communication (CNC) mini project*

> Your Local Network. Your Private Conversation.

One laptop runs the server. Every other laptop on the same Wi-Fi opens it in a web browser.
No internet, cloud service or client installation is needed.

---

## Quick start (host laptop only)

Run these **once, while you still have internet**:

```bat
python -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
```

Then, every time (works offline):

```bat
venv\Scripts\activate
python app.py
```

The terminal shows the address to give your teammates:

```
==============================================
                LINKUP SERVER
==============================================

Status: RUNNING

Local Address:
http://127.0.0.1:5000

LAN Address:
http://192.168.1.5:5000          <- yours will be different

Port: 5000
Network: Local Wi-Fi
Internet Required: NO
Waiting for users to connect...
```

Stop the server with **Ctrl + C**.

> PowerShell says "running scripts is disabled"? Run `Set-ExecutionPolicy -Scope Process Bypass`
> first, or use Command Prompt, or skip activation: `venv\Scripts\python.exe app.py`.

### Start-up options

| Command | Use |
|---|---|
| `python app.py --ip 192.168.137.1` | Show this address as the LAN address |
| `python app.py --port 5050` | Use another port |
| `python app.py --no-prompt` | Never ask which network address to use |

If the laptop has several real network adapters, LINKUP lists them and asks you to pick one.
The choice only affects the address **shown**; the server listens on all of them (`0.0.0.0`).

---

## Problem statement

Popular chat apps need the internet and send data through company servers, even when the people
talking are in the same room. When the internet is slow, blocked or missing, a class or team still
needs to exchange messages and files.

## Objectives

1. Build a client-server chat and file sharing application that runs on a local network only.
2. Deliver messages to all connected users in real time.
3. Share files between laptops through the host.
4. Keep message history and files across restarts.
5. Demonstrate IPv4 addressing, ports, TCP/IP, HTTP, WebSocket and broadcasting.

## Features

| Area | What you get |
|---|---|
| Join | Welcome screen with username (max 20, unique while online) and a choice of 12 CSS-drawn initials avatars |
| Look | Dark charcoal/navy theme, violet-blue gradients, springy "pop" animations, all icons and fonts served locally |
| Group chat | Instant delivery, timestamps, own/other bubbles, Enter to send, Shift+Enter new line, 2000 characters |
| History | Saved in SQLite; the last 100 messages load on join, "Load older" for the rest |
| People | Online list and count, join/leave notices, typing indicator |
| Messages | Replies, reactions 👍 ❤️ 😂 👏 🔥, emoji picker, keyword search |
| Files | Paperclip or drag and drop, multiple files, progress bar, cancel/retry, image previews, download |
| Shared Files | Search by name, filter by type, see who uploaded |
| Views | Clear *your own* chat view (restore from Settings), collapsible right panel, phone layout |
| Status | Connected / Reconnecting / Disconnected, auto re-join, network information panel |

## Technologies

| Layer | Used |
|---|---|
| Backend | Python 3, Flask, Flask-SocketIO (threading mode), simple-websocket |
| Frontend | HTML5, CSS3, vanilla JavaScript, Socket.IO client 4.8.1 (bundled in `static/js/`) |
| Storage | SQLite (`data/linkup.db`) and the `uploads/` folder |
| Network | IPv4, TCP/IP, HTTP, WebSocket over a Wi-Fi LAN |

No React, Node.js, Docker, CDN, web fonts or online APIs.

## Architecture

```
                 LAPTOP 1  (MAIN SERVER)
             Python Flask  +  SQLite  +  uploads/
               192.168.x.x   port 5000
                          |
                 LOCAL WI-FI NETWORK
                 (no internet needed)
                          |
        --------------------------------------
        |                 |                  |
     LAPTOP 2          LAPTOP 3           LAPTOP 4
     browser           browser            browser
```

**A message:** browser → `send_message` → server validates and saves → `new_message` → every browser.

**A file:** browser → HTTP `POST /api/upload` → saved in `uploads/` → details saved in SQLite →
`new_message` (details only, no file bytes) → others click Download → HTTP `GET`.

## Folder structure

```
lan-chat/
├── app.py                    # server: HTTP routes, Socket.IO events, IP detection, start-up
├── config.py                 # port, limits, allowed file types, folders
├── database.py               # SQLite tables and queries
├── requirements.txt
├── README.md
├── PROJECT_DOCUMENTATION.md
├── VIVA_QUESTIONS.md
├── .gitignore
├── templates/index.html
├── static/
│   ├── css/style.css
│   ├── js/script.js
│   ├── js/socket.io.min.js
│   └── icons/                # icons.svg, logo.svg
├── uploads/                  # created on first run (not in Git)
├── data/linkup.db            # created on first run (not in Git)
└── logs/linkup.log           # created on first run (not in Git)
```

---

## Create a Wi-Fi network without internet

"No internet" is not "no network": the laptops must still be on the same local Wi-Fi.

### Method A: Wi-Fi router without internet (most reliable)

1. Connect all laptops to the same Wi-Fi router.
2. If you want to prove it works offline, unplug the router's **WAN / internet** cable.
3. Keep the router powered so the local Wi-Fi stays up.
4. Start the server on one laptop.
5. The others open `http://<host LAN IP>:5000`.

If Windows says "No internet, secured", that is expected. Stay connected.

### Method B: Windows Mobile Hotspot

1. On the host, open **Settings**.
2. Go to **Network & Internet**.
3. Open **Mobile hotspot**.
4. Set the network name and password (**Edit**).
5. Turn the hotspot **On**. Not every adapter or Windows version can do this without an upstream
   connection. If Windows refuses or switches it off, use Method A.
6. Connect the other laptops to the hotspot.
7. Run `python app.py` on the host (start it **after** the hotspot is on).
8. Run `ipconfig` and find the hotspot-facing IPv4 address.
9. The others open `http://<that address>:5000`.

> The hotspot address is often `192.168.137.1`, but **do not assume it**. Always check.

A phone hotspot also usually works as the local network (mobile data may be off), but some phones
block device-to-device traffic.

## Find the host laptop's IP address

```bat
ipconfig
```

| Adapter heading | Meaning |
|---|---|
| `Wireless LAN adapter Wi-Fi` | Your connection to a router. Use this for Method A |
| `Wireless LAN adapter Local Area Connection* N` | Usually the Mobile Hotspot. Use this for Method B |
| `Ethernet adapter Ethernet` | A cabled connection |
| Names with VirtualBox, VMware, vEthernet, WSL, VPN | Virtual adapters; usually the wrong choice |

Use the **IPv4 Address** line. Client laptops should have an address that starts the same way
(for example host `192.168.1.5`, client `192.168.1.23`). `169.254.x.x` means the laptop did not
get an address and is not really connected.

## Connect other laptops

1. Connect to the same Wi-Fi or hotspot as the host.
2. Open Chrome (or Edge / Firefox).
3. Type the full address, including `http://` and `:5000`.
4. Enter a username and press **Join Network**.

Clients install nothing and must **not** run `app.py` themselves. Each separate server would be a separate chat.

## Windows Firewall

If the page opens on the host but not on other laptops, the firewall is the usual cause.
**Do not turn the firewall off.** Allow LINKUP on **private** networks only.

**Step 1: make sure the network is marked Private.**
Settings → Network & Internet → Wi-Fi → your network's properties → **Private**.
Check with PowerShell: `Get-NetConnectionProfile`. A rule for private networks does nothing while the
network is **Public**. Only mark networks you trust as Private.

**Step 2: allow TCP port 5000** (PowerShell or Command Prompt *as Administrator*):

```powershell
netsh advfirewall firewall add rule name="LINKUP 5000" dir=in action=allow protocol=TCP localport=5000 profile=private
```

Remove it after the demo:

```powershell
netsh advfirewall firewall delete rule name="LINKUP 5000"
```

**Alternative:** when Windows shows "Windows Defender Firewall has blocked some features",
tick **Private networks** only and click **Allow access**.

**Still blocked?** If someone once clicked *Cancel* on that prompt, Windows keeps a **Block** rule for
Python, and block rules win over allow rules. Open *Windows Defender Firewall with Advanced Security* →
Inbound Rules, and delete the Block entries named *Python*.

**Router isolation:** "AP isolation" / "client isolation" / guest networks stop devices from talking to
each other. Turn it off in the router settings, or use a different router or network. Many college and
public Wi-Fi networks have it on.

---

## How to use it

**Send a text message:** type and press Enter. Shift+Enter starts a new line.

**Reply or react:** hover over a message (tap on a phone) and use the arrow or smiley.

**Share files:** press the paperclip or drag files onto the chat. Chosen files are listed above the
message box; press **Send**. A progress bar shows each upload, with cancel and retry.

**Download:** press the download arrow on the file card, in the right panel, or in **Shared Files**.

**Search:** the magnifier searches messages and file names. Click a result to jump to it.

## File sharing explained

* Limit: **25 MB per file**. Change `MAX_FILE_SIZE_MB` in `config.py`, or set
  `$env:LINKUP_MAX_FILE_MB = "100"` before starting.
* Allowed types are listed in `config.py` (documents, images, archives, audio, video, some source code).
  Programs and scripts (`.exe`, `.bat`, `.ps1`, `.js`, `.html`, …) are refused. To share one for study,
  put it in a `.zip`.
* Files are stored under random names; the original name is kept in the database for display and download.
* Files and messages survive server restarts while `data/` and `uploads/` are kept.
* **Reset everything:** stop the server and delete the `data` and `uploads` folders.

## Networking concepts in this project

| Concept | Where to see it |
|---|---|
| IPv4 address | `http://192.168.x.x:5000`; the log shows each client's IP |
| Port number | 5000 identifies the LINKUP program on the host |
| Client-server | Browsers never talk to each other; the server relays everything |
| TCP | Carries HTTP and WebSocket; delivers bytes reliably and in order |
| HTTP | Page, static files, upload (`POST`), download (`GET`), `/health` |
| WebSocket | Long-lived two-way connection for instant events (F12 → Network → WS) |
| Socket.IO | Library for named events over WebSocket, with HTTP long-polling as fallback. Not a separate transport protocol |
| Application-level broadcast | The server sends one copy of a message down each client's connection |
| Disconnect detection | Clean close at once; silent loss detected by ping/pong in about 20 seconds |

## Server management

* Health check: `http://127.0.0.1:5000/health` → `{"app":"LINKUP","status":"ok",...}`
* Log file: `logs/linkup.log` (start-up, connections, joins, leaves, message and upload events, errors).
  Message **text** is not written to the log.

## Security

* Names, messages and files are validated on the server, not only in the browser.
* User text is inserted as plain text, and a Content-Security-Policy blocks injected scripts.
* Random file names, downloads only by database id, size and type limits.
* Uploads, history, search and file lists need the token given at join.
* Only same-origin pages may open the Socket.IO connection; public IP addresses are refused.
* Debug mode is off. No passwords are stored.

> ⚠ **Traffic is plain HTTP and is not end-to-end encrypted.** Use LINKUP only on networks and with
> people you trust. Do not forward port 5000 from a router to the internet.

## Troubleshooting

| Problem | Likely cause and fix |
|---|---|
| Other laptop: page never loads | Firewall / Public network profile (see above), different Wi-Fi, or client isolation |
| `ping` to host fails | Ping is often blocked even when LINKUP works. Test `http://<IP>:5000/health` instead |
| Wrong or old IP | The Wi-Fi changed. Run `ipconfig`, restart the server, or use `--ip` |
| "Port 5000 is already in use" | LINKUP is already running, or another program has the port: `netstat -ano \| findstr :5000`, or `--port 5050` |
| Server seems frozen | You clicked inside the console window (QuickEdit). Press Enter or Esc |
| `No module named 'flask'` | Activate the venv, or install requirements (needs internet once) |
| `pip` points to an old folder | The project folder was moved. Use `python -m pip`, or run `python -m venv venv` again |
| "… is already online" | Pick another name, or close the other tab. A lost connection frees the name in about 20 s |
| Upload fails | Over the size limit, type not allowed, weak Wi-Fi (press Retry), or the host disk is full |
| Chat stops when the host sleeps | Set the host to never sleep during the demo and keep it plugged in |

### Installing on a host with no internet

On a computer with internet (same Windows and Python version):
`python -m pip download -r requirements.txt -d wheels`. Copy the folder over, then:
`python -m pip install --no-index --find-links wheels -r requirements.txt`

---

## Demonstrating in college (about 7 minutes)

**Before the day:** install requirements, add the firewall rule, set the network to Private, and do one
full rehearsal with the real laptops and router.

1. Show the router with no internet cable (or turn mobile data off). Open any website: it fails.
2. Start `python app.py`. Point out the LAN address and `0.0.0.0`.
3. Show the address with `ipconfig`.
4. Join from laptops 2 and 3, then from the host with `127.0.0.1`. Show the online list.
5. Send messages both ways. Show typing, a reply and a reaction.
6. Upload a PDF from laptop 1 and download it on laptop 2. Drag an image in from laptop 3.
7. Open **Network information** and F12 → Network → **WS** to show live frames.
8. Close laptop 3's tab: the count drops.
9. Stop and restart the server: clients reconnect, history and files are still there.
10. Show `logs/linkup.log` with the different client IP addresses.

## Limitations

* Plain HTTP: no encryption and no passwords. Anyone on the LAN who knows the address can join.
* Identity is only a username. After someone leaves, another person can use the same name.
* A download link can be opened by anyone on the LAN without joining.
* One server; if the host stops or sleeps, everyone is disconnected.
* One group chat only. No private messages, editing or deleting.
* No virus scanning of shared files.
* Flask's built-in server: fine for a classroom demo, not for production or hundreds of users.
* Search ignores upper/lower case for English letters only.

## Future enhancements

HTTPS, accounts with hashed passwords, private chats and rooms, message editing and deletion,
automatic host discovery (mDNS), QR code for the join address, resumable large uploads, admin controls.

## SDG mapping

**SDG 9 – Industry, Innovation and Infrastructure**, Target 9.1: *Develop quality, reliable,
sustainable and resilient infrastructure.*

> The proposed application demonstrates local digital communication infrastructure by enabling multiple
> devices to exchange information and files over a local network without relying on external internet
> connectivity.

It is a classroom-scale demonstration, not infrastructure deployed for a community.
