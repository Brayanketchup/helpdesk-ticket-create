"""Create a support ticket through the helpdesk's own API, with files attached.

Preview is the default: it checks everything against the service's own lists and prints
what would be sent. Nothing is created without --create. After creating, it reads the
ticket back and checks that the note matches and every file arrived.

    python ticket_create.py --lists
    python ticket_create.py --title "Export fails on large reports" --dept IT --type 1 \\
        --note-file note.txt --attach error.png
    python ticket_create.py ... --create

Settings: config.json next to this file (see config.example.json), or --config.
TICKET_CREATE_BASE_URL and TICKET_CREATE_TOKEN override it. Python 3.10+, no packages needed.

Exit codes: 0 done (or a clean preview), 1 the service refused it, 2 the input is not ready,
3 created but the read-back differs, 4 no answer after sending (it may exist: check first).
"""
import argparse
import json
import mimetypes
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULTS = json.loads((HERE / "config.example.json").read_text(encoding="utf-8"))
DEFAULTS["base_url"] = ""
ENV = {"base_url": "TICKET_CREATE_BASE_URL", "token": "TICKET_CREATE_TOKEN"}
REPEAT_WINDOW = timedelta(hours=24)


class NoAnswer(Exception):
    """The request may or may not have reached the service."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirected POST silently becomes a GET, and a redirect can carry the token to another host."""

    def redirect_request(self, *args):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def load_config(path=None):
    cfg = json.loads(json.dumps(DEFAULTS))
    f = Path(path) if path else HERE / "config.json"
    if path and not f.exists():
        raise SystemExit(f"Config not found: {f}")
    if f.exists():
        for k, v in json.loads(f.read_text(encoding="utf-8")).items():
            if k not in cfg:
                raise SystemExit(f"{f}: unknown setting {k!r}")
            if isinstance(cfg[k], dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    for key, var in ENV.items():
        if os.environ.get(var):
            cfg[key] = os.environ[var]
    return cfg


class Api:
    def __init__(self, cfg):
        if not cfg["base_url"]:
            raise SystemExit("No ticket service configured: set base_url in config.json or TICKET_CREATE_BASE_URL.")
        self.cfg, self.base = cfg, cfg["base_url"].rstrip("/")
        self.headers = {"User-Agent": "helpdesk-ticket-create/1.0", **cfg["headers"]}
        if cfg["token"]:
            self.headers["Authorization"] = f"Bearer {cfg['token']}"

    def call(self, endpoint, body=None, content_type=None, timeout=60, **parts):
        path = self.cfg["endpoints"][endpoint].format(**{k: urllib.parse.quote(str(v), safe="") for k, v in parts.items()})
        headers = {**self.headers, **({"Content-Type": content_type} if content_type else {})}
        req = urllib.request.Request(self.base + path, data=body, headers=headers, method="POST" if body is not None else "GET")
        try:
            with OPENER.open(req, timeout=timeout) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except OSError as e:  # URLError, timeouts and dropped connections
            raise NoAnswer(str(getattr(e, "reason", e))) from e
        try:
            return status, json.loads(raw.decode("utf-8", "replace")), raw
        except ValueError:
            return status, None, raw


def quoted(name):
    """A file or field name inside a multipart header, escaped the way browsers do it."""
    return name.replace("\r", "%0D").replace("\n", "%0A").replace('"', "%22")


def multipart(fields, files):
    """fields: [(name, text)]; files: [(field, filename, bytes, mime)]."""
    boundary = "----ticket" + uuid.uuid4().hex
    out = []
    for name, value in fields:
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{quoted(name)}"\r\n\r\n{value}\r\n'.encode())
    for name, filename, data, mime in files:
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{quoted(name)}"; '
                   f'filename="{quoted(filename)}"\r\nContent-Type: {mime}\r\n\r\n'.encode())
        out += [data, b"\r\n"]
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), "multipart/form-data; boundary=" + boundary


def read_files(paths, limits):
    files, problems = [], []
    for p in map(Path, paths):
        if not p.is_file():
            problems.append(f"attachment not found: {p}")
            continue
        mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        size = p.stat().st_size
        if not mime.startswith(tuple(limits["file_types"])):
            problems.append(f"{p.name}: type {mime} is not allowed")
        elif size > limits["max_file_mb"] * 1024 * 1024:
            problems.append(f"{p.name}: {size / 1048576:.1f} MB is over the {limits['max_file_mb']} MB limit")
        else:
            files.append((p.name, p.read_bytes(), mime))
    return files, problems


def choices(lists, key):
    return {str(c["value"]): str(c["label"]) for c in lists.get(key) or []}


def build(a, cfg, lists):
    """Everything about the ticket, plus the list of problems that stop it."""
    lim, resp, problems = cfg["limits"], cfg["response"], []
    note = (Path(a.note_file).read_text(encoding="utf-8-sig") if a.note_file else a.note or "").strip()
    title = " ".join((a.title or "").split())
    if not lim["title_min"] <= len(title) <= lim["title_max"]:
        problems.append(f"title is {len(title)} characters; it must be {lim['title_min']}-{lim['title_max']}")
    if len(note) < lim["note_min"]:
        problems.append(f"note is {len(note)} characters; at least {lim['note_min']}")
    labels = {}
    for what, value, key in (("department", a.dept, "departments"), ("type", a.type, "types")):
        known = choices(lists, resp[key])
        labels[what] = known.get(str(value), "?")
        if str(value) not in known:
            problems.append(f"{what} {value!r} is not one of: " + ", ".join(f"{k}={v}" for k, v in known.items()))
    user_id, user_name = a.user_id or cfg["user_id"], a.user_name or cfg["user_name"]
    if not user_id or not user_name:
        problems.append("no author: set user_id and user_name in config.json, or pass --user-id and --user-name")
    files, file_problems = read_files(a.attach, lim)
    values = {"title": title, "note": note, "department": a.dept, "type": a.type, "source": a.source,
              "record_type": a.rec_type, "record_id": a.rec_id, "user_id": user_id, "user_name": user_name}
    return {"values": values, "labels": labels, "files": files, "problems": problems + file_problems}


def show(t):
    v = t["values"]
    print("Ticket preview")
    print(f"  Title      : {v['title']}  ({len(v['title'])} chars)")
    print(f"  Department : {v['department']} ({t['labels']['department']})")
    print(f"  Type       : {v['type']} ({t['labels']['type']})")
    if v["source"]:
        print(f"  Source     : {v['source']}")
    if v["record_type"] or v["record_id"]:
        print(f"  Record     : {v['record_type'] or ''} {v['record_id'] or ''}")
    print(f"  Author     : {v['user_name']} ({v['user_id']})")
    print("  Attachments: " + (", ".join(f"{n} ({len(d) // 1024} KB)" for n, d, _ in t["files"]) or "none"))
    print("  Note:")
    for line in v["note"].splitlines():
        print("    " + line)


def recent_same_title(log, title, now=None):
    """The id of a ticket created from this PC in the last day with the same title, or None."""
    now = now or datetime.now()
    if not log.exists():
        return None
    for line in reversed(log.read_text(encoding="utf-8").splitlines()):
        parts = line.split("\t")
        if len(parts) >= 3 and parts[2].lower() == title.lower() and now - datetime.fromisoformat(parts[0]) < REPEAT_WINDOW:
            return parts[1]
    return None


def same_text(a, b):
    """Equal apart from line endings and surrounding space, which services often normalize."""
    norm = lambda s: re.sub(r"\r\n?", "\n", s or "").strip()
    return norm(a) == norm(b)


def create(api, cfg, t, log):
    v, names, resp = t["values"], cfg["fields"], cfg["response"]
    fields = [(names[k], v[k]) for k in v if v[k] not in (None, "")]
    body, ctype = multipart(fields, [(names["files"], n, d, m) for n, d, m in t["files"]])
    try:
        status, data, raw = api.call("create", body, ctype, timeout=120)
    except NoAnswer as e:
        print(f"\nNO ANSWER: {e}\nThe ticket may exist. Look for it in the helpdesk before trying again.")
        return 4
    ticket = data.get(resp["id"]) if isinstance(data, dict) else None
    if status not in (200, 201) or not ticket:
        print(f"\nCREATE FAILED (HTTP {status}): {raw[:500].decode('utf-8', 'replace')}")
        return 1
    print(f"\nCreated: {ticket}")
    try:
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')}\t{ticket}\t{v['title']}\t{len(t['files'])} files\n")
    except OSError as e:
        print(f"warning: could not write {log.name}: {e}")
    try:
        status, detail, _ = api.call("detail", ticket=ticket)
    except NoAnswer as e:
        status, detail = f"no answer ({e})", None
    if not isinstance(detail, dict):
        print(f"Read back: failed, HTTP {status}. The ticket was created; check it in the helpdesk.")
        return 3
    note_ok = same_text(detail.get(resp["note"]), v["note"])
    got = [f.get(resp["file_name"]) if isinstance(f, dict) else str(f) for f in detail.get(resp["files"]) or []]
    print(f"Read back: note {'matches' if note_ok else 'DIFFERS'}, {len(got)} of {len(t['files'])} files on the ticket")
    return 0 if note_ok and len(got) == len(t["files"]) else 3


def main(argv=None):
    p = argparse.ArgumentParser(description="Create a support ticket through the helpdesk API (preview unless --create).")
    p.add_argument("--title")
    p.add_argument("--note", help="ticket text")
    p.add_argument("--note-file", help="read the ticket text from this UTF-8 file")
    p.add_argument("--dept", help="department code (see --lists)")
    p.add_argument("--type", help="ticket type (see --lists)")
    p.add_argument("--source", help="where the problem was seen, e.g. a site name")
    p.add_argument("--rec-type", help="related record type, e.g. order")
    p.add_argument("--rec-id", help="related record id")
    p.add_argument("--attach", action="append", default=[], help="file to attach; repeat for several")
    p.add_argument("--user-id")
    p.add_argument("--user-name")
    p.add_argument("--create", action="store_true", help="really create the ticket")
    p.add_argument("--again", action="store_true", help="create it even if one with this title was created in the last 24 hours")
    p.add_argument("--lists", action="store_true", help="print the departments and types the service accepts")
    p.add_argument("--config")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    api = Api(cfg)
    try:
        status, lists, raw = api.call("lists")
    except NoAnswer as e:
        raise SystemExit(f"Cannot reach the ticket service: {e}")
    if status != 200 or not isinstance(lists, dict):
        raise SystemExit(f"Could not read the lists (HTTP {status}): {raw[:300].decode('utf-8', 'replace')}")
    if a.lists:
        for key in ("departments", "types"):
            print(f"{key:12}: " + ", ".join(f"{k}={v}" for k, v in choices(lists, cfg["response"][key]).items()))
        return 0
    if a.note_file and not Path(a.note_file).is_file():
        raise SystemExit(f"Note file not found: {a.note_file}")

    t = build(a, cfg, lists)
    log = (Path(a.config).resolve().parent if a.config else HERE) / "created_tickets.log"
    earlier = recent_same_title(log, t["values"]["title"])
    if earlier and a.create and not a.again:
        t["problems"].append(f"{earlier} was created with this title in the last 24 hours; pass --again to create another")
    show(t)
    if t["problems"]:
        print("\nNOT READY:")
        for problem in t["problems"]:
            print("  - " + problem)
        return 2
    if not a.create:
        print("\nPreview only. Add --create to create it.")
        return 0
    return create(api, cfg, t, log)


if __name__ == "__main__":
    sys.exit(main())
