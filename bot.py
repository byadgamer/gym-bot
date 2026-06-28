import os
import json
import re
import base64
import urllib.request
import urllib.error
import threading
import time

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
GITHUB_TOKEN       = os.environ.get("GITHUB_TOKEN")
GITHUB_USER        = "byadgamer"
GITHUB_REPO        = "workout-tracker"
DATA_FILE          = "data.json"
YOUR_TELEGRAM_ID   = "932133405"

ALLOWED_MUSCLE_GROUPS = {"Chest","Back","Shoulders","Biceps","Triceps","Legs","Core","Abs"}
ALLOWED_SESSION_TYPES = {"Push","Pull","Legs","Cardio","Other"}

# ── TELEGRAM ──
def tg(method, payload):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())

def send(msg):
    try:
        tg("sendMessage", {"chat_id": YOUR_TELEGRAM_ID, "text": msg, "parse_mode": "HTML"})
    except Exception as e:
        print(f"Send failed: {e}")

def get_updates(offset=None):
    payload = {"timeout": 30, "allowed_updates": ["message"]}
    if offset:
        payload["offset"] = offset
    try:
        r = tg("getUpdates", payload)
        return r.get("result", [])
    except:
        return []

# ── GITHUB ──
def github_req(method, path, body=None):
    url = f"https://api.github.com/repos/{GITHUB_USER}/{GITHUB_REPO}/contents/{path}"
    headers = {
        "Authorization": f"token {GITHUB_TOKEN}",
        "Accept": "application/vnd.github.v3+json",
        "Content-Type": "application/json",
        "User-Agent": "gym-logger-bot"
    }
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise Exception(f"GitHub {method} failed {e.code}: {e.read().decode()}")

def get_data():
    resp = github_req("GET", DATA_FILE)
    content = base64.b64decode(resp["content"]).decode()
    return json.loads(content), resp["sha"]

def put_data(data, sha, message):
    content = base64.b64encode(json.dumps(data, indent=2).encode()).decode()
    github_req("PUT", DATA_FILE, {"message": message, "content": content, "sha": sha})

# ── PARSE & VALIDATE ──
def extract_json(text):
    match = re.search(r'---JSON---\s*(\{.*)', text, re.DOTALL)
    if not match:
        return None
    raw = match.group(1).strip()
    depth, end = 0, 0
    for i, c in enumerate(raw):
        if c == '{': depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    return json.loads(raw[:end])

def validate(session):
    warnings = []
    if session.get("session_type") not in ALLOWED_SESSION_TYPES:
        warnings.append(f"⚠️ Unknown session_type '{session.get('session_type')}' — set to Other")
        session["session_type"] = "Other"
    for ex in session.get("exercises", []):
        mg = ex.get("muscle_group","")
        if mg not in ALLOWED_MUSCLE_GROUPS:
            warnings.append(f"⚠️ '{ex['name']}' has unknown muscle_group '{mg}' — check manually")
        if "verify" in (ex.get("notes") or "").lower():
            warnings.append(f"⚠️ '{ex['name']}' flagged for manual muscle_group check")
        for s in ex.get("sets", []):
            raw = s.get("weight", 0)
            rounded = round(raw * 2) / 2
            if rounded != raw:
                warnings.append(f"ℹ️ Weight {raw} on '{ex['name']}' rounded to {rounded}")
                s["weight"] = rounded
            s["reps"] = int(s.get("reps", 0))
    return session, warnings

# ── PROCESS MESSAGE ──
def process(text):
    # extract JSON
    try:
        session = extract_json(text)
    except Exception as e:
        send(f"❌ Could not parse JSON.\nError: {e}\n\nMake sure you copy the full ChatGPT response including the ---JSON--- block.")
        return

    if not session:
        send("❌ No ---JSON--- block found.\n\nCopy the full ChatGPT response — don't just send the JSON part.")
        return

    session, warnings = validate(session)
    date  = session.get("date", "unknown")
    stype = session.get("session_type", "?")

    # fetch data.json
    try:
        data, sha = get_data()
    except Exception as e:
        send(f"❌ Could not fetch data.json from GitHub.\nError: {e}")
        return

    # duplicate check
    if date in [s["date"] for s in data.get("sessions", [])]:
        send(f"⚠️ Session for <b>{date}</b> already exists.\n\nDelete it from GitHub data.json first if you want to replace it.")
        return

    # append session
    data.setdefault("sessions", []).append(session)

    # weight entry
    bs = session.get("body_stats", {})
    if bs.get("weight_kg"):
        data.setdefault("weight_entries", [])
        if not any(e["date"] == date for e in data["weight_entries"]):
            data["weight_entries"].append({"date": date, "value": bs["weight_kg"], "note": bs.get("note","")})

    # protein entry
    if session.get("protein_g"):
        data.setdefault("protein_entries", [])
        if not any(e["date"] == date for e in data["protein_entries"]):
            data["protein_entries"].append({"date": date, "value": session["protein_g"], "note": ""})

    # push to github
    try:
        put_data(data, sha, f"Log {stype} {date}")
    except Exception as e:
        send(f"❌ Failed to save to GitHub.\nError: {e}")
        return

    # confirmation
    ex_count = len(session.get("exercises", []))
    cardio   = session.get("cardio", [])
    rating   = session.get("rating")

    lines = [
        f"✅ <b>{stype} Day — {date}</b> logged!",
        f"📊 {ex_count} exercises saved",
    ]
    if cardio:
        c = cardio[0]
        lines.append(f"🏃 Cardio: {c.get('type','')} {c.get('duration_min','')}min")
    if rating:
        lines.append(f"⭐ Rating: {rating}/10")
    if bs.get("weight_kg"):
        lines.append(f"⚖️ Weight: {bs['weight_kg']} kg logged")
    if session.get("protein_g"):
        lines.append(f"🥩 Protein: {session['protein_g']}g logged")
    if warnings:
        lines.append("")
        lines += warnings
    lines += ["", "🌐 Site updates in ~60 seconds"]
    send("\n".join(lines))
    print(f"Logged: {date} {stype}")

# ── MAIN LOOP ──
def main():
    print("Gym bot started, polling Telegram...")
    send("🤖 Gym logger bot is online! Paste your ChatGPT workout response here anytime.")
    offset = None
    while True:
        try:
            updates = get_updates(offset)
            for u in updates:
                offset = u["update_id"] + 1
                msg = u.get("message", {})
                text = msg.get("text", "")
                chat_id = str(msg.get("chat", {}).get("id", ""))
                if chat_id != YOUR_TELEGRAM_ID:
                    continue  # ignore messages not from you
                if "---JSON---" in text:
                    threading.Thread(target=process, args=(text,), daemon=True).start()
                elif text.strip().lower() in ["/start", "/help", "hi", "hello", "test"]:
                    send("👋 Ready! Paste your full ChatGPT workout response (including the ---JSON--- block) and I'll log it automatically.")
        except Exception as e:
            print(f"Poll error: {e}")
            time.sleep(5)

if __name__ == "__main__":
    main()
