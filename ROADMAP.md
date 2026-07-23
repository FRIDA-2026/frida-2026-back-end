# FRIDA-2026 Backend Roadmap

> **Status:** Living document. Data Formats and Privacy Profiles have been grilled and resolved. The Collaborative Anonymization Hub is scoped at a high level and still needs a dedicated grilling session.

---

## 1. Vision

Build a backend that lets institutions and users **ingest, anonymize, manage, and share datasets** in a secure, auditable, and non-expert-friendly way. The three initiatives below move the platform from a single-user CSV anonymizer toward a multi-format, privacy-aware, federated data collaboration system.

---

## 2. Strategic Initiatives

### 2.1 Initiative: Support for Additional Data Formats

**Goal:** Expand ingestion and export beyond CSV so users can bring data in the formats they already use, then download anonymized results in any supported format.

#### Decisions already made

| Topic | Decision |
|-------|----------|
| Scope | Round-trip: **ingest + export** for every supported format. |
| Canonical representation | **Polars DataFrame** persisted as **Parquet**. Original format metadata is not retained. |
| File retention | Only the **canonical Parquet file** is stored. Original uploaded files are **not retained**. |
| Initial formats | CSV (current), **Excel**, **JSON**, **SQL dumps** (SQLite + PostgreSQL). **Parquet** is the next addition after the initial set. |
| Format detection | **Hybrid**: file extension first, content sniffing for ambiguous cases, user override allowed. |
| Export flexibility | Users can export in **any supported format**, regardless of the original upload format. |
| Schema handling | **Infer** column types from data, with **user override** before anonymization. |
| Excel specifics | User selects the sheet; **first sheet is the default** if not specified. |
| Engine | Keep **Polars**. DuckDB was considered but rejected for this scope. |

#### Implementation phases

1. **Foundation** — Replace the current CSV-only `file_path` storage with a Parquet-backed canonical pipeline and a generic format-reader abstraction.
2. **Excel** — Add `xlsx`/`xls` ingestion/export with sheet selection.
3. **JSON** — Support both line-delimited JSON and array-of-objects JSON.
4. **SQL dumps** — Add SQLite and PostgreSQL static dump parsing.
5. **Parquet & beyond** — Add native Parquet, then add formats based on measured demand (XML, Avro, ORC, etc.).

#### Open questions to resolve during implementation

- Exact validation rules for malformed files per format.
- Streaming/chunking limits for large Excel/JSON/SQL dumps.
- Error-message design for users when a file fails to parse.

---

### 2.2 Initiative: Automatic Privacy Configuration Profiles

**Goal:** Give non-expert users predefined, privacy-preserving configurations while keeping full manual control available for advanced users.

#### Decisions already made

| Topic | Decision |
|-------|----------|
| Profile type | **Privacy/utility slider** — 3 discrete levels the user picks before anonymizing. |
| Utility vs security level | **3 discrete presets**: **High Privacy**, **Balanced**, **High Utility**. The slider determines per-strategy parameter values for the selected columns. |
| Level scope | **Global** — one slider applies to all selected columns in the job. |
| Parameter mapping | **Per-strategy** — each strategy has its own level values. Built-in defaults, with admin override allowed per deployment. |
| Column selection | **Always user-driven** — heuristics recommend strategies only for columns the user has explicitly chosen to anonymize. |
| Manual mode | **Preserved as an advanced option** alongside the slider. |
| Customizability | The slider is a **starting point** — auto-apply strategies and parameters, then let the user tweak them, including switching to expert mode. |
| Heuristic strategy mapping | **Rule-based heuristics** detect column roles from name and type, then recommend strategies for user-selected columns. |
| Expert mode | **Full parameterization** of every strategy parameter; users can start from a generated config and override everything, or build a config from scratch and save it as an expert profile. |
| Unmatched columns | For user-selected columns that don't match any heuristic pattern, processing is **blocked** until the user assigns a strategy. |
| Review step | **Yes** — show the recommended strategies and parameters before execution so users can confirm or tweak. |
| Storage | Privacy levels and expert profiles are **reusable templates** stored in the database. |
| Permissions | **Admins** create system profiles; **users** can create private profiles. Built-in profiles are protected from deletion. |
| Auditing | Each anonymization job stores a **snapshot** of the applied config; profile updates affect only future jobs. |

#### Starter heuristics for standard templates

The rules below apply to **columns the user has already selected** for anonymization. They recommend the strategy and parameters for each selected column based on its role.

| Column role | Detected by | Suggested strategy |
|-------------|-------------|-------------------|
| Email, phone, name, address | Name patterns + string type | `structure_aware` masking |
| ID, SSN, CPF, passport | Name patterns + string/numeric type | `proportional` masking (or `k_anonymity` for strict levels) |
| Numeric quasi-identifiers (age, ZIP, salary) | Name patterns + numeric type | `k_anonymity` or `differential_privacy` depending on the level |

#### Implementation phases

1. **Profile model, levels, & API** — Create `PrivacyProfile` entity, discrete level definitions, expert-mode parameter schema, endpoints, and admin/user permission model. Ensure the user always selects which columns to anonymize before applying a profile.
2. **Recommendation engine** — Build the heuristic rule engine that maps column roles to strategies.
3. **Built-in slider levels** — Ship High Privacy, Balanced, and High Utility level definitions with default parameter mappings.
4. **Advanced profiles** — Add expert profiles and user-created private profiles.
5. **UX polish** — Add clear review/override UI, audit snapshot display, and block-on-unmatched UX.

#### Open questions to resolve during implementation

- Exact pattern dictionary and localization for column-name heuristics.
- How to evaluate/test profile quality against sample datasets.
- Whether to expose a preview of the recommendation before job execution.
- How to handle columns the user selects but that the heuristic rules don't recognize.
- How discrete levels map to concrete parameters for each strategy.

---

### 2.3 Initiative: Collaborative Anonymization Hub

**Goal:** Enable multiple institutions to **contribute datasets in batches and coordinate anonymization processing across them** (federated batch processing).

> **⚠️ Grilled and resolved at a high level.** The federated batch-processing model and catalog boundaries are defined; implementation details remain as open questions below.

#### Decisions made so far

| Topic | Decision |
|-------|----------|
| Model | **Federated batch processing** — multiple institutions contribute datasets in batches, and the Hub coordinates processing across them. |
| Peer eligibility | **Peer-side nodes can be eligible to process dataset batches** — not limited to the central Hub. |
| Peer model | **Hybrid** — data-owning institutions process their own data by default; can optionally delegate to vetted third-party peers. |
| Data movement to delegated peers | **Encrypted dataset batch** moves to the vetted peer for processing. |
| Peer credentialing | **Admin-approved, credentialed peers** — only peers approved by an admin can receive and process dataset batches. |
| Key management | **Hub holds encryption keys** for delegated batches; owner defines an approval policy (region, tier, whitelist/blacklist); the Hub releases keys to matching peers **without per-job approval**. |
| Peer selection | **Hub selects** from the admin-approved credentialed peer pool; the institution does not pick a specific peer. |
| Peer selection constraints | **Institutions can set constraints** — region/jurisdiction, peer tier/reputation, and whitelist/blacklist; the Hub selects freely within those constraints. |
| No-match policy | **Block processing** if no peer matches the constraints; notify the user and let them relax constraints or wait. |
| Peer output & data lifecycle | Peer returns the **anonymized dataset batch** to the Hub; the Hub binds all batches to ensure the integrity of the final anonymized dataset; raw encrypted data is **deleted immediately** after processing. The owner can then optionally publish the final dataset to the catalog. |
| Catalog access boundary | **Registered users only** — the catalog is not public; only users of the FRIDA system can discover and download published datasets. |
| Catalog access control | **Open within registered users** — any registered user can download any published dataset, matching current behavior. |

#### Known scope

- Federated batch processing across multiple institutions.
- Hybrid peer model: institutions process their own data by default and can delegate to vetted peers.
- Hub binds anonymized batches, hosts an optional shared catalog, and enforces access for registered users.

#### Open questions to resolve during implementation

| Area | Questions |
|------|-----------|
| Peer credentialing | What is the exact mechanism for admin approval and peer identity verification (mTLS, API tokens, etc.)? |
| Peer tier/reputation | What metrics define peer tiers and reputation? |
| Peer incentives | Why do peers join the network? Voluntary, partnership, or paid? |
| Failure handling | What happens when a peer fails during processing? Retry, fallback, or fail? |
| Peer software | Is the peer a separate service, a Docker image, or a library? |
| Key lifecycle | How are keys generated, rotated, revoked, and audited? |
| Catalog metadata | What fields describe published datasets in the catalog? |
| Catalog versioning | How are updates to published datasets handled? |

#### Suggested sequencing

This initiative depends on Data Formats and Privacy Profiles. It should be implemented **after** both are in place.

---

## 3. Recommended Implementation Order

1. **Data Formats** — Foundational. Every other feature depends on the ability to ingest, represent, and export data.
2. **Privacy Profiles** — Builds on the schema and column-type inference produced by the Data Formats pipeline.
3. **Collaborative Anonymization Hub** — Builds on both, and requires its own governance grilling.

---

## 4. Cross-Cutting Concerns

| Concern | Guidance |
|---------|----------|
| Security | Never store original files. Encrypt Parquet canonical files. Validate all parsers against path traversal, oversized files, and injection. |
| Audit | Every anonymization job keeps a snapshot of its format, profile, and config. Profile changes must be append-only or versioned. |
| Performance | Use Polars lazy/streaming for large files. Add per-format size limits. Consider background tasks for conversion. |
| Error handling | Fail fast on parse errors with format-specific, actionable messages. Block on unmatched columns. |
| Testing | Add sample datasets per format and golden-file tests for round-trip conversion. Add profile recommendation tests. |
| Migration | Existing CSV datasets stay in CSV; migrate to Parquet canonical storage during the Data Formats foundation phase. |

---

## 5. Definition of Done (per initiative)

- **Data Formats:** All listed formats can be uploaded and downloaded in any supported format; existing tests pass; new tests cover each format.
- **Privacy Profiles:** Built-in privacy levels and heuristic rules can be applied to user-selected columns, generate a tweakable config with a review step, and produce auditable snapshots.
- **Collaborative Hub:** Federated batch processing with hybrid peer model, encrypted batch delegation, peer credentialing and selection, Hub batch binding, optional catalog contribution, and registered-user access implemented.

---

## 6. Next Steps

1. Create the Parquet-backed canonical pipeline for Data Formats.
2. Add Excel ingestion and export.
3. Add JSON and SQL dump support.
4. Implement the Privacy Profile model, recommendation engine, and built-in templates.
5. Implement the Collaborative Anonymization Hub: peer credentialing, batch coordination, catalog hosting, and access controls.

---

*Last updated: 2026-07-23 — after grilling Data Formats and Privacy Profiles.*
