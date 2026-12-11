# Phase-wise Implementation Prompts: Telegram Leak-Finding System

Use these with Claude Code (or any coding agent). One phase per session. Do not skip the gates.

## How to use

1. Create a repo. Save **Section 1 (Master context)** as `CLAUDE.md` in the repo root. The agent reads it every session.
2. For each phase, paste the phase prompt from Section 3. Each ends with the same report request.
3. After the agent finishes, run **Section 4 (Review prompt)** in a fresh session.
4. Only move to the next phase when the **DONE WHEN** checks pass. Save each phase report in `docs/reports/`.
5. Bring back to me (or your personal Claude) the report, test results and anything marked NOT SURE.

## Build order

| Milestone | Phases | Result |
|---|---|---|
| M0 Foundation | F1, F2, F3, F4, F5 | Legal scope, Telegram client, database, catalogue, review screen |
| M1 Search bot MVP | C1, C2, C3, C4, D1, D2 | Searches approved keywords, stores posts, flags matches |
| M2 Links | C7, B1, B2, B3, B4 | Links captured, classified, status-tracked |
| M3 Sellers | D3, D4, D5, D6, C5, C6 | Anchors, graph, merge proposals, new channels |
| M4 Files | A1, A2, A3, A4, A5, A6, A7, A8 | Images and documents first, then video, audio, archives |
| M5 Cases and reports | B5, B6, B7, B8, C8, C9, D7, D8, A9, A10 | Scoring, evidence, reports, takedown tracking, keyword loop |

---

## 1. Master context (save as CLAUDE.md)

```text
PROJECT
Anti-piracy system for an Indian ed-tech institute (SSC JE, UPSC coaching). Pirates leak our paid lectures
and notes on Telegram and file-sharing sites. This repo is "Side 1": a Telegram leak-finding system that
searches approved keywords, stores posts and metadata, tracks links, groups sellers, matches files against
our originals, and prepares cases for HUMAN review. It never sends notices or accusations by itself.

GROUPS
A = files (video, image, document, audio, archive). B = links (Mega, Drive, TeraBox, Telegram, other).
C = text (captions, file names, bios, pinned, replies, button text). D = identity and metadata.
F = shared foundation.

HARD RULES (never break)
1. Legal and ethical only. Never bypass login, password, payment, CAPTCHA, ad-walls or private-channel controls.
2. Do NOT join private groups, press Start on seller bots, or make test purchases. Those need counsel approval
   and are out of scope unless a phase explicitly says so.
3. A human approves every report. No automatic notices, takedowns or public accusations.
4. No media downloads unless the phase says so AND setting ALLOW_DOWNLOADS=true. Default is false.
5. A match is an investigative lead, not proof. Never write code or text that states a person is guilty.
6. Never overwrite original collected data. Keep append-only history. Every record has a source reference
   and a UTC collected_at.
7. Sensitive data (phone, UPI, payment IDs, sender IDs): store encrypted plus a keyed hash (HMAC) for lookup.
   Role-based access. Log every lookup in the audit log. Never write sensitive values to logs.
8. Every match or score stores the rule or model name, version and the exact matched span so a reviewer can see why.
9. Never invent platform behaviour. If unsure, mark it NOT SURE, add a test or a TODO, and tell me.

STACK (use unless I say otherwise)
Python 3.12, FastAPI as a modular monolith, PostgreSQL, SQLAlchemy 2 + Alembic, Postgres-backed job queue
(SELECT ... FOR UPDATE SKIP LOCKED), httpx, Telethon (user-account client, not Bot API), pytest, ruff,
docker-compose for local. Server-rendered Jinja + HTMX for the review screen. Playwright only as a last-resort
adapter. Config from environment variables. No secrets in code or git.

CONVENTIONS
- Layout: src/<module>/ with models.py, service.py, tests/. Modules: telegram_client, storage, catalogue, review,
  text, identity, links, files.
- Small functions, type hints, docstrings that explain WHY. No premature microservices.
- Every phase: write a short plan first, then code, then tests, then run the tests.
- Idempotent jobs. Safe retries. Respect Telegram FloodWait by pausing, never by adding accounts.

DEFINITION OF DONE (every phase)
Tests pass; migrations apply on a fresh database; no secrets or personal data in logs; README section updated;
a report written to docs/reports/<phase>.md with: what was built, how to run it, test results, assumptions,
NOT SURE items, and known limits.
```

---

## 2. Phase prompt template (for any extra phase)

```text
Read CLAUDE.md and the previous phase reports in docs/reports/.

PHASE <ID>: <name>
GOAL: <one sentence>
INPUT: <tables, files, or data this phase reads>
BUILD: <numbered tasks>
OUTPUT: <tables, files, functions, screens this phase produces>
DONE WHEN: <testable checks>
DO NOT: <limits specific to this phase>

First write a short plan and list your assumptions. Ask me only if a decision blocks you.
Then implement, test, and write docs/reports/<ID>.md.
```

---

## 3. Phase prompts

### Foundation (F)

#### P-F1 Legal scope (counsel pack, no code)
```text
Read CLAUDE.md.

PHASE F1: Legal scope pack for counsel
GOAL: Prepare questions and a draft scope table so counsel can sign off before any collection starts.
INPUT: The project description in CLAUDE.md.
BUILD:
1. A list of questions for an Indian IP and data-protection lawyer covering: Telegram and Telegram API terms for
   automated collection; the correct notice route in India and for each host (Telegram, Google, Mega, TeraBox);
   proof of copyright ownership (teachers, publishers); DPDP Act duties for the personal data we will store;
   joining private groups, pressing Start on seller bots, and test purchases; storing downloaded pirated files;
   illegal or adult content found in files; electronic-evidence certification and chain of custody.
2. For each question: why it matters, what decision we need, and what we will do before the answer arrives.
3. A one-page draft scope table with three columns: Allowed, Needs counsel first, Forbidden.
4. A retention schedule template (data category, purpose, proposed period, deletion method) for counsel to fill.
OUTPUT: docs/legal/counsel_questions.md, docs/legal/scope_table.md, docs/legal/retention_template.md.
DONE WHEN: every question has why-it-matters and decision-needed; nothing states law as fact.
DO NOT: give legal advice or claim any legal point is settled. Write questions, not conclusions.
Write docs/reports/F1.md when done.
```

#### P-F2 Telegram client
```text
Read CLAUDE.md and docs/reports/F1.md.

PHASE F2: Telegram client wrapper
GOAL: A safe, rate-limited Telethon wrapper used by every other module.
INPUT: TG_API_ID, TG_API_HASH, an encrypted session file (env: SESSION_ENC_KEY).
BUILD:
1. src/telegram_client/client.py: a wrapper class with these methods, returning plain dataclasses (no Telethon
   objects leak out): resolve_channel(username_or_link), get_channel_info(channel), iter_messages(channel,
   min_id, limit), search_channels(query) using contacts.search, search_messages_global(query).
2. A one-time interactive login script. Store the session encrypted with Fernet. Never print it.
3. FloodWait handling: catch, log retry_after, sleep, resume. Exponential backoff for other transient errors.
4. A per-day request budget (table api_budget) that stops calls when exceeded.
5. Structured logs with a request counter. No phone numbers or session data in logs.
6. A dataclass for channel and message that includes numeric channel_id, message_id, date, text, entities,
   forwarded-from, via-bot, sender_id if visible, grouped_id, and media METADATA only (document id, size,
   duration, mime, file name).
OUTPUT: the module, a README section, tests with a mocked Telethon client.
DONE WHEN: tests prove FloodWait pauses and resumes, the budget stops calls, and no media bytes are ever fetched.
DO NOT: download media, join channels, send messages, or run real network calls in tests.
NOT SURE to flag: whether a regular bot token could do global search (assume NOT and note it in the report).
Write docs/reports/F2.md when done.
```

#### P-F3 Storage and queue
```text
Read CLAUDE.md and docs/reports/F2.md.

PHASE F3: Database, raw capture, queue, audit
GOAL: The data foundation every other phase writes to.
BUILD:
1. docker-compose with PostgreSQL. SQLAlchemy 2 base and Alembic setup.
2. Tables: raw_capture (id, source, payload_json, payload_sha256, collected_at_utc, tool_version),
   audit_log (append-only; each row stores the hash of the previous row, actor, action, object_type, object_id,
   at_utc), jobs (id, kind, payload_json, status, attempts, run_after, locked_by, locked_at, error),
   settings (key, value) including ALLOW_DOWNLOADS=false.
3. A worker loop that claims one job at a time with FOR UPDATE SKIP LOCKED, retries with backoff, and marks
   failures with the error.
4. A function verify_audit_chain() that detects any edited or deleted audit row.
5. A helper write_raw_capture() used by all collectors.
OUTPUT: migrations, models, worker, CLI commands (migrate, run-worker, verify-audit).
DONE WHEN: migrations apply on an empty database; two workers never run the same job; tampering with an audit
row makes verify_audit_chain() fail.
DO NOT: allow UPDATE or DELETE on audit_log or raw_capture through application code.
Write docs/reports/F3.md when done.
```

#### P-F4 Rights catalogue
```text
Read CLAUDE.md and docs/reports/F3.md.

PHASE F4: Rights catalogue
GOAL: Record what the institute owns, so no notice can ever be prepared for content we do not own.
BUILD:
1. Table reference_item: content_id, version, title, kind (video, pdf, image, audio), file_name, size_bytes,
   sha256, owner_status (own, licensed, third_party, public, free_demo), authorised_by, authorised_on,
   rights_evidence_ref, markers_json, is_generic_intro_outro.
2. CSV import command with validation and a dry-run mode.
3. Function is_notice_allowed(content_id) that returns false for anything not owner_status=own, with a reason.
4. A CLI to list items and show which have no rights evidence.
OUTPUT: models, import command, tests.
DONE WHEN: a free_demo or third_party item always returns not allowed with a reason; items without rights
evidence are reported.
DO NOT: store the original media here; only metadata and hashes.
Write docs/reports/F4.md when done.
```

#### P-F5 Review screen skeleton
```text
Read CLAUDE.md and docs/reports/F3.md.

PHASE F5: Review screen skeleton and roles
GOAL: A login, roles and a one-screen case card that later phases plug into.
BUILD:
1. FastAPI + Jinja + HTMX app. Login with hashed passwords. Roles: reviewer, signatory, admin.
2. Pages: queue list, case card (placeholder sections: source post, matched text, links, files, seller cluster,
   evidence), decision form (confirm, reject, needs more evidence) with a REQUIRED reason.
3. Every view and decision writes an audit_log row.
4. Role checks on every route. Only signatory can approve a future report.
OUTPUT: the app, seed command for a first admin, tests for role access.
DONE WHEN: a reviewer cannot approve a report; every decision without a reason is rejected; audit rows exist.
DO NOT: build any detection logic here.
Write docs/reports/F5.md when done.
```

### Group C (text)

#### P-C1 Collect text
```text
Read CLAUDE.md and docs/reports/F2.md, F3.md.

PHASE C1: Text collection
GOAL: Store every text signal from approved channels as source-linked records, with originals untouched.
INPUT: telegram_client; table channel_register (channel_id, status: candidate/approved/blocked).
BUILD:
1. Table text_record: record_id, channel_id, message_id, parent_message_id, text_type (caption, filename, bio,
   pinned, reply, button), original_text (immutable), source_timestamp, collected_at_utc, attachment_id,
   processing_status (pending, processed, failed, text_unavailable), content_sha256, collection_method.
2. A collector job: for each APPROVED channel, fetch messages newer than the last stored message_id, and create
   one record per text. One post with a caption and three attachments creates four records.
3. Versioned channel bio records (new row when the bio changes).
4. EMPTY_TEXT or text_unavailable records are kept, never dropped.
5. Idempotent: running twice creates no duplicates. Failures are logged and retried.
OUTPUT: models, collector job, CLI to add a channel to channel_register, tests.
DONE WHEN: the caption + 3 attachments example gives 4 linked records; a second run adds 0 records; an empty
post keeps a record with the right status; no media is downloaded.
DO NOT: collect from channels that are not approved; assign any piracy label.
Write docs/reports/C1.md when done.
```

#### P-C2 Normalise
```text
Read CLAUDE.md and docs/reports/C1.md.

PHASE C2: Text normalisation
GOAL: Comparable text views while preserving the original.
BUILD:
1. normalise(text) returns separate views: basic_clean, unicode_normalised (NFKC, whitespace), char_normalised
   (case folding, emoji and decoration stripped into a separate field), translit_candidates (list).
2. Protect spans first: URLs, phone numbers, prices, UPI IDs, dates. Never change protected spans.
3. Contextual leetspeak only inside alphabetic-looking tokens (for example m@terial, 5SC). Do not replace 0 or 1
   globally.
4. Flag mixed-script text. Treat Roman-script text as possibly Hindi (Hinglish), not automatically English.
5. Store the normaliser version and the list of steps applied for each record.
OUTPUT: src/text/normalise.py, a table of views, table-driven tests.
DONE WHEN: tests prove "Rs 1500", "9876543210", "UPSC 2026" and URLs are unchanged; "m@terial" and "U P S C"
produce the expected views; originals never change.
DO NOT: delete emojis or punctuation from the stored original.
Write docs/reports/C2.md when done.
```

#### P-C3 Keyword bank
```text
Read CLAUDE.md and docs/reports/C2.md.

PHASE C3: Versioned keyword bank
GOAL: A controlled vocabulary with owners and approvals.
BUILD:
1. Table keyword_term: id, canonical_term, variants (array), category (brand, product_batch, exam_subject,
   teacher_alias, commercial, distribution_redirect, seller_vocab), language_script, match_type (exact, fuzzy,
   regex), strength (verified, contextual, candidate), discovery_source, approval_status, owner, reason,
   version, review_date.
2. keyword_version history. Every change creates a new version; nothing is edited in place.
3. CSV import, CLI to add and approve, export of the active snapshot per version.
4. Rule: no ACTIVE term without an owner and a reason. Candidate terms are never used for scoring.
OUTPUT: models, CLI, tests.
DONE WHEN: an active term without owner or reason is rejected; version history shows every change.
DO NOT: auto-promote any term from posts (that is phase C9, with human approval).
Write docs/reports/C3.md when done.
```

#### P-C4 Matching and evasion
```text
Read CLAUDE.md and docs/reports/C2.md, C3.md.

PHASE C4: Keyword matching and evasion detection
GOAL: Explainable matches, including spaced, punctuated, leetspeak and misspelt variants.
BUILD:
1. Matcher over normalised views using the ACTIVE bank: exact (Aho-Corasick or regex), fuzzy (RapidFuzz with
   thresholds that depend on term length), character n-gram similarity.
2. Separator folding for spaced or dotted terms (U P S C, M.A.T.E.R.I.A.L).
3. Unicode confusable check (UTS #39 skeleton) for look-alike characters.
4. Stricter thresholds for short or common terms (under 5 characters).
5. Output table text_match: record_id, term_id, matched_span (offsets in the ORIGINAL text), rule, rule_version,
   transformation_path, score.
6. A report command: matches per 1000 records by term and by language.
OUTPUT: matcher, table, report command, tests with a labelled fixture file (positives, negatives, student
questions, reviews).
DONE WHEN: known variants are found; short common words do not flood results; every match shows the exact span
and rule; student-question fixtures produce no high-priority flags.
DO NOT: label anything as piracy; a match is only a text signal.
Write docs/reports/C4.md when done.
```

#### P-C5 Language and script
```text
Read CLAUDE.md and docs/reports/C2.md.

PHASE C5: Language and script identification
GOAL: Label script and language separately, allow UNKNOWN.
BUILD:
1. Script detection by Unicode blocks (Latin, Devanagari, mixed).
2. Language label (english, hindi, hinglish, mixed, other, unknown) using script rules plus a small Hinglish
   token list and a lightweight language-ID model. Keep a confidence value.
3. An evaluation harness: load a CSV of 100+ hand-labelled samples and print precision and recall per label.
OUTPUT: module, table text_language, evaluation command, tests.
DONE WHEN: Devanagari Hindi, Roman Hindi and English samples are tested separately; unclear text becomes UNKNOWN.
DO NOT: force one label on mixed text.
Write docs/reports/C5.md when done.
```

#### P-C6 Intent classification
```text
Read CLAUDE.md and docs/reports/C4.md, C5.md.

PHASE C6: Intent classifier (baseline)
GOAL: Label what a post is doing, not whether someone is guilty.
BUILD:
1. A small labelling tool (CSV export and import) for classes: selling, free_distribution, advertising,
   redirect, backup, student_discussion, review, complaint, authorised_reseller, unknown.
2. Baseline: TF-IDF (word and character n-grams) + logistic regression with scikit-learn. Return the label,
   confidence and the top contributing features. Below a confidence threshold return unknown.
3. Split train, validation and test by channel group so near-duplicates do not leak across splits.
4. Metrics: precision, recall, F1 per class, false-positive rate on student_discussion, review and complaint.
5. Save the model with a version and the training data hash.
OUTPUT: training and prediction commands, metrics report, tests.
DONE WHEN: student, review and complaint classes are measured separately; predictions show explanations.
DO NOT: treat selling as infringement. Start with about 300 labelled rows and say how many classes are too small.
Write docs/reports/C6.md when done.
```

#### P-C7 Entity extraction
```text
Read CLAUDE.md and docs/reports/C1.md, C2.md.

PHASE C7: Entity extraction
GOAL: Structured details: prices, payment IDs, contacts, links, batches.
BUILD:
1. Regex extractors: price (₹, Rs, INR, "/-"), UPI handle, Indian phone formats, URLs and domains,
   t.me forms (public, +invite, bot start), Mega / Drive / TeraBox links, access duration, batch or course names
   (from the keyword bank).
2. Table text_entity: entity_id, record_id, type, exact_text, start, end, normalised_value, sensitive flag.
3. Sensitive types (phone, UPI) are stored through the encrypted-plus-HMAC helper (use a stub that phase D3
   will replace, and note it in the report).
4. URL entities enqueue a job for Group B (table link_candidate).
5. Measure false extractions on a labelled fixture file.
OUTPUT: extractors, tables, tests.
DONE WHEN: spans match the original text exactly; roll numbers, dates and years are not extracted as phones or
prices in the fixtures; sensitive values never appear in logs.
DO NOT: treat an extracted value as proof of anything.
Write docs/reports/C7.md when done.
```

#### P-C8 Scoring and routing
```text
Read CLAUDE.md and docs/reports/C4.md, C6.md, C7.md.

PHASE C8: Confidence scoring and routing
GOAL: Prioritise review by combining independent text signals.
BUILD:
1. A rules file (YAML) combining signals: keyword matches, intent, entities (price, payment, contact),
   distribution context, repeated behaviour, and legitimate-context signals.
2. Routes: low_priority, needs_context, high_priority_review, insufficient_evidence.
3. High priority needs at least two independent signals. Student, review, complaint and authorised-reseller
   signals reduce priority.
4. Each result stores the list of contributing signals and the rules version.
5. Reviewer override with a required reason.
OUTPUT: scorer, table text_case_score, tests with fixture cases.
DONE WHEN: thresholds live in config; no single weak signal reaches high priority; every score is explainable.
DO NOT: auto-accuse or auto-report.
Write docs/reports/C8.md when done.
```

#### P-C9 Review and keyword loop
```text
Read CLAUDE.md and docs/reports/C3.md, C8.md.

PHASE C9: Human review and safe keyword learning
GOAL: A weekly loop that suggests new keywords without letting pirates poison the bank.
BUILD:
1. Reviewer outcomes: confirmed, suspicious, legitimate_discussion, review_or_complaint, authorised_reseller,
   insufficient_evidence.
2. A weekly job that proposes candidate phrases from CONFIRMED posts (n-gram frequency against a baseline).
3. Independent check: a candidate must appear in at least two unrelated channels before it is shown.
4. Human approval, then a monitoring period, then promotion with a version bump.
5. Track false positives after each promotion and support rollback to the previous version.
OUTPUT: job, review page, rollback command, tests.
DONE WHEN: a term from one flagged post alone is never promoted; every promotion has approver, reason, version.
DO NOT: promote any term automatically.
Write docs/reports/C9.md when done.
```

### Group D (identity)

#### P-D1 Capture stable fields
```text
Read CLAUDE.md and docs/reports/C1.md.

PHASE D1: Stable identifiers and history
GOAL: Identify channels and posts by IDs that do not change, and keep a history of what does.
BUILD:
1. Tables: channel (telegram_channel_id numeric, first_seen, last_seen), channel_name_history (append-only:
   username, title, bio hash, seen_at), message_meta (channel_id, message_id, date, views, forwarded_from_id,
   forwarded_from_type, via_bot_id, sender_id nullable, grouped_id, document_id, size, duration, mime, file_name,
   raw_json).
2. Detect renames and bio changes and write a history row.
3. Treat the numeric channel ID as identity. Store access_hash only as an account-specific access detail, never as
   identity (it differs per account).
4. Extend the collector from C1 to fill these tables.
OUTPUT: models, collector changes, tests.
DONE WHEN: renaming a mocked channel writes a history row and keeps the same channel row.
NOT SURE to flag: whether the numeric ID survives a real rename. Add a manual test plan using a channel we own.
DO NOT: use username as a key.
Write docs/reports/D1.md when done.
```

#### P-D2 ID registry
```text
Read CLAUDE.md and docs/reports/D1.md.

PHASE D2: ID registry
GOAL: Stable internal IDs for channels, links, content, cases (sellers and networks come later).
BUILD:
1. Tables and get_or_create helpers: channel_id (from D1), link_id (placeholder for Group B), content_id
   (from the catalogue), case_id (created only by a reviewer action), seller_id and network_id (empty; created
   only by phase D5 merges).
2. first_seen and last_seen maintenance.
3. A read API: channel timeline (names, bios, first and last seen, posts count).
OUTPUT: models, helpers, API, tests.
DONE WHEN: case_id cannot be created without a reviewer user; the timeline shows rename history.
DO NOT: auto-create sellers.
Write docs/reports/D2.md when done.
```

#### P-D3 Anchor store
```text
Read CLAUDE.md and docs/reports/C7.md, D2.md.

PHASE D3: Sensitive anchors store
GOAL: Store payment IDs, phones, bot usernames and backup links safely and searchably.
BUILD:
1. Table anchor: id, type (upi, phone, bot, backup_link, payment_link), value_encrypted (AES-GCM or Fernet),
   value_hmac (keyed hash for equality search), first_seen, last_seen, source_entity_id.
2. Separate keys for encryption and HMAC from environment variables.
3. Functions: add_anchor(), find_by_value() (searches by HMAC), reveal() (role-checked, audited).
4. Replace the stub used in C7 with this module.
5. A test that scans the database dump and logs for plaintext sensitive values.
OUTPUT: module, migration, tests.
DONE WHEN: no plaintext sensitive value exists in the DB or logs; reveal() requires a role and writes an audit row.
DO NOT: expose anchors in any list view; show masked values only.
Write docs/reports/D3.md when done.
```

#### P-D4 Relationship graph
```text
Read CLAUDE.md and docs/reports/D3.md.

PHASE D4: Relationship graph
GOAL: Show which channels, links, bots and anchors are connected, with evidence for every edge.
BUILD:
1. Table graph_edge: id, a_type, a_id, b_type, b_id, edge_type (shares_anchor, forwarded_from, promotes_link,
   same_backup_link, same_file), weight, evidence_ref, created_at, removed_at, removed_by, removed_reason.
2. Edge builders from anchors, forwards, links and same files.
3. Cluster computation over confirmed edges only (union-find). Removing an edge recomputes the cluster.
4. A neighbour view: all edges for a node with evidence.
OUTPUT: tables, builders, view, tests.
DONE WHEN: removing a wrong edge splits the cluster; every edge has evidence; same_file edges never imply the
same seller.
DO NOT: treat a shared anchor as identity proof; call edges "same person".
Write docs/reports/D4.md when done.
```

#### P-D5 Merge proposals
```text
Read CLAUDE.md and docs/reports/D4.md.

PHASE D5: Seller merge proposals
GOAL: Suggest that channels belong to one seller, and let a human confirm or undo.
BUILD:
1. Rule engine: strong anchors (payment ID, phone, bot username, numeric channel ID) propose a merge only when
   at least two strong anchors agree for an individual seller; weak signals (caption template, posting rhythm)
   only add score.
2. Same manifest or same files means "same source leak": record as a distribution edge, not a seller merge.
3. Table merge_proposal: id, left_id, right_id, reasons_json, score, status, decided_by, decided_at, reason.
4. Confirm and unmerge actions with full history. Unmerge restores the previous clusters.
OUTPUT: engine, review page, tests with fixture graphs including a false-merge case.
DONE WHEN: proposals list reasons; unmerge works; the false-merge fixture is not proposed.
DO NOT: auto-confirm merges.
Write docs/reports/D5.md when done.
```

#### P-D6 Discovery snowball
```text
Read CLAUDE.md and docs/reports/D1.md, F2.md.

PHASE D6: Discovery snowball
GOAL: Find new candidate channels from references in posts we already have.
BUILD:
1. Extract candidates from forwarded-from channels, @mentions, public t.me links, "join backup" lines and bot
   payload usernames. (Invite links are only RECORDED, not joined.)
2. Table channel_candidate: channel ref, source_message_ref, first_seen, count, status.
3. Reviewer approval moves a candidate to channel_register as approved (feeds collector C1).
4. Respect the API budget from F2.
OUTPUT: job, review list, tests.
DONE WHEN: a mocked post with a forward and a backup link creates the right candidates; invite links are never
joined.
DO NOT: join any channel or group.
Write docs/reports/D6.md when done.
```

#### P-D7 Case file and evidence
```text
Read CLAUDE.md and docs/reports/D2.md, F3.md, F5.md.

PHASE D7: Case file and evidence pack
GOAL: A tamper-evident evidence trail counsel can use.
BUILD:
1. Tables: case, evidence_item (kind, file_ref, sha256, captured_at_utc, tool_version, operator),
   custody_event (append-only: who, what, when).
2. Evidence is write-once. Edits go to a separate working copy.
3. Export an evidence pack ZIP with manifest.json listing every file and hash, plus a human-readable summary.
4. Keep seller personal data out of anything meant for a public notice (separate export profiles).
OUTPUT: models, export command, tests.
DONE WHEN: changing a stored evidence file is detected on export; every export writes a custody event.
DO NOT: delete evidence from application code.
Write docs/reports/D7.md when done.
```

#### P-D8 Privacy controls
```text
Read CLAUDE.md and docs/legal/retention_template.md, docs/reports/D3.md.

PHASE D8: Privacy and retention controls
GOAL: Keep only what is needed, for as long as counsel approves.
BUILD:
1. A config file for retention per data category (values left blank until counsel fills them).
2. A retention job that deletes or redacts expired records, and logs each action.
3. A personal-data inventory export (what we store, where, why, who can see it).
4. Role matrix test: who can see sensitive fields.
5. Access logs for every sensitive lookup, with a report.
OUTPUT: job, config, export, tests.
DONE WHEN: the job runs in dry-run mode and reports what it would delete; every lookup is auditable.
DO NOT: invent retention periods. Leave blanks for counsel.
Write docs/reports/D8.md when done.
```

### Group B (links)

#### P-B1 Capture and normalise links
```text
Read CLAUDE.md and docs/reports/C7.md.

PHASE B1: Link capture and normalisation
GOAL: One canonical row per link, every sighting kept.
INPUT: link_candidate rows from C7.
BUILD:
1. Tables: link_observation (every sighting with source and raw URL) and link (canonical_key, host, type file or
   folder, key_secret_encrypted, first_seen, last_seen, state).
2. Per-host canonicalisers: Mega (new and legacy, file and folder), Google Drive (file, folder, open?id=),
   TeraBox (alias domains reduce to one share ID), t.me forms, magnet links (parse infohash and name offline).
3. Short-URL expander: isolated httpx client, no cookies, max 5 redirects, short timeout, no body download.
   Block private and local IP ranges (SSRF protection). Never solve CAPTCHA or ad-walls; mark them "gated".
4. Test harness: load a CSV of at least 500 labelled URLs and report canonical-ID accuracy.
OUTPUT: canonicalisers, expander, tables, harness, tests.
DONE WHEN: accuracy is at least 99% on the labelled file (create a starter file of 100 and tell me how to grow
it); SSRF tests pass.
DO NOT: press Start on bots, join swarms, or fetch file content.
Write docs/reports/B1.md when done.
```

#### P-B2 First-sighting snapshot
```text
Read CLAUDE.md and docs/reports/B1.md, F3.md.

PHASE B2: First-sighting snapshot
GOAL: Save evidence at first sight, before the link or channel disappears.
BUILD:
1. For every new link: store raw response headers and a size-capped body, normalised HTML text, SHA-256 of each,
   UTC time, tool version.
2. Hash chain: each snapshot record stores the hash of the previous one.
3. A cheap pre-score (caption match from C4, channel status, seller history). Take a compressed screenshot only
   above a threshold (Playwright stub is fine; keep it behind a flag).
4. Deduplicate by normalised text hash, not by screenshot.
OUTPUT: snapshot module, tables, tests.
DONE WHEN: snapshots exist for every new link; chain verification passes; tampering is detected.
DO NOT: download files from the link.
Write docs/reports/B2.md when done.
```

#### P-B3 Classify links
```text
Read CLAUDE.md and docs/reports/B1.md.

PHASE B3: Link classification and routing
GOAL: Send each link to the right handler.
BUILD:
1. Types: cloud_storage (Mega, Drive, TeraBox), telegram (channel, post, invite, bot), other_site, torrent_magnet,
   unknown.
2. Routing: cloud_storage to B4; telegram invite to the channel candidate list (record only); bot links to the
   anchor store; other_site to the website crawler queue (future); torrent_magnet record only; unknown to review.
3. Report: count of links per host (this decides which adapter to build first).
OUTPUT: classifier, router, host-count report, tests.
DONE WHEN: every link has a type and a route; the host-count report runs.
Write docs/reports/B3.md when done.
```

#### P-B4 Host adapters and status
```text
Read CLAUDE.md and docs/reports/B3.md.

PHASE B4: Host adapters and status checks
GOAL: Track whether each link is live, dead, removed or restricted, without bypassing anything.
BUILD:
1. Adapter interface: check(link) returns {state, evidence, manifest (optional), retry_after (optional)}.
   States: live, dead, removed, password_protected, login_required, quota_exceeded, gated, rate_limited,
   blocked_by_us, parser_broke, unknown.
2. Per-host token-bucket budget and a circuit breaker that pauses a host after repeated blocks.
3. Implement ONE adapter first: the host with the most links in the B3 report. Use only public, unauthenticated
   requests. No third-party downloader or extractor tools.
4. Scheduler: re-check by priority (new and high-risk links more often). Keep a link_state_history table.
5. Synthetic checks: a script that checks our OWN test links in known states every day and alerts when a parser
   breaks.
OUTPUT: interface, one adapter, scheduler, history table, synthetic check script, tests with recorded fixtures.
DONE WHEN: the adapter returns the right state for fixtures of each state; the circuit breaker opens after
repeated blocks.
NOT SURE to flag: what each host shows to an anonymous visitor. Write a test plan using our own test links.
DO NOT: bypass login, password, payment or CAPTCHA; do not download files.
Write docs/reports/B4.md when done.
```

#### P-B5 Manifest match (Tier 0)
```text
Read CLAUDE.md and docs/reports/B4.md, F4.md.

PHASE B5: Manifest matching
GOAL: Compare file names and sizes in a link with the rights catalogue, with no download.
BUILD:
1. manifest and manifest_item tables (name_norm, size, ext).
2. Compare against catalogue names and sizes with overlap by file count and by bytes.
3. Rule: a name match alone never goes above "weak"; a second signal is required (exact size, caption match,
   seller history).
4. Table link_match: link_id, content_id, tier, overlap, signals_json, vetoes_json. Apply is_notice_allowed().
OUTPUT: matcher, tables, tests including generic names like "Lecture 1.mp4".
DONE WHEN: generic names do not reach high confidence; vetoes block free or third-party content.
Write docs/reports/B5.md when done.
```

#### P-B6 Verification tiers
```text
Read CLAUDE.md and docs/reports/B5.md, A3.md.

PHASE B6: Tier 1 and Tier 2 verification
GOAL: Verify a link's content only for cases a human approved.
BUILD:
1. A job that, for an APPROVED link case, requests the Group A pipeline (sample first, then full file in the
   sandbox) and stores the results.
2. An approval flag on the case; the job refuses to run without it.
3. Cost log per verification.
OUTPUT: job, tests with mocks.
DONE WHEN: no verification runs without approval; results link back to the case.
DO NOT: download anything when ALLOW_DOWNLOADS=false.
Write docs/reports/B6.md when done.
```

#### P-B7 Folders and reborn links
```text
Read CLAUDE.md and docs/reports/B5.md.

PHASE B7: Folders and reborn links
GOAL: One case per folder; spot dead links that return under new URLs.
BUILD:
1. Delta scan: only new or changed files since the last manifest.
2. Item-set similarity (Jaccard or MinHash on name stem + size) to match a new link with a previously
   taken-down one. Make the threshold configurable.
3. REBORN flag raises the escalation level and attaches earlier notices.
4. Group cases by seller cluster, not by URL.
OUTPUT: logic, tests with fixtures where names are slightly changed.
DONE WHEN: renamed and padded folders are still flagged reborn at the configured threshold.
Write docs/reports/B7.md when done.
```

#### P-B8 Report and tracker
```text
Read CLAUDE.md and docs/reports/B5.md, D7.md, F5.md.

PHASE B8: Report drafts and takedown tracking
GOAL: Prepare reports for human approval and track the outcome.
BUILD:
1. Tables report and report_event (acked, removed, counter_notice, re_filed).
2. Per-host templates (text files with placeholders). The system NEVER sends anything; it produces text for a
   person to send.
3. Workflow: reviewer verifies, signatory approves, four-eyes for the first notice to a new host or an
   individual.
4. Record the notice reference and deadline; re-check status on a schedule until removal; compute time to
   takedown per host.
5. Metrics page: notice precision per tier, time to takedown, reappearance rate at 7, 14, 30 days.
OUTPUT: tables, templates, workflow, metrics page, tests.
DONE WHEN: no code path sends a notice; a notice cannot be marked approved without signatory role.
DO NOT: include seller personal data in templates intended for publication.
Write docs/reports/B8.md when done.
```

### Group A (files)

#### P-A1 Intake and filter
```text
Read CLAUDE.md and docs/reports/D1.md, C4.md.

PHASE A1: File intake and filter
GOAL: Decide which attachments deserve any further work, without downloading.
BUILD:
1. Table media_item: id, post_ref, channel_id, telegram_document_id, type, mime, size, duration, name,
   status (discovered, accessible, downloaded, processed, skipped, failed), route, pre_score, skip_reason.
2. Dedupe by telegram_document_id, then by size + duration + name stem.
3. Pre-score from caption and file-name matches, channel score, size or duration close to catalogue items,
   seller history.
4. Route by type: video, image, document, audio, archive. Decide skip, sample or full.
5. For image-only channels, sample 5 to 10 items instead of skipping.
OUTPUT: module, tables, tests.
DONE WHEN: duplicates are grouped, every item has a route and a reason, nothing is downloaded.
NOT SURE to flag: whether a forwarded file keeps the same document ID. Add a manual test plan.
Write docs/reports/A1.md when done.
```

#### P-A2 Reference library
```text
Read CLAUDE.md and docs/reports/F4.md.

PHASE A2: Reference library and fingerprints of our originals
GOAL: Fingerprint every original once, so matching later needs no AI reading.
BUILD:
1. CLI: ingest-original <path> --content-id --version --owner-status.
2. Always: SHA-256, ffprobe metadata.
3. Video: frame pHash every 2 seconds plus scene-change frames; extract audio to a standard mono format.
4. PDF: text per page, word-shingle MinHash, page-image pHash. Image: pHash and dHash.
5. Mark shared intros and outros as generic.
6. Fingerprint table: id, content_id, version, kind, time_offset, algorithm_version, descriptor.
7. A self-test: each original matches itself and a re-encoded copy.
OUTPUT: CLI, tables, tests using tiny sample files you generate.
DONE WHEN: self-match tests pass; generic segments are excluded from matching.
DO NOT: store original media in the database.
Write docs/reports/A2.md when done.
```

#### P-A3 Download policy and sandbox
```text
Read CLAUDE.md and docs/reports/A1.md, F2.md.

PHASE A3: Download policy, partial reads, sandbox
GOAL: Fetch the minimum, process it safely, and record the cost.
BUILD:
1. Tiers: 0 metadata only; 1 partial read; 2 full download. Tier 2 needs approval or a high pre-score, plus
   ALLOW_DOWNLOADS=true and room under the daily cap.
2. Tier 1: read a file in chunks using the Telethon download iterator with offsets and request sizes that follow
   Telegram's alignment rules. Handle the error for invalid limits.
3. Processing runs in a container with NO network, read-only inputs, and CPU, memory and time limits.
4. Hash every file on arrival. Maximum file size. Delete after fingerprinting unless a case is verified.
5. download_job table with bytes, seconds and cost. Daily cap on downloads and transcription.
6. Quarantine hook: if a file looks adult or otherwise illegal, stop, delete, record only the fact, and notify
   an admin. (Detection of that is manual for now; just provide the hook.)
OUTPUT: policy module, sandbox runner script, tables, tests with mocks.
DONE WHEN: with ALLOW_DOWNLOADS=false nothing downloads; the cap stops downloads; sandbox runs have no network.
NOT SURE to flag: which video containers decode from a partial sample; write a test plan.
Write docs/reports/A3.md when done.
```

#### P-A4 Image branch
```text
Read CLAUDE.md and docs/reports/A2.md, A3.md.

PHASE A4: Image matching
GOAL: Match images and photos of notes to our originals.
BUILD:
1. Normalise (resize, grayscale, strip EXIF), then pHash and dHash with Hamming search against reference images.
2. If text-heavy and no hash match: OCR (Tesseract with English and Hindi; make the engine pluggable for
   PaddleOCR) and compare text with the original page text by n-gram overlap.
3. Crop and rotation handling with ORB or SIFT and RANSAC on shortlisted pairs only.
4. Logo or watermark template check.
5. Cache by pHash so each unique image is processed once.
6. Output table branch_result with matched content_id, page, score, method.
7. Test generator: make degraded copies (resize, JPEG quality 30, 20% crop, 5 degree rotation, grayscale,
   overlay) of sample originals plus 200 unrelated images, and report recall and false matches per degradation.
OUTPUT: branch, test generator, report command.
DONE WHEN: the report shows recall per degradation and the false-match count on unrelated images.
Write docs/reports/A4.md when done.
```

#### P-A5 Document branch
```text
Read CLAUDE.md and docs/reports/A2.md, A3.md.

PHASE A5: Document matching
GOAL: Match PDFs and Office files to our notes and papers.
BUILD:
1. File hash for exact copies.
2. Text per page with PyMuPDF. If little text, treat as scanned: render pages and send to the image branch.
3. Normalise text, word shingles, MinHash and LSH against reference pages. Report page-level and document-level
   overlap and the list of matched pages.
4. Metadata (title, author, creator tool, dates) as a weak signal.
5. Office files: convert inside the sandbox with macros disabled; flag macros and external links.
6. Test generator: merged, reordered, page-removed, compressed and re-OCR'd versions, plus negatives from
   unrelated text on the same topic.
OUTPUT: branch, tests, report command.
DONE WHEN: overlap works on page-level fixtures; generic syllabus text alone does not produce a strong match.
Write docs/reports/A5.md when done.
```

#### P-A6 Video branch
```text
Read CLAUDE.md and docs/reports/A2.md, A3.md.

PHASE A6: Video matching
GOAL: Find copied lectures, including partial and modified copies.
BUILD:
1. ffprobe and a prefilter (duration range, minimum usable length).
2. Sample frames (about 1 per 2 seconds plus scene changes) and compute 64-bit pHash, plus the hash of the
   mirrored frame.
3. Hamming search with a binary index (BK-tree or multi-index hashing).
4. Temporal alignment: collect matched (candidate time, reference time) pairs and find the dominant line.
   Slope near 1 is a normal copy; allow a configurable slope range for speed changes.
5. Require enough ordered matches over enough seconds. Defaults: at least 10 frames over at least 30 seconds.
   Put these in config and say they are starting guesses.
6. Output matched ranges, frame count, speed factor, confidence category.
7. Test generator with ffmpeg: resize, re-encode, trim intro, add outro, speed 1.25 and 1.5, crop, mirror,
   letterbox, screen-recording style overlay, plus unrelated lectures. Report recall per attack.
OUTPUT: branch, test generator, report command.
DONE WHEN: the report lists which attacks are caught and which are missed; unrelated videos do not match.
Write docs/reports/A6.md when done.
```

#### P-A7 Audio branch
```text
Read CLAUDE.md and docs/reports/A2.md, A3.md.

PHASE A7: Audio and transcript matching
GOAL: Find copies by their audio even when the visuals changed.
BUILD:
1. Extract mono audio at a fixed sample rate.
2. Landmark fingerprint search (audfprint) for partial excerpts. Also wrap Chromaprint behind the same
   interface so we can compare them.
3. Transcribe (faster-whisper) only for shortlisted items. Compare transcript chunks with the reference
   transcript: distinctive phrases in the same order, with timestamps.
4. Optional, behind flags: vocal separation. Do NOT build speaker identification.
5. Output excerpts with timestamps and transcript overlap.
6. Test generator: full audio, 60-second excerpt, 1.25x and 1.5x speed, background music, phone-recording
   simulation (noise and compression). Report recall for audfprint vs Chromaprint vs transcript.
OUTPUT: branch, comparison report, tests.
DONE WHEN: the report says which method works on speech for our samples.
NOT SURE to flag: Hindi and Hinglish transcript accuracy; add a manual evaluation plan.
Write docs/reports/A7.md when done.
```

#### P-A8 Archive branch
```text
Read CLAUDE.md and docs/reports/A3.md, B5.md.

PHASE A8: Archives
GOAL: Handle ZIP, RAR, 7z, TAR and split parts safely.
BUILD:
1. Record name, size, part count; detect missing parts.
2. List entries WITHOUT extracting: names, sizes, count. Build a manifest and reuse the Tier 0 matcher from B5.
3. Password-protected: record and flag for a person. Never try to crack.
4. Extract only inside the sandbox and only if authorised and approved. Guards: max total size, compression
   ratio, file count, depth; reject path traversal, symlinks and absolute paths; never execute anything.
5. Send each extracted file through A1 by type. Delete extracted files after fingerprinting.
OUTPUT: branch, tests with harmless crafted archives (oversized-ratio, traversal path, nested).
DONE WHEN: all crafted unsafe archives are rejected safely; password-protected ones are flagged, not opened.
Write docs/reports/A8.md when done.
```

#### P-A9 Watermark reading
```text
Read CLAUDE.md and docs/reports/A4.md, A6.md.

PHASE A9: Watermark and Leak ID reading
GOAL: Read the student-specific ID from a leaked page or video frame.
INPUT: frames or pages from matched items. Watermark format defined by the platform: a short student ID plus a
6-character render code, with a check character.
BUILD:
1. Locate the watermark: template match for the logo and a search for the moving badge across sampled frames.
2. OCR those regions with enhancement (upscale, threshold, denoise).
3. Parse with a strict pattern and validate the check character. Vote across many frames.
4. Output table watermark_observation: media_item_id, region, ocr_text, parsed_id, check_ok, confidence,
   frame_time, crop_ref. Status "unreadable" when it fails.
5. A stub client for the platform's leak-lookup API (staff only, every lookup logged). Do not call a real server.
6. Test generator: render pages and frames with known IDs, then crop, blur, recompress and screen-capture them.
OUTPUT: branch, test generator, read-rate report.
DONE WHEN: read rate is reported per degradation; a wrong OCR read is caught by the check character.
DO NOT: treat an ID as proof of who leaked; it is an investigative lead.
Write docs/reports/A9.md when done.
```

#### P-A10 Combine and benchmark
```text
Read CLAUDE.md and all docs/reports/A*.md, B5.md, C8.md, F4.md.

PHASE A10: Combine file evidence and benchmark
GOAL: One evidence card per file case, with honest categories.
BUILD:
1. Keep separate evidence per signal (visual sequence, audio excerpt, transcript, page overlap, watermark,
   manifest, Telegram context). Do not blend into one percentage.
2. Categories: strong_candidate, review_required, weak_candidate, no_match_in_processed_content.
3. Rules in config. Example: strong needs an ordered video sequence, or a continuous audio excerpt, or high
   overlap on unique-marker pages, and owner_status=own.
4. Veto: is_notice_allowed() false means no notice, with the reason shown.
5. Evidence card data: matched ranges, side-by-side frames, audio excerpt, transcript snippet, watermark
   observation, source context, hashes. Plug it into the F5 case card.
6. A benchmark command that runs the whole test set and prints recall per attack, precision, false positives,
   and time and cost per hour of video.
OUTPUT: combiner, evidence card, benchmark command, tests.
DONE WHEN: known copies rank above unrelated lectures in the benchmark; every category shows its reasons.
Write docs/reports/A10.md when done.
```

---

## 4. Review prompt (run in a fresh session after each phase)

```text
Read CLAUDE.md and docs/reports/<ID>.md, then review the code changed in this phase. Act as a skeptical
senior engineer and a privacy reviewer. Check:
1. Do tests really test the DONE WHEN checks? Which are missing?
2. Any breach of the HARD RULES in CLAUDE.md (bypassing access, downloading media, auto-sending, plaintext
   sensitive data, logs with personal data, overwritten originals)?
3. Any claim in code, comments or docs that is not backed by a test or a source?
4. Edge cases: empty input, huge input, duplicate input, non-English and Hinglish text, malformed URLs and files.
5. Security: SSRF, injection, path traversal, secrets in code, unsafe deserialisation.
6. Cost risk: anything that could download or compute far more than needed.
Return a list of problems ordered by severity, each with a file reference and a suggested fix. Do not change
code yet. Do not praise; list only problems and unverified items.
```

## 5. Bring-back format (paste this to me or your personal Claude)

```text
PHASE: <ID>
What was built: <3 lines>
Test results: <pass/fail counts and the key metrics>
Review findings still open: <list>
NOT SURE items: <list>
Decisions I need: <list>
```

## 6. Tips

- Save every phase report. Together they become your documentation for the review and for counsel.
- If a phase is too big for one session, split it by the numbered BUILD items and re-use the same prompt.
- Build tiny sample data first (5 to 10 posts, 3 links, 1 lecture, 10 degraded copies). Do not point anything at real Telegram until F1 counsel sign-off and F2 are done.
- Where a prompt says NOT SURE, the agent must write a manual test plan. Run those plans yourself, on your own test channel and links.