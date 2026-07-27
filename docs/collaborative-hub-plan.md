# Collaborative Anonymization Hub — Architecture Plan

Decisions from `/grilling` session on [docs/architecture-diagrams.md §3](./architecture-diagrams.md).

## Topology & Trust

- **Centralized Hub**, operated by the consortium on legal trust.
- TLS between Hub and peers. **No key management** — ephemeral keys, key store, key lifecycle, and key audit logs from the original diagrams are removed.
- Hub splits raw datasets in plaintext, assigns batches to peers, binds results.
- **Flat user model** (like Kaggle): a CLIENT user account can be a data owner, a peer operator, or both. No separate "institution" entity.

## Peer Model

| Decision | Choice |
|---|---|
| Connection | WebSocket tunnel (peer → Hub), works through NAT/firewalls |
| Work dispatch | **Peer polls** (`GET /batches/next`) — pull model |
| Auth | API token (Bearer) on every request |
| Identity | Peer == user account. Same CLIENT user can be data owner, peer operator, or both (Kaggle-style). Admin creates a pending peer record; the user activates it by generating a token |
| Approval | Admin sets region/tier metadata at creation + health gate (first successful poll marks peer `active`) |
| Concurrency | One batch at a time per peer |
| Load balancing | Round-robin among eligible peers |
| Result delivery | Peer POSTs anonymized batch back to Hub (async) |

## Batch Splitting

- Reuses existing code: `_iter_decrypted_batches` + `_stream_masked_batches_to_csv` in `app/tasks/dataset.py`.
- Fixed-size **row-based batches** (`STREAM_BATCH_SIZE` rows). Blind split — no entity grouping.
- Each batch tagged with a **sequence number** for ordered assembly.

## Strategy Routing

| Operation | Where |
|---|---|
| Local (structure-aware masking, proportional, pseudonymization) | Peers |
| Global (k-anonymity, differential privacy) | Hub on the full dataset |

## Peer Selection & Constraints

- Owner defines per-job constraints (region, tier, whitelist).
- Hub filters eligible peers → round-robin assignment.
- **No eligible peers** → offer owner: run directly on Hub or relax constraints.

## Failure & Retry

| Scenario | Action |
|---|---|
| Peer heartbeat lost | Reassign batch to next eligible peer |
| Peer returns error/crash | Reassign, up to 2 retries |
| All retries exhausted | Notify owner, raw data retained for owner decision |
| Validation | **Schema check only** (columns match expected header). No quality/re-ID scan. |
| Cancellation | **Immediate**. In-flight batches abandoned, all output discarded. |

## Reputation & Health

- **Health**: passive — poll heartbeat. No peer polls for N seconds = unreachable.
- **Reputation**: public leaderboard. Built from audit logs + job success rate.
- **Consequences**: admin-configurable threshold for pool exclusion.

## Catalog

- **Self-service publish** by owner after binding. No admin curation.
- Accessible to **any registered platform user**.
- **Search/filter** reuses existing `QueryOptions` infrastructure (title, keywords, status, etc.).
- **Overwrite** on re-submission. No versioning.

## Provenance

- Reuses existing certificate system (`CertificateService`, PDF generation, download, email).
- Every completed anonymization produces a verifiable certificate with file hash.

## Data Lifecycle

- Submission is the only copy. Hub retains raw data temporarily.
- 2 retries exhausted → owner decides (retry again, run on Hub, or discard).
- Peers delete raw batch data immediately after POSTing result.
- Hub deletes raw data after successful binding + catalog publish (or owner return).

## Removed from Original Diagrams

- Key Store (`KM`) — no keys to manage
- Key Management Lifecycle (3.5) — no lifecycle
- Ephemeral key generation, release, revocation — TLS replaces all of it
- Encryption gates in batch processing flow (3.2) — batches go plaintext over TLS
