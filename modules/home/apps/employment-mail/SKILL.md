---
name: employment-mail
description: Sync, read, analyze, draft, and send recruiting emails for finn.degen.dev@gmail.com inside ~/Employment. Use whenever the user asks to check employment emails, analyze applications/offers/interviews, update tracking notes from email, or write/reply to recruiting emails.
---

# Employment Mail Skill

All recruiting emails for `finn.degen.dev@gmail.com` are mirrored locally under `~/Employment/mail/` for fast search and analysis via standard file tools.

## Reading & Analyzing Mail

1. Run `employment-mail sync` first whenever fresh emails might have arrived (incremental sync is sub-second and does not mark unread messages as read).
   - Default folders: `inbox,sent` (override with `--folders "MyLabel"` to restrict to a specific Gmail label).
   - List all Gmail labels with `employment-mail folders`.
2. Read `mail/INDEX.md` first for a complete newest-first overview (Date, Folder, UID, From/To, Subject, File).
3. Open individual `mail/inbox/*.md` or `mail/sent/*.md` files for full headers, threading (`message_id`, `in_reply_to`), bodies, and attachment paths under `mail/attachments/`.

## Writing & Sending Emails

Prefer creating a Gmail Draft unless the user explicitly asks to send:

```bash
# Save to Gmail Drafts (properly threaded when --reply-to points to a synced .md file or UID)
employment-mail draft \
  --reply-to mail/inbox/2026-12-14_42_interview.md \
  --body-file /tmp/reply.txt \
  --attach ~/Employment/CV.pdf
