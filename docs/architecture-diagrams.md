# FRIDA-2026 Backend Architecture Diagrams

This document contains Mermaid architectural figures for the three strategic initiatives defined in [`ROADMAP.md`](../ROADMAP.md).

These are text-based diagrams that render in GitHub, GitLab, and most modern Markdown viewers.

---

## 1. Additional Data Formats

### 1.1 Ingestion & Canonical Pipeline

```mermaid
flowchart LR
    A[Upload file<br/>CSV / Excel / JSON / SQL / Parquet] --> B{Format detection<br/>extension + sniff + override}
    B --> CSV[CSV Parser]
    B --> XL[Excel Parser<br/>sheet selection]
    B --> JSON[JSON Parser]
    B --> SQL[SQL Dump Parser<br/>SQLite / PostgreSQL]
    B --> PARQ[Parquet Parser]

    CSV --> DF[Polars DataFrame<br/>canonical representation]
    XL --> DF
    JSON --> DF
    SQL --> DF
    PARQ --> DF

    DF --> S[Infer schema<br/>allow user override]
    S --> PS[Parquet file storage<br/>canonical format]
    PS --> E{Export request<br/>any supported format}

    E --> OC[CSV export]
    E --> OX[Excel export]
    E --> OJ[JSON export]
    E --> OP[Parquet export]
```

**Key points**
- Original uploaded files are **not** retained.
- All formats are converted to a **Polars DataFrame** and persisted as **Parquet**.
- Export can produce any supported format regardless of the original upload format.
- Schema is inferred automatically but can be overridden by the user.

### 1.2 Parser Registry Abstraction

```mermaid
flowchart TB
    subgraph Input["Input formats"]
        CSV
        XL["Excel"]
        JSON
        SQL["SQL dumps"]
        PARQ["Parquet"]
    end

    D[Format detector] --> R["Parser registry<br/>format → parser"]
    CSV --> R
    XL --> R
    JSON --> R
    SQL --> R
    PARQ --> R

    R --> C[Canonical Polars DataFrame]
    C --> W[Parquet writer]
    W --> Store[(Parquet storage)]
    Store --> E[Exporter registry]
    E --> OC[CSV]
    E --> OX[Excel]
    E --> OJ[JSON]
    E --> OP[Parquet]
```

---

## 2. Automatic Privacy Configuration Profiles

### 2.1 Profile Application Flow

```mermaid
flowchart LR
    A[User selects columns<br/>to anonymize] --> B{Heuristic engine<br/>recognizes column role?}
    B -->|yes| C[Recommend strategy<br/>per column]
    B -->|no| D[Block processing<br/>until user assigns]

    C --> E[User selects level<br/>High Privacy / Balanced / High Utility]
    E --> F[Map to per-strategy<br/>parameter values]
    F --> G[Review / override<br/>recommended config]
    D --> G

    G --> H[Run anonymization job]
    H --> I[Store config snapshot<br/>for audit]
    I --> J[Anonymized output]
```

**Key points**
- Column selection is **always user-driven**.
- Heuristics recommend strategies **only** for selected columns that match known roles.
- The privacy/utility level is a **single global slider** for the whole job.
- Expert mode allows full manual parameterization.

### 2.2 Heuristic & Parameter Mapping

```mermaid
flowchart TB
    A[User-selected columns] --> B[Heuristic rule engine]
    B --> C{Column role detected}
    C -->|email / name / address| SA[structure_aware masking]
    C -->|id / ssn / cpf| PM[proportional masking]
    C -->|numeric quasi-identifier| KA[k_anonymity]
    C -->|sensitive numeric| DP[differential_privacy]
    C -->|unmatched| U[User must assign]

    SA --> L[Privacy level]
    PM --> L
    KA --> L
    DP --> L
    U --> L

    L -->|High Privacy| HP[stricter parameters]
    L -->|Balanced| BL[balanced parameters]
    L -->|High Utility| HU[lighter parameters]

    HP --> R[Reviewable config]
    BL --> R
    HU --> R
    R --> J[Job execution]
```

---

## 3. Collaborative Anonymization Hub

### 3.1 High-Level System Components

```mermaid
flowchart TB
    subgraph Institutions["Institutions"]
        IA[Institution A]
        IB[Institution B]
        IC[Institution C]
    end

    subgraph Peers["Peer pool (admin-approved & credentialed)"]
        PA[Institution peer A]
        PB[Institution peer B]
        PT[Vetted third-party peer]
    end

    H[Hub coordinator]
    H -->|key management<br/>policy enforcement| KM[(Key store)]
    H -->|peer registry<br/>health & reputation| PR[(Peer registry)]
    H -->|catalog hosting| CAT[(Hub catalog)]

    IA -->|submit dataset + constraints| H
    IB -->|submit dataset + constraints| H
    IC -->|submit dataset + constraints| H

    H -->|assign encrypted batches| PA
    H -->|assign encrypted batches| PB
    H -->|assign encrypted batches| PT

    PA -->|anonymized batch| H
    PB -->|anonymized batch| H
    PT -->|anonymized batch| H

    H -->|bind batches + final dataset| CAT
    CAT -->|download| U[Registered users]
```

### 3.2 Batch Processing Flow

```mermaid
flowchart TB
    A[Institution submits dataset<br/>+ constraints] --> B[Hub splits into batches]
    B --> C{Own peer or delegate?}

    C -->|own| D[Institution peer<br/>processes locally]
    C -->|delegate| E[Hub selects peer<br/>from approved pool]

    E --> F{Matches constraints?<br/>region / tier / whitelist}
    F -->|no| G[Block processing<br/>notify owner]
    F -->|yes| H{Owner policy allows<br/>key release?}
    H -->|no| G
    H -->|yes| I[Hub releases key<br/>sends encrypted batch]

    I --> J[Peer decrypts<br/>anonymizes batch]
    J --> K[Peer deletes raw data<br/>immediately]
    K --> L[Return anonymized batch<br/>to Hub]
    D --> L

    L --> M[Hub binds all batches<br/>into final dataset]
    M --> N{Owner publishes<br/>to catalog?}
    N -->|yes| P[Hub catalog]
    N -->|no| Q[Return to owner]
    P --> R[Registered users<br/>download]
```

**Key points**
- The Hub always binds all batches to ensure the integrity of the final anonymized dataset.
- Peers delete raw encrypted data immediately after processing.
- Only admin-approved, credentialed peers can receive batches.
- Owner policy controls which peers may receive keys (region, tier, whitelist).

### 3.3 Peer Delegation Sequence

```mermaid
sequenceDiagram
    participant Owner as Institution Owner
    participant Hub as Hub Coordinator
    participant Peer as Vetted Peer
    participant Catalog as Hub Catalog
    participant User as Registered User

    Owner->>Hub: Submit dataset + constraints
    Hub->>Hub: Split into batches
    Hub->>Hub: Select peer matching constraints
    Hub->>Hub: Check owner policy<br/>for key release
    Hub->>Peer: Send encrypted batch + key
    Peer->>Peer: Decrypt, anonymize,<br/>delete raw data
    Peer->>Hub: Return anonymized batch
    Hub->>Hub: Bind all batches
    Hub->>Owner: Final anonymized dataset
    Owner->>Hub: Publish to catalog
    Hub->>Catalog: Host anonymized dataset
    User->>Catalog: Discover & download
```

### 3.4 Peer Credentialing & Trust

```mermaid
flowchart LR
    A[Admin approves peer] --> B[Issue credentials<br/>mTLS / API tokens]
    B --> C[Peer registers in pool]
    C --> D[Health checks]
    C --> E[Job success metrics]
    C --> F[Audit logs]
    D --> G[Reputation / tier]
    E --> G
    F --> G
    G --> H[Hub selects peer<br/>within owner constraints]
```

### 3.5 Key Management Lifecycle

```mermaid
flowchart LR
    A[Owner defines policy<br/>region / tier / whitelist] --> B[Submit job]
    B --> C[Hub selects peer]
    C --> D{Peer matches policy?}
    D -->|yes| E[Generate ephemeral key]
    D -->|no| F[Block processing]
    E --> G[Encrypt batch with key]
    G --> H[Send key to peer<br/>under audit]
    H --> I[Peer decrypts & processes]
    I --> J[Revoke / expire key<br/>after processing]
    J --> K[Retain key audit log]
```

### 3.6 Failure & Retry Model

```mermaid
flowchart TB
    A[Peer assigned batch] --> B{Peer succeeds?}
    B -->|yes| C[Return anonymized batch]
    B -->|no| D{Retries left?}
    D -->|yes| E[Reassign to another peer<br/>within constraints]
    D -->|no| F[Mark job failed<br/>notify owner]
    E --> B
    C --> G[Hub binds batch]
```

**Key points**
- Failed batches are reassigned to another compliant peer, not auto-relaxed to non-compliant peers.
- Retries are bounded; if the pool cannot satisfy constraints, the job fails open by blocking.

---

## 4. Cross-Initiative Data Flow

This diagram shows how the three initiatives connect end-to-end.

```mermaid
flowchart TB
    subgraph DataFormats["Data Formats"]
        A[Upload any format] --> B[Canonical Parquet]
    end

    subgraph PrivacyProfiles["Privacy Profiles"]
        C[User selects columns] --> D[Heuristic recommendations]
        D --> E[High Privacy / Balanced / High Utility]
        E --> F[Reviewable config]
    end

    subgraph Hub["Collaborative Anonymization Hub"]
        G[Split into batches] --> H[Process on peers]
        H --> I[Hub binds final dataset]
        I --> J{Publish?}
        J -->|yes| K[Hub catalog]
        J -->|no| L[Return to owner]
    end

    B --> C
    F --> G
    K --> M[Registered users]
    L --> N[Owner download]
```

---

## 5. Security Boundaries

This diagram highlights the trust boundaries and what data is retained where.

```mermaid
flowchart TB
    subgraph Owner["Institution / Owner"]
        O1[Raw dataset]
        O2[Owner policy<br/>constraints]
    end

    subgraph Hub["Hub (trusted coordinator)"]
        H1[Batch splitter]
        H2[Key store<br/>owner policy]
        H3[Peer registry]
        H4[Anonymized batch binder]
        H5[Catalog store]
    end

    subgraph Peer["Vetted peer (transient)"]
        P1[Encrypted batch]
        P2[Ephemeral key]
        P3[Anonymize]
        P4[Delete raw data]
    end

    subgraph CatalogUsers["Registered users"]
        U1[Discover]
        U2[Download]
    end

    O1 -->|split| H1
    H1 -->|encrypted batch| P1
    O2 --> H2
    H2 -->|key release| P2
    P1 --> P3
    P2 --> P3
    P3 --> P4
    P3 -->|anonymized batch| H4
    H4 --> H5
    H5 --> U1
    H5 --> U2
```

---

## Notes

- `Hub` is a trusted coordinator for assignment, key management, and catalog hosting. It does not store raw uploaded datasets.
- `Peer` is a transient processing node. It sees plaintext only after decryption, and must delete raw data immediately after processing.
- `Owner` retains control through policies that constrain which peers may receive keys.
- `Registered users` can only see and download datasets that have been explicitly published to the catalog.
