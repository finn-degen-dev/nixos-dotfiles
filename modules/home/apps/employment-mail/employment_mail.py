#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import email
from email import policy
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
import imaplib
import json
import mimetypes
import os
from pathlib import Path
import re
import smtplib
import sys
import time
from typing import Any


MAIL_DIR = Path(os.environ.get("EMPLOYMENT_MAIL_DIR") or (Path.home() / "Employment" / "mail"))
IMAP_HOST = os.environ.get("EMPLOYMENT_MAIL_IMAP_HOST", "imap.gmail.com")
SMTP_HOST = os.environ.get("EMPLOYMENT_MAIL_SMTP_HOST", "smtp.gmail.com")
MAIL_USER = os.environ.get("EMPLOYMENT_MAIL_USER", "finn.degen.dev@gmail.com")
FROM_NAME = os.environ.get("EMPLOYMENT_MAIL_FROM_NAME", "Finn Degen")
PASS_FILE = Path(
    os.environ.get("EMPLOYMENT_MAIL_PASS_FILE")
    or (Path.home() / ".config" / "employment-mail" / ".gmail-app-password")
)

STATE_FILE = MAIL_DIR / ".sync_state.json"
INDEX_FILE = MAIL_DIR / "INDEX.md"
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024

LIST_LINE_RE = re.compile(r'^\(([^)]*)\)\s+(?:"[^"]*"|NIL)\s+(.+)$')
UIDVALIDITY_RE = re.compile(r"UIDVALIDITY\s+(\d+)", re.IGNORECASE)


class _HTMLTextExtractor(HTMLParser):
    BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "hr"}
    SKIP_TAGS = {"script", "style", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._chunks.append(data)

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        lines = [line.rstrip() for line in raw.splitlines()]
        text = "\n".join(lines)
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def html_to_text(raw_html: str) -> str:
    parser = _HTMLTextExtractor()
    parser.feed(raw_html)
    parser.close()
    return parser.get_text()


def load_password() -> str:
    if not PASS_FILE.is_file():
        raise SystemExit(
            f"Error: Password file not found at {PASS_FILE}. "
            "Make sure 'employment_gmail_app_password' exists in SOPS and run 'nrs'."
        )
    pw = "".join(PASS_FILE.read_text(encoding="utf-8").split())
    if not pw:
        raise SystemExit(f"Error: Password file {PASS_FILE} is empty.")
    return pw


def quote_mailbox(name: str) -> str:
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def unquote_mailbox(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = s[1:-1]
        s = s.replace('\\"', '"').replace("\\\\", "\\")
    return s


def list_mailboxes(imap: imaplib.IMAP4_SSL) -> list[tuple[set[str], str]]:
    typ, data = imap.list()
    if typ != "OK" or not data:
        return []
    result: list[tuple[set[str], str]] = []
    for entry in data:
        if isinstance(entry, tuple):
            line = entry[0].decode("latin-1", errors="replace")
        elif isinstance(entry, bytes):
            line = entry.decode("latin-1", errors="replace")
        else:
            continue
        m = LIST_LINE_RE.match(line.strip())
        if not m:
            continue
        flags = {tok.lower() for tok in m.group(1).split() if tok}
        mb = unquote_mailbox(m.group(2))
        result.append((flags, mb))
    return result


def resolve_mailbox(mailboxes: list[tuple[set[str], str]], spec: str) -> tuple[str, str]:
    key = spec.strip().lower()
    flag_lookup = {
        "inbox": ("\\inbox", "inbox", "INBOX"),
        "sent": ("\\sent", "sent", "[Gmail]/Sent Mail"),
        "drafts": ("\\drafts", "drafts", "[Gmail]/Drafts"),
        "all": ("\\all", "all", "[Gmail]/All Mail"),
    }
    if key in flag_lookup:
        flag, local_slug, fallback = flag_lookup[key]
        if key == "inbox":
            return "INBOX", local_slug
        for flags, mb in mailboxes:
            if flag in flags:
                return mb, local_slug
        return fallback, local_slug

    for _, mb in mailboxes:
        if mb.lower() == key:
            return mb, slugify(mb, max_len=32) or "folder"
    return spec.strip(), slugify(spec, max_len=32) or "folder"


def slugify(text: str, max_len: int = 48) -> str:
    s = (text or "").lower()
    s = re.sub(r"^(?:(?:re|aw|fw|fwd|wg)\s*:\s*)+", "", s)
    s = re.sub(r"[^a-z0-9äöüß]+", "-", s)
    s = s.strip("-")
    return (s[:max_len].rstrip("-") or "no-subject")


def safe_filename(name: str) -> str:
    base = Path(name).name.strip() or "attachment.bin"
    cleaned = re.sub(r"[^\w.\-äöüÄÖÜß ]+", "_", base).strip(" .")
    return cleaned[:120] or "attachment.bin"


def yaml_str(val: str) -> str:
    return json.dumps(str(val or ""), ensure_ascii=False)


def parse_message_date(msg: email.message.EmailMessage) -> tuple[str, str]:
    raw_date = msg.get("Date")
    if raw_date:
        try:
            parsed = parsedate_to_datetime(raw_date)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            local_dt = parsed.astimezone()
            return local_dt.date().isoformat(), local_dt.isoformat(timespec="seconds")
        except Exception:
            pass
    now = dt.datetime.now().astimezone()
    return now.date().isoformat(), now.isoformat(timespec="seconds")


def extract_body_and_attachments(
    msg: email.message.EmailMessage,
    attach_dir: Path,
    mail_root: Path,
) -> tuple[str, list[str]]:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    saved_attachments: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            ctype = (part.get_content_type() or "").lower()
            disp = (part.get_content_disposition() or "").lower()
            filename = part.get_filename()

            if filename or disp == "attachment":
                payload = part.get_payload(decode=True) or b""
                if not payload or len(payload) > MAX_ATTACHMENT_BYTES:
                    continue
                attach_dir.mkdir(parents=True, exist_ok=True)
                fname = safe_filename(filename or f"part{len(saved_attachments) + 1}")
                target = attach_dir / fname
                counter = 2
                while target.exists():
                    target = attach_dir / f"{Path(fname).stem}_{counter}{Path(fname).suffix}"
                    counter += 1
                target.write_bytes(payload)
                saved_attachments.append(str(target.relative_to(mail_root)))
                continue

            if ctype == "text/plain":
                try:
                    plain_parts.append(part.get_content())
                except Exception:
                    raw = part.get_payload(decode=True) or b""
                    plain_parts.append(raw.decode(part.get_content_charset() or "utf-8", errors="replace"))
            elif ctype == "text/html":
                try:
                    html_parts.append(part.get_content())
                except Exception:
                    raw = part.get_payload(decode=True) or b""
                    html_parts.append(raw.decode(part.get_content_charset() or "utf-8", errors="replace"))
    else:
        ctype = (msg.get_content_type() or "text/plain").lower()
        try:
            content = msg.get_content()
        except Exception:
            raw = msg.get_payload(decode=True) or b""
            content = raw.decode(msg.get_content_charset() or "utf-8", errors="replace")
        if ctype == "text/html":
            html_parts.append(str(content))
        else:
            plain_parts.append(str(content))

    if plain_parts:
        body = "\n\n".join(p.strip() for p in plain_parts if str(p).strip()).strip()
    elif html_parts:
        body = "\n\n".join(html_to_text(h) for h in html_parts if str(h).strip()).strip()
    else:
        body = ""

    return body, saved_attachments


def load_sync_state() -> dict[str, Any]:
    if STATE_FILE.is_file():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"folders": {}}


def save_sync_state(state: dict[str, Any]) -> None:
    MAIL_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def parse_frontmatter(md_path: Path) -> dict[str, Any]:
    text = md_path.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}
    block = text[4:end]
    meta: dict[str, Any] = {}
    cur_list_key: str | None = None
    for line in block.splitlines():
        if line.startswith("  - ") and cur_list_key:
            raw_item = line[4:].strip()
            try:
                val = json.loads(raw_item) if raw_item.startswith('"') else raw_item
            except Exception:
                val = raw_item
            meta.setdefault(cur_list_key, []).append(val)
            continue
        cur_list_key = None
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip()
        if v == "":
            meta[k] = []
            cur_list_key = k
        elif v == "[]":
            meta[k] = []
        elif v.startswith('"'):
            try:
                meta[k] = json.loads(v)
            except Exception:
                meta[k] = v.strip('"')
        elif v.isdigit():
            meta[k] = int(v)
        else:
            meta[k] = v
    return meta


def rebuild_index() -> int:
    rows: list[tuple[str, str, str, str, str, str]] = []
    for subdir in sorted(MAIL_DIR.iterdir()) if MAIL_DIR.is_dir() else []:
        if not subdir.is_dir() or subdir.name in ("attachments", "drafts"):
            continue
        for md in subdir.glob("*.md"):
            meta = parse_frontmatter(md)
            if not meta:
                continue
            date_iso = str(meta.get("date") or "")
            date_short = date_iso[:10] if len(date_iso) >= 10 else md.name[:10]
            folder = subdir.name
            uid = str(meta.get("uid") or "")
            who = str(meta.get("to") if folder == "sent" else meta.get("from") or "")
            subj = str(meta.get("subject") or "(no subject)")
            rel = str(md.relative_to(MAIL_DIR))
            rows.append((date_iso, date_short, folder, uid, who, subj, rel))

    rows.sort(key=lambda r: (r[0], int(r[3]) if r[3].isdigit() else 0), reverse=True)

    lines = [
        "# Employment Mail Index",
        "",
        f"Account: `{MAIL_USER}` | Total synced: **{len(rows)}** | Updated: `{dt.datetime.now().astimezone().isoformat(timespec='seconds')}`",
        "",
        "| Date | Folder | UID | From / To | Subject | File |",
        "| :--- | :--- | ---: | :--- | :--- | :--- |",
    ]
    for _, date_short, folder, uid, who, subj, rel in rows:
        w = who.replace("|", "\\|").replace("\n", " ")[:44]
        s = subj.replace("|", "\\|").replace("\n", " ")[:72]
        lines.append(f"| {date_short} | {folder} | {uid} | {w} | {s} | `{rel}` |")
    lines.append("")

    MAIL_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_FILE.write_text("\n".join(lines), encoding="utf-8")
    return len(rows)


def sync_folders(folder_specs: list[str], full: bool = False, limit: int = 0) -> dict[str, int]:
    pw = load_password()
    state = load_sync_state()
    folder_states: dict[str, Any] = state.setdefault("folders", {})
    counts: dict[str, int] = {}

    with imaplib.IMAP4_SSL(IMAP_HOST, 993) as imap:
        imap.login(MAIL_USER, pw)
        mailboxes = list_mailboxes(imap)

        for spec in folder_specs:
            remote_mb, local_slug = resolve_mailbox(mailboxes, spec)
            typ, sel_data = imap.select(quote_mailbox(remote_mb), readonly=True)
            if typ != "OK":
                print(f"Warning: Could not select folder '{remote_mb}' ({spec}); skipping.", file=sys.stderr)
                continue

            uidvalidity = ""
            _, uv_resp = imap.response("UIDVALIDITY")
            if uv_resp and uv_resp[0]:
                uidvalidity = uv_resp[0].decode("ascii", errors="ignore").strip()
            if not uidvalidity:
                for item in sel_data or []:
                    if isinstance(item, bytes):
                        m = UIDVALIDITY_RE.search(item.decode("ascii", errors="ignore"))
                        if m:
                            uidvalidity = m.group(1)
                            break

            fstate = folder_states.get(local_slug) or {}
            last_uid = 0
            if not full and fstate.get("uidvalidity") == uidvalidity:
                last_uid = int(fstate.get("last_uid") or 0)

            search_arg = f"UID {last_uid + 1}:*" if last_uid > 0 else "ALL"
            typ, search_data = imap.uid("SEARCH", None, search_arg)
            if typ != "OK" or not search_data or not search_data[0]:
                counts[local_slug] = 0
                continue

            uids = sorted(
                int(tok)
                for tok in search_data[0].decode("ascii", errors="ignore").split()
                if tok.isdigit() and int(tok) > last_uid
            )
            if limit > 0 and len(uids) > limit:
                uids = uids[-limit:]

            out_dir = MAIL_DIR / local_slug
            out_dir.mkdir(parents=True, exist_ok=True)

            fetched_count = 0
            max_uid = last_uid
            for uid in uids:
                typ, msg_data = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
                if typ != "OK" or not msg_data:
                    continue
                raw_bytes = None
                for part in msg_data:
                    if isinstance(part, tuple) and isinstance(part[1], (bytes, bytearray)):
                        raw_bytes = bytes(part[1])
                        break
                if not raw_bytes:
                    continue

                msg = email.message_from_bytes(raw_bytes, policy=policy.default)
                date_short, date_iso = parse_message_date(msg)
                subject = str(msg.get("Subject") or "(no subject)").strip()
                from_hdr = str(msg.get("From") or "").strip()
                to_hdr = str(msg.get("To") or "").strip()
                cc_hdr = str(msg.get("Cc") or "").strip()
                reply_to_hdr = str(msg.get("Reply-To") or "").strip()
                msg_id = str(msg.get("Message-ID") or "").strip()
                in_reply_to = str(msg.get("In-Reply-To") or "").strip()
                references = str(msg.get("References") or "").strip()

                attach_dir = MAIL_DIR / "attachments" / f"{local_slug}_{uid}"
                body, attachments = extract_body_and_attachments(msg, attach_dir, MAIL_DIR)

                # Remove any stale file for the same UID on full re-sync
                for old in out_dir.glob(f"*_{uid}_*.md"):
                    old.unlink(missing_ok=True)

                fname = f"{date_short}_{uid}_{slugify(subject)}.md"
                md_lines = [
                    "---",
                    f"uid: {uid}",
                    f"folder: {yaml_str(remote_mb)}",
                    f"date: {yaml_str(date_iso)}",
                    f"from: {yaml_str(from_hdr)}",
                    f"to: {yaml_str(to_hdr)}",
                ]
                if cc_hdr:
                    md_lines.append(f"cc: {yaml_str(cc_hdr)}")
                if reply_to_hdr:
                    md_lines.append(f"reply_to: {yaml_str(reply_to_hdr)}")
                md_lines.extend([
                    f"subject: {yaml_str(subject)}",
                    f"message_id: {yaml_str(msg_id)}",
                    f"in_reply_to: {yaml_str(in_reply_to)}",
                    f"references: {yaml_str(references)}",
                ])
                if attachments:
                    md_lines.append("attachments:")
                    for att in attachments:
                        md_lines.append(f"  - {yaml_str(att)}")
                else:
                    md_lines.append("attachments: []")
                md_lines.extend(["---", "", f"# {subject}", "", body, ""])

                (out_dir / fname).write_text("\n".join(md_lines), encoding="utf-8")
                fetched_count += 1
                if uid > max_uid:
                    max_uid = uid

            folder_states[local_slug] = {
                "remote": remote_mb,
                "uidvalidity": uidvalidity,
                "last_uid": max_uid,
                "synced_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            counts[local_slug] = fetched_count

    save_sync_state(state)
    total = rebuild_index()
    print(f"Synced new messages: {counts} | Total indexed: {total} ({INDEX_FILE})")
    return counts


def find_reply_target(ref: str) -> Path:
    p = Path(ref).expanduser()
    if p.is_file():
        return p
    rel = MAIL_DIR / ref
    if rel.is_file():
        return rel
    if ref.isdigit():
        matches = list(MAIL_DIR.glob(f"*/*_{ref}_*.md"))
        if matches:
            return matches[0]
    raise SystemExit(f"Error: Could not find synced email for --reply-to '{ref}'.")


def read_body_arg(args: argparse.Namespace) -> str:
    if args.body_file:
        return Path(args.body_file).expanduser().read_text(encoding="utf-8")
    if args.body_stdin:
        return sys.stdin.read()
    if args.body is not None:
        return args.body
    raise SystemExit("Error: Provide message text via --body, --body-file, or --body-stdin.")


def build_outgoing_message(args: argparse.Namespace) -> tuple[EmailMessage, dict[str, Any]]:
    to_addr = (args.to or "").strip()
    cc_addr = ", ".join(args.cc or []).strip()
    subject = (args.subject or "").strip()
    in_reply_to = ""
    references = ""

    if args.reply_to:
        target_md = find_reply_target(args.reply_to)
        meta = parse_frontmatter(target_md)
        if not to_addr:
            raw_sender = str(meta.get("reply_to") or meta.get("from") or "").strip()
            _, parsed_email = parseaddr(raw_sender)
            to_addr = parsed_email or raw_sender
        if not subject:
            orig_subj = str(meta.get("subject") or "").strip()
            if orig_subj and not re.match(r"^re\s*:", orig_subj, re.IGNORECASE):
                subject = f"Re: {orig_subj}"
            else:
                subject = orig_subj
        orig_mid = str(meta.get("message_id") or "").strip()
        orig_refs = str(meta.get("references") or "").strip()
        if orig_mid:
            in_reply_to = orig_mid
            ref_parts = [r for r in orig_refs.split() if r]
            if orig_mid not in ref_parts:
                ref_parts.append(orig_mid)
            references = " ".join(ref_parts)

    if not to_addr:
        raise SystemExit("Error: Recipient --to is required (or use --reply-to <file|uid>).")
    if not subject:
        raise SystemExit("Error: --subject is required (or use --reply-to <file|uid>).")

    body = read_body_arg(args).strip()
    if not body:
        raise SystemExit("Error: Email body cannot be empty.")

    msg = EmailMessage()
    msg["From"] = formataddr((FROM_NAME, MAIL_USER)) if FROM_NAME else MAIL_USER
    msg["To"] = to_addr
    if cc_addr:
        msg["Cc"] = cc_addr
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=MAIL_USER.split("@")[-1])
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references
    msg.set_content(body, subtype="plain", charset="utf-8")

    attached_names: list[str] = []
    for att in args.attach or []:
        att_path = Path(att).expanduser().resolve()
        if not att_path.is_file():
            raise SystemExit(f"Error: Attachment not found: {att_path}")
        ctype, _ = mimetypes.guess_type(str(att_path))
        maintype, subtype = (ctype.split("/", 1) if ctype and "/" in ctype else ("application", "octet-stream"))
        msg.add_attachment(att_path.read_bytes(), maintype=maintype, subtype=subtype, filename=att_path.name)
        attached_names.append(str(att_path))

    summary = {
        "from": msg["From"],
        "to": to_addr,
        "cc": cc_addr,
        "subject": subject,
        "in_reply_to": in_reply_to,
        "attachments": attached_names,
        "body": body,
    }
    return msg, summary


def print_preview(summary: dict[str, Any]) -> None:
    print("=== Email Preview ===")
    print(f"From:        {summary['from']}")
    print(f"To:          {summary['to']}")
    if summary["cc"]:
        print(f"Cc:          {summary['cc']}")
    print(f"Subject:     {summary['subject']}")
    if summary["in_reply_to"]:
        print(f"In-Reply-To: {summary['in_reply_to']}")
    if summary["attachments"]:
        print(f"Attachments: {', '.join(summary['attachments'])}")
    print("---")
    print(summary["body"])
    print("=====================")


def cmd_folders() -> int:
    pw = load_password()
    with imaplib.IMAP4_SSL(IMAP_HOST, 993) as imap:
        imap.login(MAIL_USER, pw)
        for flags, mb in list_mailboxes(imap):
            print(f"{mb:<36} {' '.join(sorted(flags))}")
    return 0


def cmd_draft(args: argparse.Namespace) -> int:
    msg, summary = build_outgoing_message(args)
    pw = load_password()

    with imaplib.IMAP4_SSL(IMAP_HOST, 993) as imap:
        imap.login(MAIL_USER, pw)
        mailboxes = list_mailboxes(imap)
        drafts_mb, _ = resolve_mailbox(mailboxes, "drafts")
        typ, _ = imap.append(
            quote_mailbox(drafts_mb),
            r"(\Draft)",
            imaplib.Time2Internaldate(time.time()),
            msg.as_bytes(),
        )
        if typ != "OK":
            raise SystemExit(f"Error: Failed to upload draft to {drafts_mb}.")

    drafts_dir = MAIL_DIR / "drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    local_copy = drafts_dir / f"{stamp}_{slugify(summary['subject'])}.md"
    local_copy.write_text(
        "\n".join([
            "---",
            f"to: {yaml_str(summary['to'])}",
            f"cc: {yaml_str(summary['cc'])}",
            f"subject: {yaml_str(summary['subject'])}",
            f"in_reply_to: {yaml_str(summary['in_reply_to'])}",
            "---",
            "",
            summary["body"],
            "",
        ]),
        encoding="utf-8",
    )
    print(f"Saved draft to Gmail ({drafts_mb}) and local preview: {local_copy}")
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    msg, summary = build_outgoing_message(args)
    print_preview(summary)
    if not args.confirm:
        print(
            "\nNot sent (dry run). Show this preview to the user and re-run with --confirm to actually send.",
            file=sys.stderr,
        )
        return 2

    pw = load_password()
    with smtplib.SMTP_SSL(SMTP_HOST, 465, timeout=30) as smtp:
        smtp.login(MAIL_USER, pw)
        smtp.send_message(msg)

    print(f"\nSent email to {summary['to']} (Subject: {summary['subject']}).")
    if not args.no_resync:
        try:
            sync_folders(["sent"])
        except Exception as exc:
            print(f"Note: Sent mail resync skipped ({exc}).", file=sys.stderr)
    return 0


def add_compose_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--to", default="", help="Recipient email address(es)")
    p.add_argument("--cc", action="append", default=[], help="CC address (repeatable)")
    p.add_argument("--subject", default="", help="Email subject")
    p.add_argument("--reply-to", default="", help="Synced .md file path or UID to reply to (sets threading headers)")
    p.add_argument("--body", default=None, help="Plain-text email body")
    p.add_argument("--body-file", default="", help="Read plain-text email body from a file")
    p.add_argument("--body-stdin", action="store_true", help="Read plain-text email body from stdin")
    p.add_argument("--attach", action="append", default=[], help="File path to attach (repeatable)")


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="employment-mail",
        description="Local Markdown sync, Gmail draft composer, and SMTP sender for ~/Employment",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sync = sub.add_parser("sync", help="Sync Gmail folders into ~/Employment/mail as Markdown")
    p_sync.add_argument(
        "--folders",
        default="inbox,sent",
        help="Comma-separated folder specs (default: inbox,sent; also accepts any Gmail label name)",
    )
    p_sync.add_argument("--full", action="store_true", help="Re-fetch all messages ignoring saved UID cursor")
    p_sync.add_argument("--limit", type=int, default=0, help="Only fetch the newest N unsynced messages per folder")

    sub.add_parser("folders", help="List available Gmail IMAP folders/labels")

    p_draft = sub.add_parser("draft", help="Save a draft to Gmail Drafts via IMAP APPEND")
    add_compose_args(p_draft)

    p_send = sub.add_parser("send", help="Preview or send an email via Gmail SMTP (requires --confirm to send)")
    add_compose_args(p_send)
    p_send.add_argument("--confirm", action="store_true", help="Actually transmit the email (required)")
    p_send.add_argument("--no-resync", action="store_true", help="Skip syncing Sent Mail after sending")

    args = parser.parse_args()

    if args.cmd == "sync":
        folders = [f.strip() for f in args.folders.split(",") if f.strip()]
        sync_folders(folders, full=args.full, limit=args.limit)
        return 0
    if args.cmd == "folders":
        return cmd_folders()
    if args.cmd == "draft":
        return cmd_draft(args)
    if args.cmd == "send":
        return cmd_send(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
