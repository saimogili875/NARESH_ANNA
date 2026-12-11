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
