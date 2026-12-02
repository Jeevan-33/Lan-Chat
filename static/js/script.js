/* ==========================================================================
   LINKUP - client side (vanilla JavaScript, no libraries except Socket.IO)

   Socket.IO events (must match app.py)
     Browser -> Server : join, send_message, react, typing, stop_typing
     Server -> Browser : new_message, reaction_update, user_list, system_notice,
                         user_typing, user_stopped_typing, session_replaced

   HTTP requests : /api/upload (send a file), /files/<id>/download,
                   /api/messages, /api/search, /api/files, /api/network

   SECURITY: text from other people is only ever added with textContent /
   text nodes, never innerHTML, so "<script>" is shown as text and never runs.
   ========================================================================== */
"use strict";

// --- Settings given by the server (see <body data-...> in index.html) ------
const MAX_FILE_MB = Number(document.body.dataset.maxFileMb);
const MAX_MESSAGE = Number(document.body.dataset.maxMessage);
const ALLOWED_EXTENSIONS = new Set(document.body.dataset.extensions.split(","));
const REACTIONS = ["👍", "❤️", "😂", "👏", "🔥"];
const EMOJIS = ("😀 😃 😄 😁 😅 😂 🙂 😉 😊 😍 😘 😎 🤩 🤔 🤨 😐 😴 😮 😢 😭 😡 🥳 😇 🤝 " +
    "👍 👎 👏 🙌 🙏 👌 ✌️ 💪 👀 🧠 ❤️ 💙 💜 🔥 ✨ ⭐ 🎉 🎯 ✅ ❌ ❓ 💡 📎 📚 💻 📶 🚀 ☕").split(" ");
const PAGE_SIZE = 100;
const SVG_NS = "http://www.w3.org/2000/svg";

// --- Connection ------------------------------------------------------------
// io() with no address connects back to the same IP and port that served this
// page. Socket.IO starts with HTTP long-polling and upgrades to a WebSocket.
const socket = io();

// --- State -------------------------------------------------------------------
let me = null;                    // {username, avatar} once the server accepts us
let token = null;                 // proves who we are for uploads and /api requests
let joining = false;
const messages = new Map();       // id -> message
let notes = [];                   // system lines: {after, text, order}
let noteOrder = 0;
let hasMore = false;              // are there older messages on the server?
let clearedUpTo = 0;              // messages up to this id are hidden on THIS screen
let replyTo = null;
let pendingFiles = [];            // chosen but not yet sent
const uploadQueue = [];
let activeUpload = null;
let unread = 0;
let currentView = "chat";

const $ = (id) => document.getElementById(id);
const appRoot = $("app");
const messagesBox = $("messages");
const timeline = $("timeline");
const messageInput = $("message-input");
const fileInput = $("file-input");

// Browser storage may be blocked (private mode); the app still works without it.
function load(store, key) {
    try { return JSON.parse(store.getItem(key)); } catch { return null; }
}
function save(store, key, value) {
    try {
        if (value === null) store.removeItem(key);
        else store.setItem(key, JSON.stringify(value));
    } catch { /* ignore */ }
}

// A random id for THIS tab, so a page refresh can take back its own username.
// (crypto.randomUUID is unavailable on plain http:// LAN addresses.)
let clientId = load(sessionStorage, "linkup.client");
if (!clientId) {
    clientId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
        (b) => b.toString(16).padStart(2, "0")).join("");
    save(sessionStorage, "linkup.client", clientId);
}
let enterSends = load(localStorage, "linkup.enterSends") !== false;


/* ==========================================================================
   Small helpers
   ========================================================================== */
function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function icon(name) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS(SVG_NS, "use");
    use.setAttribute("href", `/static/icons/icons.svg#${name}`);
    svg.appendChild(use);
    return svg;
}

function iconButton(name, label, onClick, extraClass = "") {
    const button = el("button", `icon-button ${extraClass}`.trim());
    button.type = "button";
    button.title = label;
    button.setAttribute("aria-label", label);
    button.appendChild(icon(name));
    button.addEventListener("click", onClick);
    return button;
}

/** Avatars are CSS-drawn: a coloured circle (data-avatar) holding the initials. */
function initials(name) {
    const words = String(name).trim().split(/\s+/).filter(Boolean);
    if (!words.length) return "?";
    const letters = words.length > 1 ? [words[0], words[1]] : [words[0]];
    return letters.map((w) => Array.from(w)[0]).join("").toUpperCase();
}

function avatarEl(name, avatar, size = "") {
    const node = el("span", `avatar ${size}`.trim(), initials(name));
    node.dataset.avatar = avatar || "violet";
    return node;
}

function paintAvatar(node, name, avatar) {
    node.textContent = initials(name);
    node.dataset.avatar = avatar || "violet";
}

const sameName = (a, b) => a.toLowerCase() === b.toLowerCase();
const isMine = (name) => me !== null && sameName(name, me.username);

const formatTime = (ms) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const formatDateTime = (ms) => `${new Date(ms).toLocaleDateString([], { day: "numeric", month: "short" })}, ${formatTime(ms)}`;

function formatDay(ms) {
    const day = new Date(ms).toDateString();
    if (day === new Date().toDateString()) return "Today";
    if (day === new Date(Date.now() - 86400000).toDateString()) return "Yesterday";
    return new Date(ms).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}

function formatSize(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function toast(text, isError = false) {
    const node = el("div", isError ? "toast error" : "toast", text);
    $("toasts").appendChild(node);
    setTimeout(() => node.remove(), 4500);
}

function askConfirm(title, text, okLabel) {
    const dialog = $("confirm-dialog");
    $("confirm-title").textContent = title;
    $("confirm-text").textContent = text;
    $("confirm-ok").textContent = okLabel;
    dialog.returnValue = "";
    dialog.showModal();
    return new Promise((resolve) => dialog.addEventListener(
        "close", () => resolve(dialog.returnValue === "ok"), { once: true }));
}

/** GET a JSON API of our own server, identifying ourselves with the token. */
async function api(path) {
    const response = await fetch(path, { headers: token ? { "X-Linkup-Token": token } : {} });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
}


/* ==========================================================================
   Connection status
   ========================================================================== */
function setStatus(state, label) {
    document.querySelectorAll(".connection-status").forEach((pill) => {
        pill.classList.remove("connected", "connecting", "disconnected");
        pill.classList.add(state);
        pill.querySelector(".status-text").textContent = label;
    });
    $("join-button").disabled = state !== "connected";
    $("send-button").disabled = state !== "connected";
}

socket.on("connect", () => {
    setStatus("connected", "Connected");
    // After a refresh or a lost connection, join again with the same name.
    const session = me || load(sessionStorage, "linkup.session");
    if (session) join(session.username, session.avatar);
    loadNetworkInfo();
});

socket.on("disconnect", (reason) => {
    setStatus("disconnected", "Disconnected");
    token = null;
    joining = false;
    clearTypers();
    stopTyping();
    if (me) addNote("Connection lost. Trying to reconnect…");
    // If the SERVER closed the connection, Socket.IO will not retry by itself.
    if (reason === "io server disconnect") setTimeout(() => socket.connect(), 1000);
});

socket.on("connect_error", () => setStatus("disconnected", "Disconnected"));
socket.io.on("reconnect_attempt", () => setStatus("connecting", "Reconnecting…"));
socket.io.on("reconnect_error", () => setStatus("disconnected", "Disconnected"));

socket.on("session_replaced", () => {
    save(sessionStorage, "linkup.session", null);
    showJoinScreen("This session was continued in another tab.");
});


/* ==========================================================================
   Joining
   ========================================================================== */
function join(username, avatar = avatarFor(username)) {
    if (joining) return;
    joining = true;
    const rejoin = me !== null;
    const unsent = notes.filter((n) => n.after !== Infinity);
    messages.clear();              // history from the server replaces what we had
    notes = rejoin ? unsent : [];

    socket.timeout(8000).emit("join", { username, avatar, client_id: clientId }, (error, reply) => {
        joining = false;
        // Connection dropped while joining: keep the session, "connect" will retry.
        if (error && !socket.connected) return;
        if (error || !reply || !reply.ok) {
            save(sessionStorage, "linkup.session", null);
            showJoinScreen(error ? "The server did not answer. Try again." : reply.error);
            return;
        }
        me = { username: reply.username, avatar: reply.avatar };
        token = reply.token;
        save(sessionStorage, "linkup.session", me);
        clearedUpTo = load(localStorage, `linkup.cleared.${me.username.toLowerCase()}`) || 0;

        // Merge: a message may already have arrived live while we were joining.
        reply.history.forEach((m) => { if (!messages.has(m.id)) messages.set(m.id, m); });
        hasMore = reply.has_more;
        // The server's history can be shorter than an old "cleared" mark (new database).
        if (clearedUpTo > lastMessageId()) clearedUpTo = 0;
        notes.forEach((n) => { if (n.after === Infinity) n.after = lastMessageId(); });

        $("join-screen").classList.add("hidden");
        appRoot.classList.remove("hidden");
        $("join-error").textContent = "";
        $("profile-name").textContent = me.username;
        paintAvatar($("profile-avatar"), me.username, me.avatar);
        renderUsers(reply.users);
        if (rejoin) addNote("Reconnected to the server.");
        renderTimeline();
        scrollToBottom();
        refreshFiles();
        if (!rejoin && window.matchMedia("(pointer: fine)").matches) messageInput.focus();
    });
}

function showJoinScreen(errorText) {
    me = null;
    token = null;
    document.querySelectorAll("dialog[open]").forEach((d) => d.close());
    closeDrawers();
    appRoot.classList.add("hidden");
    $("join-screen").classList.remove("hidden");
    $("join-error").textContent = errorText || "";
}

// Avatar colour is picked automatically from the name (same name = same colour).
const AVATAR_COLOURS = ["violet", "blue", "pink", "orange", "teal", "green",
                        "amber", "red", "indigo", "cyan", "lime", "rose"];
function avatarFor(name) {
    let hash = 0;
    for (const ch of name.toLowerCase()) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
    return AVATAR_COLOURS[hash % AVATAR_COLOURS.length];
}

$("username-input").addEventListener("input", () => {
    $("join-error").textContent = "";
});

$("join-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const name = $("username-input").value.trim().replace(/\s+/g, " ");
    const error = $("join-error");
    if (!name) { error.textContent = "Please enter a username."; return; }
    if (!/^[\p{L}\p{M}\p{N} _.'-]+$/u.test(name)) {
        error.textContent = "Use letters, numbers, spaces and . _ - ' only.";
        return;
    }
    if (!socket.connected) { error.textContent = "Not connected to the server yet."; return; }
    error.textContent = "";
    join(name, avatarFor(name));
});

$("leave-button").addEventListener("click", async () => {
    if (!await askConfirm("Leave the network?", "You can join again at any time.", "Leave")) return;
    save(sessionStorage, "linkup.session", null);
    socket.disconnect();
    location.reload();
});


/* ==========================================================================
   Timeline (messages + system lines)
   ========================================================================== */
const lastMessageId = () => Math.max(0, ...messages.keys());
const isNearBottom = () =>
    messagesBox.scrollHeight - messagesBox.scrollTop - messagesBox.clientHeight < 90;

function scrollToBottom() {
    messagesBox.scrollTop = messagesBox.scrollHeight;
    $("jump-latest").classList.add("hidden");
}

function renderTimeline() {
    const items = [];
    messages.forEach((m) => { if (m.id > clearedUpTo) items.push({ key: m.id, order: 0, message: m }); });
    notes.forEach((n) => {
        if (n.after >= clearedUpTo) items.push({ key: n.after + 0.5, order: n.order, note: n });
    });
    items.sort((a, b) => a.key - b.key || a.order - b.order);

    const fragment = document.createDocumentFragment();
    let previousDay = "";
    items.forEach((item) => {
        const day = formatDay(item.message ? item.message.timestamp : item.note.timestamp);
        if (day !== previousDay) {
            fragment.appendChild(el("div", "day-separator", day));
            previousDay = day;
        }
        fragment.appendChild(item.message
            ? messageElement(item.message)
            : el("div", "system-message", item.note.text));
    });
    timeline.replaceChildren(fragment);
    $("empty-chat").classList.toggle("hidden", items.length > 0);
    $("load-older").classList.toggle("hidden", !hasMore || clearedUpTo > 0);
}

/** Redraw but keep the reader where they were (or at the bottom if they were there). */
function refreshTimeline(forceBottom = false) {
    const pinned = forceBottom || isNearBottom();
    const position = messagesBox.scrollTop;
    renderTimeline();
    if (pinned) scrollToBottom();
    else messagesBox.scrollTop = position;
}

function addNote(text) {
    // While joining we do not yet know the last message id; it is filled in later.
    notes.push({ after: joining ? Infinity : lastMessageId(), text,
                 timestamp: Date.now(), order: ++noteOrder });
    if (notes.length > 60) notes.shift();
    if (me && !joining) refreshTimeline();
}

function messageElement(message) {
    const mine = isMine(message.username);
    const row = el("div", mine ? "message mine" : "message");
    row.dataset.id = message.id;

    const column = el("div", "message-column");
    const meta = el("div", "message-meta");
    meta.appendChild(el("span", "author", message.username));
    const time = el("time", "", formatTime(message.timestamp));
    time.title = new Date(message.timestamp).toLocaleString();
    meta.appendChild(time);

    const bubble = el("div", "bubble");
    if (message.reply_to) {
        const quote = el("button", "quote");
        quote.type = "button";
        quote.appendChild(el("strong", "", message.reply_to.username));
        quote.appendChild(el("span", "", message.reply_to.preview));
        quote.addEventListener("click", () => jumpTo(message.reply_to.id));
        bubble.appendChild(quote);
    }
    if (message.file) bubble.appendChild(fileCard(message.file, true));
    else bubble.appendChild(el("div", "text", message.message));

    const actions = el("div", "message-actions");
    actions.appendChild(iconButton("reply", "Reply", () => setReply(message)));
    actions.appendChild(iconButton("smile", "React", (e) => openReactionMenu(message.id, e.currentTarget)));

    const bubbleRow = el("div", "bubble-row");
    bubbleRow.append(bubble, actions);
    const reactions = el("div", "reactions");
    fillReactions(reactions, message);
    column.append(meta, bubbleRow, reactions);
    row.append(avatarEl(message.username, message.avatar, "sm"), column);
    return row;
}

socket.on("new_message", (message) => {
    const mine = isMine(message.username);
    messages.set(message.id, message);
    removeTyper(message.username);
    if (message.file) refreshFiles();
    if (!me || joining) return;               // join() draws everything at the end

    const pinned = mine || isNearBottom();
    refreshTimeline(pinned);
    timeline.querySelector(`[data-id="${message.id}"]`)?.classList.add("fresh");
    if (!pinned) $("jump-latest").classList.remove("hidden");
    if (!mine && (document.hidden || currentView !== "chat")) setUnread(unread + 1);
});

socket.on("system_notice", (data) => { if (me || joining) addNote(data.text); });

$("jump-latest").addEventListener("click", scrollToBottom);
messagesBox.addEventListener("scroll", () => {
    closeReactionMenu();
    if (isNearBottom()) $("jump-latest").classList.add("hidden");
});

async function loadOlder() {
    const oldest = Math.min(...messages.keys());
    if (!Number.isFinite(oldest)) return false;
    try {
        const data = await api(`/api/messages?before=${oldest}`);
        const fromBottom = messagesBox.scrollHeight - messagesBox.scrollTop;
        data.messages.forEach((m) => messages.set(m.id, m));
        hasMore = data.messages.length === PAGE_SIZE;
        renderTimeline();
        messagesBox.scrollTop = messagesBox.scrollHeight - fromBottom;
        return data.messages.length > 0;
    } catch (error) {
        toast(error.message, true);
        return false;
    }
}
$("load-older").addEventListener("click", loadOlder);

async function jumpTo(id) {
    showView("chat");
    if (id <= clearedUpTo) {
        toast("That message is in your cleared view. Restore it from Settings.");
        return;
    }
    while (!messages.has(id) && hasMore) {
        if (!await loadOlder()) break;
    }
    const node = timeline.querySelector(`[data-id="${id}"]`);
    if (!node) return;
    node.scrollIntoView({ block: "center" });
    node.classList.remove("highlight");
    void node.offsetWidth;                    // restart the highlight animation
    node.classList.add("highlight");
}


/* ==========================================================================
   Replies and reactions
   ========================================================================== */
function setReply(message) {
    replyTo = message.id;
    $("reply-name").textContent = `Replying to ${message.username}`;
    $("reply-preview").textContent = message.file ? message.file.name : message.message;
    $("reply-bar").classList.remove("hidden");
    messageInput.focus();
}

function cancelReply() {
    replyTo = null;
    $("reply-bar").classList.add("hidden");
}
$("reply-cancel").addEventListener("click", cancelReply);

function sendReaction(messageId, emoji) {
    if (!socket.connected) return toast("You are disconnected.", true);
    socket.emit("react", { message_id: messageId, emoji }, (reply) => {
        if (reply && !reply.ok) toast(reply.error, true);
    });
}

function fillReactions(container, message) {
    container.replaceChildren();
    REACTIONS.forEach((emoji) => {
        const users = message.reactions[emoji];
        if (!users || !users.length) return;
        const mine = users.some(isMine);
        const button = el("button", mine ? "reaction mine" : "reaction", `${emoji} ${users.length}`);
        button.type = "button";
        button.title = users.join(", ");
        button.addEventListener("click", () => sendReaction(message.id, emoji));
        container.appendChild(button);
    });
}

let reactionMenu = null;
function closeReactionMenu() {
    reactionMenu?.remove();
    reactionMenu = null;
}

function openReactionMenu(messageId, anchor) {
    closeReactionMenu();
    reactionMenu = el("div", "reaction-menu");
    REACTIONS.forEach((emoji) => {
        const button = el("button", "", emoji);
        button.type = "button";
        button.setAttribute("aria-label", `React ${emoji}`);
        button.addEventListener("click", () => { sendReaction(messageId, emoji); closeReactionMenu(); });
        reactionMenu.appendChild(button);
    });
    document.body.appendChild(reactionMenu);
    const box = anchor.getBoundingClientRect();
    const width = reactionMenu.offsetWidth;
    const left = Math.min(Math.max(8, box.left + box.width / 2 - width / 2), window.innerWidth - width - 8);
    const above = box.top - reactionMenu.offsetHeight - 6;
    reactionMenu.style.left = `${left}px`;
    reactionMenu.style.top = `${above > 8 ? above : box.bottom + 6}px`;
}

socket.on("reaction_update", ({ message_id: id, reactions }) => {
    const message = messages.get(id);
    if (!message) return;
    message.reactions = reactions;
    const node = timeline.querySelector(`[data-id="${id}"] .reactions`);
    if (!node) return;
    const pinned = isNearBottom();
    fillReactions(node, message);
    if (pinned) scrollToBottom();
});


/* ==========================================================================
   Composing and sending text
   ========================================================================== */
function resizeInput() {
    messageInput.style.height = "auto";
    messageInput.style.height = `${messageInput.scrollHeight}px`;
    const length = messageInput.value.length;
    $("char-count").textContent = length > MAX_MESSAGE - 200 ? `${length}/${MAX_MESSAGE}` : "";
}

$("message-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = messageInput.value.trim();
    if (!text && !pendingFiles.length) {
        messageInput.focus();
        return toast("Type a message or attach a file first.", true);
    }
    if (!socket.connected || !token) return toast("You are disconnected. Please wait…", true);
    if (text.length > MAX_MESSAGE) return toast(`Maximum ${MAX_MESSAGE} characters.`, true);

    let reply = replyTo;
    cancelReply();
    $("emoji-picker").classList.add("hidden");
    stopTyping();

    if (text) {
        messageInput.value = "";
        resizeInput();
        const textReply = reply;
        reply = null;                          // the reply belongs to the text, not the files
        socket.timeout(8000).emit("send_message", { message: text, reply_to: textReply },
            (error, answer) => {
                if (!error && answer.ok) return;
                if (!messageInput.value) { messageInput.value = text; resizeInput(); }
                toast(error ? "No answer from the server. Check the chat before resending." : answer.error, true);
            });
    }
    pendingFiles.forEach((file, index) => queueUpload(file, index === 0 ? reply : null));
    pendingFiles = [];
    renderPendingFiles();
});

messageInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && enterSends) {
        event.preventDefault();
        $("message-form").requestSubmit();
    }
});

// --- Typing indicator: sending side ---------------------------------------
let typing = false;
let typingSentAt = 0;
let typingTimer = null;

function stopTyping() {
    clearTimeout(typingTimer);
    if (typing && socket.connected) socket.emit("stop_typing");
    typing = false;
}

messageInput.addEventListener("input", () => {
    resizeInput();
    if (!messageInput.value.trim() || !socket.connected) return stopTyping();
    if (!typing || Date.now() - typingSentAt > 2000) {
        socket.emit("typing");
        typing = true;
        typingSentAt = Date.now();
    }
    clearTimeout(typingTimer);
    typingTimer = setTimeout(stopTyping, 2000);
});

// --- Typing indicator: receiving side -------------------------------------
const typers = new Map();          // username -> timer that expires it

function renderTypers() {
    const names = [...typers.keys()];
    if (names.length === 1) $("typing-text").textContent = `${names[0]} is typing...`;
    else if (names.length === 2) $("typing-text").textContent = `${names[0]} and ${names[1]} are typing...`;
    else if (names.length > 2) $("typing-text").textContent = "Several people are typing...";
    else $("typing-text").textContent = "";
    $("typing-indicator").classList.toggle("visible", names.length > 0);
}

function removeTyper(name) {
    clearTimeout(typers.get(name));
    typers.delete(name);
    renderTypers();
}

function clearTypers() {
    typers.forEach(clearTimeout);
    typers.clear();
    renderTypers();
}

socket.on("user_typing", ({ username }) => {
    clearTimeout(typers.get(username));
    typers.set(username, setTimeout(() => removeTyper(username), 5000));
    renderTypers();
});
socket.on("user_stopped_typing", ({ username }) => removeTyper(username));

// --- Emoji picker ----------------------------------------------------------
EMOJIS.forEach((emoji) => {
    const button = el("button", "", emoji);
    button.type = "button";
    button.addEventListener("click", () => {
        const { selectionStart: start, selectionEnd: end, value } = messageInput;
        if (value.length + emoji.length > MAX_MESSAGE) return;
        messageInput.setRangeText(emoji, start, end, "end");
        messageInput.focus();
        resizeInput();
    });
    $("emoji-picker").appendChild(button);
});
$("emoji-button").addEventListener("click", () => $("emoji-picker").classList.toggle("hidden"));


/* ==========================================================================
   Online users
   ========================================================================== */
function userItem(user) {
    const name = isMine(user.username) ? `${user.username} (you)` : user.username;
    const who = el("div", "who");
    who.append(el("b", "", name), el("span", "", "Online"));
    const item = el("li");
    item.append(avatarEl(user.username, user.avatar), who);
    item.title = `${name} is online`;
    return item;
}

function renderUsers(users) {
    $("panel-users").replaceChildren(...users.map(userItem));
    document.querySelectorAll(".online-count").forEach((n) => { n.textContent = users.length; });
}

socket.on("user_list", ({ users }) => {
    renderUsers(users);
    typers.forEach((_, name) => { if (!users.some((u) => u.username === name)) removeTyper(name); });
});


/* ==========================================================================
   Files: cards, shared files list
   ========================================================================== */
function fileCard(file, inChat) {
    const card = el("div", "file-card");

    if (file.preview_url && file.available) {
        const link = el("a");
        link.href = file.preview_url;
        link.target = "_blank";
        link.rel = "noopener";
        const image = el("img", "file-preview");
        image.alt = file.name;
        if (!inChat) image.loading = "lazy";
        // The picture makes the message taller after it loads: stay at the bottom.
        if (inChat) image.addEventListener("load", () => {
            const gap = messagesBox.scrollHeight - messagesBox.scrollTop - messagesBox.clientHeight;
            if (gap < image.offsetHeight + 120) scrollToBottom();
        });
        image.src = file.preview_url;
        link.appendChild(image);
        card.appendChild(link);
    }

    const main = el("div", "file-main");
    const badge = el("span", `file-icon ${file.category}`);
    badge.appendChild(icon(file.category === "other" ? "file" : `file-${file.category}`));

    const details = el("div", "file-details");
    details.appendChild(el("span", "file-name", file.name));
    details.appendChild(el("span", "file-info",
        `${file.extension.toUpperCase()} · ${formatSize(file.size)}`));
    details.appendChild(el("span", "file-info",
        `${file.uploaded_by} · ${formatDateTime(file.uploaded_at)}`));
    if (!file.available) details.appendChild(el("span", "file-missing", "No longer on the host"));
    main.append(badge, details);

    if (file.available) {
        const download = el("a", "icon-button file-download");
        download.href = file.download_url;
        download.setAttribute("download", file.name);
        download.title = "Download";
        download.setAttribute("aria-label", `Download ${file.name}`);
        download.appendChild(icon("download"));
        main.appendChild(download);
    }
    card.appendChild(main);
    return card;
}

function recentItem(file) {
    const item = el("li");
    const row = el(file.available ? "a" : "span", file.available ? "" : "gone");
    if (file.available) {
        row.href = file.download_url;
        row.setAttribute("download", file.name);
        row.title = `Download ${file.name}`;
    }
    const badge = el("span", `file-icon ${file.category}`);
    badge.appendChild(icon(`file-${file.category}`));
    const info = el("div", "info");
    info.append(el("span", "", file.name),
        el("span", "muted", `${formatSize(file.size)} · ${file.uploaded_by}`));
    row.append(badge, info);
    item.appendChild(row);
    return item;
}

let filesRequest = 0;
let refreshTimer = null;

/** Reload the side panel (and the Shared Files page if it is open). */
function refreshFiles() {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(async () => {
        if (!token) return;
        try {
            const { files } = await api("/api/files");
            $("recent-files").replaceChildren(...files.slice(0, 6).map(recentItem));
            if (!files.length) $("recent-files").appendChild(el("li", "muted", "No files shared yet."));
            $("file-total").textContent = files.length ? `(${files.length})` : "";
        } catch { /* the connection status already tells the user */ }
        if (currentView === "files") loadFilesPage();
    }, 150);
}

async function loadFilesPage() {
    const request = ++filesRequest;
    const search = $("files-search").value.trim();
    const type = $("files-filter").value;
    try {
        const { files } = await api(`/api/files?${new URLSearchParams({ q: search, type })}`);
        if (request !== filesRequest) return;          // a newer search is running
        $("files-grid").replaceChildren(...files.map((f) => fileCard(f, false)));
        $("files-status").textContent = files.length
            ? `${files.length} file${files.length === 1 ? "" : "s"}`
            : (search || type ? "No files match your search." : "No files have been shared yet.");
    } catch (error) {
        $("files-status").textContent = error.message;
    }
}
$("files-search").addEventListener("input", loadFilesPage);
$("files-filter").addEventListener("change", loadFilesPage);


/* ==========================================================================
   Files: choosing, drag and drop, uploading with progress
   ========================================================================== */
function addFiles(fileList) {
    for (const file of fileList) {
        const extension = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
        if (!ALLOWED_EXTENSIONS.has(extension)) {
            toast(`"${file.name}": this file type is not allowed.`, true);
        } else if (file.size === 0) {
            toast(`"${file.name}" is empty (folders cannot be shared).`, true);
        } else if (file.size > MAX_FILE_MB * 1024 * 1024) {
            toast(`"${file.name}" is larger than ${MAX_FILE_MB} MB.`, true);
        } else {
            pendingFiles.push(file);
        }
    }
    renderPendingFiles();
    showView("chat");
}

function renderPendingFiles() {
    $("pending-files").replaceChildren(...pendingFiles.map((file, index) => {
        const item = el("li");
        item.append(
            el("span", "name", file.name),
            el("span", "size", formatSize(file.size)),
            iconButton("close", `Remove ${file.name}`, () => {
                pendingFiles.splice(index, 1);
                renderPendingFiles();
            }));
        return item;
    }));
}

$("attach-button").addEventListener("click", () => fileInput.click());
$("share-dropzone").addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
    addFiles(fileInput.files);
    fileInput.value = "";                       // so the same file can be chosen again
});

const dragsFiles = (event) => event.dataTransfer?.types.includes("Files");
const mainArea = document.querySelector(".main");
// Stop the browser from opening a file that is dropped outside the chat.
["dragover", "drop"].forEach((type) => window.addEventListener(type, (e) => {
    if (dragsFiles(e)) e.preventDefault();
}));
["dragenter", "dragover"].forEach((type) => mainArea.addEventListener(type, (e) => {
    if (dragsFiles(e)) $("drop-overlay").classList.remove("hidden");
}));
mainArea.addEventListener("dragleave", (e) => {
    if (!mainArea.contains(e.relatedTarget)) $("drop-overlay").classList.add("hidden");
});
mainArea.addEventListener("drop", (e) => {
    e.preventDefault();
    $("drop-overlay").classList.add("hidden");
    if (dragsFiles(e)) addFiles(e.dataTransfer.files);
});

function queueUpload(file, reply) {
    const item = { file, reply, row: el("li"), status: el("span", "status", "Waiting…"),
                   bar: el("progress"), xhr: null };
    item.bar.max = 100;
    item.bar.value = 0;
    item.button = iconButton("close", "Cancel upload", () => {
        if (item.xhr && item === activeUpload) item.xhr.abort();
        else {
            const index = uploadQueue.indexOf(item);
            if (index >= 0) uploadQueue.splice(index, 1);
            item.row.remove();
        }
    });
    item.row.append(el("span", "name", file.name), item.status, item.button, item.bar);
    $("upload-list").appendChild(item.row);
    uploadQueue.push(item);
    nextUpload();
}

/** Files are uploaded one at a time with an ordinary HTTP POST (not Socket.IO). */
function nextUpload() {
    if (activeUpload || !uploadQueue.length) return;
    const item = activeUpload = uploadQueue.shift();
    item.row.classList.remove("failed");
    item.status.textContent = "0%";

    const form = new FormData();
    form.append("file", item.file);
    if (item.reply) form.append("reply_to", item.reply);

    // XMLHttpRequest (unlike fetch) reports upload progress.
    const xhr = item.xhr = new XMLHttpRequest();
    xhr.upload.addEventListener("progress", (e) => {
        if (!e.lengthComputable) return;
        const percent = Math.round((e.loaded / e.total) * 100);
        item.bar.value = percent;
        item.status.textContent = percent < 100 ? `${percent}%` : "Saving…";
    });

    const finish = () => { activeUpload = null; nextUpload(); };
    const fail = (reason) => {
        item.row.classList.add("failed");
        item.status.textContent = "Failed";
        toast(`"${item.file.name}": ${reason}`, true);
        if (!item.retry) {
            item.retry = el("button", "button subtle small", "Retry");
            item.retry.type = "button";
            item.retry.addEventListener("click", () => {
                item.retry.remove();
                item.retry = null;
                uploadQueue.push(item);
                item.status.textContent = "Waiting…";
                nextUpload();
            });
            item.status.after(item.retry);
        }
        finish();
    };

    xhr.addEventListener("load", () => {
        if (xhr.status === 201) {
            item.bar.value = 100;
            item.row.classList.add("done");
            item.status.textContent = "Shared ✓";
            item.button.remove();
            setTimeout(() => item.row.remove(), 2500);
            return finish();
        }
        let reason = `upload failed (${xhr.status}).`;
        try { reason = JSON.parse(xhr.responseText).error || reason; } catch { /* not JSON */ }
        fail(reason);
    });
    xhr.addEventListener("error", () => fail("the upload was interrupted. Check the connection."));
    xhr.addEventListener("abort", () => { item.row.remove(); finish(); });

    xhr.open("POST", "/api/upload");
    xhr.setRequestHeader("X-Linkup-Token", token || "");
    xhr.send(form);
}


/* ==========================================================================
   Message search
   ========================================================================== */
let searchTimer = null;
let searchRequest = 0;

function highlighted(text, word) {
    const holder = el("span");
    const at = text.toLowerCase().indexOf(word.toLowerCase());
    if (at < 0) { holder.textContent = text.slice(0, 160); return holder; }
    const start = Math.max(0, at - 50);
    holder.append(
        (start ? "…" : "") + text.slice(start, at),
        el("mark", "", text.slice(at, at + word.length)),
        text.slice(at + word.length, at + word.length + 100));
    return holder;
}

async function runSearch() {
    const word = $("search-input").value.trim();
    const request = ++searchRequest;
    if (!word) {
        $("search-results").replaceChildren();
        $("search-status").textContent = "";
        return;
    }
    try {
        const { results } = await api(`/api/search?${new URLSearchParams({ q: word })}`);
        if (request !== searchRequest) return;
        $("search-status").textContent = results.length
            ? `${results.length} match${results.length === 1 ? "" : "es"}` : "No messages found.";
        $("search-results").replaceChildren(...results.map((message) => {
            const item = el("li");
            const button = el("button");
            button.type = "button";
            button.append(
                el("span", "muted", `${message.username} · ${formatDateTime(message.timestamp)}`),
                highlighted(message.file ? `📎 ${message.file.name}` : message.message, word));
            button.addEventListener("click", () => jumpTo(message.id));
            item.appendChild(button);
            return item;
        }));
    } catch (error) {
        $("search-status").textContent = error.message;
    }
}

function closeSearch() {
    $("search-panel").classList.add("hidden");
    $("search-input").value = "";
    runSearch();
}
$("search-button").addEventListener("click", () => {
    showView("chat");
    $("search-panel").classList.remove("hidden");
    $("search-input").focus();
});
$("search-close").addEventListener("click", closeSearch);
$("search-input").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(runSearch, 250);
});


/* ==========================================================================
   Views, panels, dialogs
   ========================================================================== */
const VIEW_TITLES = { chat: "Group Chat", share: "File Sharing", files: "Shared Files" };

function setUnread(count) {
    unread = count;
    $("unread-badge").textContent = count > 99 ? "99+" : count;
    $("unread-badge").classList.toggle("hidden", count === 0);
    document.title = count ? `(${count}) LINKUP` : "LINKUP – Offline LAN Messenger";
}

function showView(name) {
    currentView = name;
    Object.keys(VIEW_TITLES).forEach((v) => $(`view-${v}`).classList.toggle("hidden", v !== name));
    document.querySelectorAll(".nav-item[data-view]").forEach((b) =>
        b.classList.toggle("active", b.dataset.view === name));
    $("view-title").textContent = VIEW_TITLES[name];
    closeDrawers();
    if (name === "files") loadFilesPage();
    if (name === "chat") setUnread(0);
}
document.querySelectorAll("[data-view]").forEach((button) =>
    button.addEventListener("click", () => showView(button.dataset.view)));
document.addEventListener("visibilitychange", () => {
    if (!document.hidden && currentView === "chat") setUnread(0);
});

const narrowScreen = window.matchMedia("(max-width: 1100px)");
if (load(localStorage, "linkup.panelCollapsed")) appRoot.classList.add("panel-collapsed");

function closeDrawers() {
    appRoot.classList.remove("menu-open", "panel-open");
    $("scrim").classList.add("hidden");
}

function togglePanel() {
    if (narrowScreen.matches) {
        const open = appRoot.classList.toggle("panel-open");
        $("scrim").classList.toggle("hidden", !open);
    } else {
        save(localStorage, "linkup.panelCollapsed", appRoot.classList.toggle("panel-collapsed"));
    }
}
$("panel-button").addEventListener("click", togglePanel);
$("users-nav").addEventListener("click", () => {
    showView("chat");
    // Make sure the people panel is visible (it may be collapsed or off-screen).
    if (narrowScreen.matches) {
        if (!appRoot.classList.contains("panel-open")) togglePanel();
    } else if (appRoot.classList.contains("panel-collapsed")) {
        togglePanel();
    }
});
$("panel-close").addEventListener("click", togglePanel);
narrowScreen.addEventListener("change", closeDrawers);
$("menu-button").addEventListener("click", () => {
    appRoot.classList.add("menu-open");
    $("scrim").classList.remove("hidden");
});
$("scrim").addEventListener("click", closeDrawers);

$("clear-button").addEventListener("click", async () => {
    const ok = await askConfirm("Clear your chat view?",
        "Messages are hidden on this screen only. Nothing is deleted for other users.", "Clear");
    if (!ok || !me) return;
    clearedUpTo = lastMessageId();
    notes = [];
    save(localStorage, `linkup.cleared.${me.username.toLowerCase()}`, clearedUpTo);
    cancelReply();
    showView("chat");
    refreshTimeline(true);
});

$("settings-button").addEventListener("click", () => {
    closeDrawers();
    $("setting-enter").checked = enterSends;
    $("restore-button").disabled = clearedUpTo === 0;
    $("settings-dialog").showModal();
});
$("setting-enter").addEventListener("change", (event) => {
    enterSends = event.target.checked;
    save(localStorage, "linkup.enterSends", enterSends);
});
$("restore-button").addEventListener("click", () => {
    clearedUpTo = 0;
    save(localStorage, `linkup.cleared.${me.username.toLowerCase()}`, null);
    refreshTimeline(true);
    $("restore-button").disabled = true;
    toast("Cleared messages are visible again.");
});

// --- Network information ---------------------------------------------------
async function loadNetworkInfo() {
    try {
        const info = await api("/api/network");
        const address = `${info.ip || location.hostname}:${info.port}`;
        document.querySelector(".network-address").textContent = address;
        $("info-ip").textContent = info.ip || "Not detected";
        $("info-port").textContent = info.port;
        $("info-users").textContent = info.users;
        $("info-status").textContent = info.status;
        $("info-mode").textContent = info.mode;
        $("info-url").textContent = `http://${address}`;
    } catch {
        $("info-status").textContent = "Server unreachable";
    }
    const transport = socket.connected ? socket.io.engine.transport.name : null;
    $("info-transport").textContent =
        transport === "websocket" ? "WebSocket" : transport === "polling" ? "HTTP long-polling" : "Not connected";
}

document.querySelectorAll(".open-network").forEach((button) => button.addEventListener("click", () => {
    closeDrawers();
    loadNetworkInfo();
    $("network-dialog").showModal();
}));

$("copy-url").addEventListener("click", () => {
    // navigator.clipboard only exists on https/localhost, so select-and-copy instead.
    const range = document.createRange();
    range.selectNodeContents($("info-url"));
    getSelection().removeAllRanges();
    getSelection().addRange(range);
    $("copy-url").textContent = document.execCommand("copy") ? "Copied ✓" : "Press Ctrl+C";
    setTimeout(() => { $("copy-url").textContent = "Copy"; }, 2000);
});

// Close pop-ups when clicking elsewhere or pressing Escape.
document.addEventListener("click", (event) => {
    if (reactionMenu && !reactionMenu.contains(event.target) && !event.target.closest(".message-actions")) {
        closeReactionMenu();
    }
    if (!event.target.closest("#emoji-picker, #emoji-button")) $("emoji-picker").classList.add("hidden");
});
document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    closeReactionMenu();
    closeDrawers();
    $("emoji-picker").classList.add("hidden");
    if (!$("search-panel").classList.contains("hidden")) closeSearch();
    else cancelReply();
});

// --- Start -----------------------------------------------------------------
const previous = load(sessionStorage, "linkup.session");
if (previous) {
    $("username-input").value = previous.username;
}
setStatus("connecting", "Connecting…");
