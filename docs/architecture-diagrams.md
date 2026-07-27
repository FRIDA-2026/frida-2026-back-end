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
    E --> OS[SQL]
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
    subgraph Owners["Data Owners"]
        DO1[User A]
        DO2[User B]
        DO3[User C]
    end

    subgraph Hub["Hub Coordinator"]
        SR[Strategy Router<br/>local vs global]
        PR[(Peer Registry)]
        CAT[(Hub Catalog)]
        SR <-->|lookup / update| PR
        SR -->|publish| CAT
    end

    subgraph Peers["Peer Pool"]
        P1[Peer A]
        P2[Peer B]
        P3[Peer C]
    end

    Owners -->|submit dataset<br/>+ constraints| SR
    Owners -.->|can also run a peer| Peers

    Peers -->|poll for work| SR
    SR -->|assign batch<br/>plaintext over TLS| Peers
    Peers -->|return anonymized batch| SR

    CAT -->|discover / download| RU[Registered Users]
```

### 3.2 Batch Processing Flow

```mermaid
flowchart TB
    A[Data owner submits dataset<br/>+ constraints] --> B[Hub splits into row batches<br/>STREAM_BATCH_SIZE rows each]
    B --> C{Strategy type?}

    C -->|local ops<br/>masking / proportional| D[Route to peer pool]
    C -->|global ops<br/>k-anonymity / DP| G_HUB[Hub processes full dataset]

    D --> E{Peer available<br/>matching constraints?}
    E -->|yes| F[Assign batch to peer<br/>plaintext over TLS]
    E -->|no| OFFER{Offer owner:<br/>Hub-direct or relax?}
    OFFER -->|Hub-direct| G_HUB
    OFFER -->|relax| E2[Retry with relaxed<br/>constraints]
    E2 --> E

    F --> J[Peer polls → receives batch<br/>anonymizes, deletes raw data]
    J --> K[Peer POSTs anonymized batch<br/>back to Hub]
    G_HUB --> L[Hub binds all batches<br/>into final dataset]
    K --> L

    L --> M{Owner publishes<br/>to catalog?}
    M -->|yes| P[Hub catalog]
    M -->|no| Q[Return to owner]
    P --> R[Registered users<br/>download]
```

**Key points**
- Row-based batches with sequence numbers for ordered assembly.
- **Local anonymization ops** (masking, proportional) → peer pool in parallel.
- **Global ops** (k-anonymity, DP) → Hub runs on the full dataset.
- Peers delete raw data immediately after processing.
- TLS secures transport; no application-level encryption or key management.
- Owner constraints (region, tier, whitelist) filter eligible peers.
- Flat user model (like Kaggle): same CLIENT account can be data owner, peer operator, or both.

### 3.3 Peer Delegation Sequence

```mermaid
sequenceDiagram
    participant Owner as Data Owner<br/>CLIENT user
    participant Hub as Hub Coordinator
    participant Peer as Vetted Peer
    participant Catalog as Hub Catalog
    participant User as Registered User

    Owner->>Hub: Submit dataset + constraints
    Hub->>Hub: Split into batches, tag with sequence #
    Hub->>Hub: Classify strategies (local vs global)
    Note over Hub: global ops run on Hub

    Peer->>Hub: Poll: GET /batches/next
    Hub->>Hub: Select peer matching constraints<br/>(round-robin among eligible)
    Hub->>Peer: Assign batch (rows + strategy config)
    Peer->>Peer: Anonymize, delete raw data
    Peer->>Hub: POST anonymized batch

    Hub->>Hub: Bind all batches by sequence #
    Hub->>Owner: Final anonymized dataset
    Owner->>Hub: Publish to catalog
    Hub->>Catalog: Host anonymized dataset
    User->>Catalog: Discover & download
```

### 3.4 Peer Credentialing & Trust

```mermaid
flowchart LR
    A[Admin creates pending<br/>peer record + metadata] --> B[User activates peer<br/>generates API token]
    B --> C[Peer connects via<br/>WebSocket tunnel]
    C --> D[Peer polls Hub<br/>→ marked active]
    D --> E[Health checks<br/>via poll heartbeat]
    C --> F[Job success metrics]
    C --> G[Audit logs]
    E --> H[Reputation / tier<br/>public leaderboard]
    F --> H
    G --> H
    H --> I[Hub selects peer<br/>round-robin within<br/>owner constraints]
```

### 3.5 Strategy Routing

```mermaid
flowchart LR
    A[Owner submits job<br/>columns + strategies + level] --> B[Hub classifies strategies]
    B --> C{Operation type?}
    C -->|local<br/>masking / proportional| D[Split into batches<br/>→ peer pool]
    C -->|global<br/>k-anonymity / DP| E[Hub processes full dataset]
    D --> F[Peers poll for batches<br/>→ anonymize → POST back]
    E --> G[Hub binds all results]
    F --> G
```

### 3.6 Failure & Retry Model

```mermaid
flowchart TB
    A[Peer assigned batch] --> B{Peer heartbeat alive?}
    B -->|no| D{Retries left?}
    B -->|yes| C{Peer returns result?}
    C -->|yes| SCHEMA{Schema check:<br/>columns match?}
    SCHEMA -->|yes| G[Hub binds batch]
    SCHEMA -->|no| REJ[Reject batch]
    REJ --> D
    C -->|timeout / error| D
    D -->|yes| E[Reassign to another peer<br/>within constraints]
    E --> A
    D -->|no| F[Retries exhausted<br/>offer owner:<br/>Hub-direct / retry / discard]
    G --> H[Mark batch complete]

    CANCEL[Owner cancels job] -.-> X[Abandon in-flight batches<br/>discard bound output<br/>reset dataset status]
```

**Key points**
- Heartbeat-based timeout: peer stops polling → batch reassigned after window.
- Output validated by **schema check only** (columns match expected header).
- 2 retries max, then owner decides (Hub-direct, retry again, or discard).
- Cancellation is immediate: in-flight batches abandoned, all output discarded.
- Raw data retained at Hub until success or owner discard.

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
        G[Classify strategies<br/>local vs global] --> H[Peers: poll for batches<br/>Hub: process global ops]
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
    subgraph Owner["Data Owner<br/>CLIENT user"]
        O1[Raw dataset]
        O2[Owner policy<br/>constraints]
    end

    subgraph Hub["Hub (trusted coordinator)"]
        H1[Batch splitter<br/>+ strategy router]
        H2[Peer registry<br/>+ owner constraints]
        H3[Anonymized batch binder]
        H4[Catalog store]
    end

    subgraph Peer["Vetted peer (transient)"]
        P1[Plaintext batch<br/>over TLS]
        P2[Anonymize]
        P3[Delete raw data]
    end

    subgraph CatalogUsers["Registered users"]
        U1[Discover]
        U2[Download]
    end

    O1 -->|split| H1
    O2 --> H2
    H1 -->|assign batch| P1
    P1 --> P2
    P2 --> P3
    P2 -->|anonymized batch| H3
    H3 --> H4
    H4 --> U1
    H4 --> U2
```

---

## Notes

- `Hub` is a centralized trusted coordinator. It stores raw uploaded data temporarily and splits it in plaintext.
- `Peer` is a transient processing node. It polls the Hub for work (pull model), sees plaintext over TLS, and must delete raw data immediately after processing.
- `Data Owner` is a CLIENT platform user. Same account can own datasets and/or run a peer — one user, two hats (like Kaggle).
- `Owner` retains control through constraints (region, tier, whitelist) that filter which peers may receive batches.
- No application-level encryption or key management — TLS secures transport between all components.
- `Strategy router` classifies anonymization operations: local ops (masking, proportional) go to the peer pool; global ops (k-anonymity, DP) run on the Hub.
- `Registered users` can discover and download datasets published to the catalog by the owner.
