
# Sentinel Guard Engine

![tests](https://github.com/rcortez056-spec/sentinel_guard_engine/actions/workflows/tests.yml/badge.svg)

Sentinel checks every agent action before it runs. Each transaction is assigned an ID, checked against the rules, locked to prevent duplicate execution, logged, and released. If an action fails, it is flagged for manual review and is not retried automatically.

## The 7-Step Flow
1. **INGEST:** Assign a transaction ID (`TX-timestamp-seq`). Status: `INCOMING`.
2. **STATE QUERY:** Block if the same idempotency key is locked or already succeeded (`BLOCKED`).
3. **RULES:** Reject malformed requests before anything executes.
4. **LOCK:** Claim the idempotency key atomically (enforced by a partial unique index).
5. **EXECUTE:** Run the registered action. Errors go to manual review.
6. **RELEASE:** Mark `SUCCESS` or `ERROR` and release the lock.
7. **LOG:** Write every step to the audit log with a UTC timestamp.

## Demo Actions
`send_email` and `crm_update` are simulated stubs. They don't contact an email server or CRM. Replace them with real integrations before production use.

## Status
Prototype. Python standard library only. Tested on Python 3.9 to 3.13.

## Run it
```bash
python guard_engine.py                      # demo: normal, duplicate, malformed, failing request
python -m unittest discover -s tests -t .   # 22 tests
```

## Honest limits
- **One machine, one SQLite file.** The lock is a database row, so it is only as shared as that file. It does not coordinate across servers.
- **A crash during EXECUTE leaves the key locked.** There is no lock expiry or recovery, so a person has to clear that transaction before the key can be used again.
- **The idempotency key is trusted as given.** The engine does not check that the key matches the payload.
- **Failures are never retried.** A failed action goes to the manual review queue. Re-submitting the same key afterward is allowed and runs again.
- **The demo actions are stubs.** `send_email` and `crm_update` contact nothing.
- **The browser demo is scripted.** It is not connected to this Python code.

## Live Demo
https://sentinel-1-ramon.netlify.app/: scripted scenarios in the browser, no live API calls.

[![LinkedIn](https://img.shields.io/badge/LinkedIn-Ramon%20Cortez-0A66C2?logo=linkedin&logoColor=white)](https://www.linkedin.com/in/ramon-cortez-a227a2112)
