# Sprint Cards — Frontend: Data Formats + Privacy Profiles

> Target: November 2026. 9 sprints (2-week), starting Jul 27.
> Team: 1 experienced + 2 juniors. Runs ~1 sprint behind backend.
> Backend ref: [docs/sprints/data-formats-profiles.md](docs/sprints/data-formats-profiles.md)

---

## Decisions from grilling

| Decision | Choice |
|----------|--------|
| Upload flow | Always server-side via `POST /datasets/{id}/upload`. Remove PapaParse. |
| Anonymization UI | Single page with Guided / Expert toggle after column selection. |
| Download format | Dropdown button, defaults to `original_format`. |
| Backend integration | Work 1 sprint behind, wire against agreed API contracts. |
| Privacy level control | 3 segmented buttons (High Privacy / Balanced / High Utility). |
| Column selection | Table with rows: checkbox, name, dtype, inline recommendation badge. Click row to expand override panel. |
| Level selector position | Above the column table. Changing level updates all inline badges. |
| Review step | Inline — column table IS the review. No separate confirmation page. |

---

## Sprint 1 — Prep + Design System (Jul 27 – Aug 7)

Backend state: Sprint 1 (interfaces, migration). No new endpoints to integrate with yet.

### Card F1.1 — Remove PapaParse, add generic file upload component

**Who:** J1
**Label:** `frontend`, `sprint-1`, `format`
**Depends on:** Nothing

Replace `DatasetUploader`:

- Remove `papaparse` dependency and all CSV-specific logic
- Accept any file type (no `accept=".csv"`)
- Show file name + size after selection
- Emit `onFileSelected(file)` — no client-side parsing
- Display supported formats hint: "CSV, Excel, JSON, Parquet, SQLite"

**Accept:**
- User can select any file type.
- `papaparse` is removed from `package.json`.
- No console errors on file selection.

---

### Card F1.2 — Segmented control component

**Who:** J2
**Label:** `frontend`, `sprint-1`, `profiles`
**Depends on:** Nothing

Build a reusable 3-segment button group:

```tsx
<SegmentedControl
  options={[
    { value: "high_privacy", label: "High Privacy", description: "Strongest protection" },
    { value: "balanced", label: "Balanced", description: "Moderate" },
    { value: "high_utility", label: "High Utility", description: "Maximum utility" },
  ]}
  value={selected}
  onChange={setSelected}
/>
```

- Active segment has filled background, inactive segments are outlined
- Animate transition between segments
- Support optional description tooltip on hover

**Accept:**
- Component renders 3 labeled segments.
- `onChange` fires with the selected value.
- Keyboard accessible (arrow keys to switch, Enter to confirm).

---

### Card F1.3 — Download format dropdown component

**Who:** J3
**Label:** `frontend`, `sprint-1`, `format`
**Depends on:** Nothing

Build a dropdown button component for download:

```tsx
<FormatDownloadButton
  datasetId={id}
  defaultFormat="csv"
  availableFormats={["csv", "xlsx", "json", "parquet", "sqlite"]}
/>
```

- Dropdown opens on click showing format options with file extensions
- Default option shown on the button face ("Download CSV ▼")
- Selecting a format triggers download via `/api/datasets/{id}/download?format=X`
- Format labels: CSV (.csv), Excel (.xlsx), JSON (.json), Parquet (.parquet), SQLite (.sqlite)

**Accept:**
- Dropdown opens, user picks format, download starts.
- Button face updates to "Download Excel ▼" etc. after selection.
- Handles loading/error states.

---

### Card F1.4 — API contract spec (joint with TL)

**Who:** Exp dev + TL
**Label:** `frontend`, `sprint-1`
**Depends on:** Nothing

Define the exact request/response shapes for all new endpoints the frontend needs:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/api/v1/datasets/{id}/upload` | POST | Upload any format, get schema back |
| `/api/v1/datasets/{id}/download?format=` | GET | Download in any format |
| `/api/v1/profiles` | GET | List profiles (built-in + user's) |
| `/api/v1/profiles/{id}` | GET | Get single profile |
| `/api/v1/profiles` | POST | Create profile (admin or user) |
| `/api/v1/profiles/{id}` | PUT | Update profile |
| `/api/v1/profiles/{id}` | DELETE | Delete profile |
| `/api/v1/profiles/builtin` | GET | List only built-in profiles |
| `/api/v1/profiles/levels` | GET | Get slider level definitions |
| `/api/v1/datasets/{id}/recommend` | POST | Get recommendations for selected columns |
| `/api/v1/datasets/{id}/anonymize-with-profile` | POST | Submit anonymization with profile |
| `/api/v1/profiles/expert` | POST | Create expert profile |

Write as a TypeScript types file (`src/models/api/contracts.ts`) with all request/response types. Both teams commit to this contract.

**Accept:**
- `contracts.ts` is committed and reviewed by TL.
- Backend TL confirms all shapes are implementable.

---

### Card F1.5 — E2E test fixtures for multi-format

**Who:** J3
**Label:** `frontend`, `sprint-1`
**Depends on:** Nothing

Create test fixtures in `e2e/fixtures/`:

- `sample.csv`, `sample.xlsx`, `sample.json`, `sample.parquet` (small, ~10 rows)
- Mock API handlers (MSW or Playwright route interception) for:
  - `POST /datasets/{id}/upload` → returns schema for each format
  - `GET /datasets/{id}/download?format=x` → returns the fixture file
- Setup Playwright test that uploads each format and verifies the schema display

**Accept:**
- Mock API returns realistic schema for each format.
- Playwright test: upload Excel → column table shows correct column names and types.

---

## Sprint 2 — Upload + Column Table (Aug 10 – Aug 21)

Backend state: Sprint 2 (pipeline rewrite, two-phase split, upload endpoint).

### Card F2.1 — Wire upload to `POST /datasets/{id}/upload`

**Who:** J1
**Label:** `frontend`, `sprint-2`, `format`
**Depends on:** Card F1.1 (component), Card F1.4 (contract), Card 2.2 (backend upload endpoint)

Replace `AnonymizationForm`'s file handling:

- On file select → POST `/datasets/{id}/upload` with FormData
- Show progress: "Uploading..." → "Processing..." → schema returned
- On success: populate column table from response `{columns, dtypes, null_counts, file_size_mb}`
- On error: show error message, allow retry
- Store uploaded state so re-visiting the page shows existing schema (read from `UPLOADED` status)

**Accept:**
- Upload CSV → columns appear in table.
- Upload Excel → columns appear in table.
- Error on invalid file shows actionable message.
- Loading state visible during upload + processing.

---

### Card F2.2 — Column selection table with inline badges

**Who:** Exp dev
**Label:** `frontend`, `sprint-2`, `profiles`
**Depends on:** Card F2.1 (schema available)

Replace the current `ColumnsSelector` (grid of checkboxes) with a proper table:

| ☐ | Column Name | Type | Values | Recommendation |
|---|---|---|---|---|
| ☑ | email | string | 42 unique | — |
| ☐ | age | numeric | 18–65 | — |
| ☐ | salary | numeric | 0–250k | — |

**Features:**
- Checkbox column for selection (select all / deselect all at top)
- Column name + dtype + null count from schema
- Sample value range (min–max for numeric, unique count for categorical)
- Recommendation column (empty for now, wired in Sprint 6)
- Loading skeleton while schema is being fetched
- Empty state: "Upload a file to see columns"

**Accept:**
- Table renders with correct column metadata.
- Select all / deselect all works.
- Individual checkboxes toggle correctly.
- Loading and empty states render.

---

### Card F2.3 — Expert mode section (preserved from current form)

**Who:** J2
**Label:** `frontend`, `sprint-2`
**Depends on:** Card F1.4 (contract)

Extract the existing `AlgorithmSelector` + `ParametersSection` components into an "Expert mode" panel:

- Collapsible section below the column table
- Label: "Expert mode — manually configure each column"
- Toggle between Guided (profile slider) and Expert modes
- Expert mode: select algorithm per column (existing radio button pattern, adapted for per-column assignment)
- Expert mode submits via existing `/anonymization/submit` endpoint for backward compat

**Accept:**
- Guided/Expert toggle switches the UI below column table.
- Expert mode works identically to current anonymization form.
- State resets when toggle changes.

---

### Card F2.4 — Wire download button to live endpoint

**Who:** J3
**Label:** `frontend`, `sprint-2`, `format`
**Depends on:** Card F1.3 (component), Card 2.3 (backend download endpoint)

Connect `FormatDownloadButton` to real API:

- `GET /datasets/{id}/download?format=csv` etc.
- Read `original_format` from `DatasetGetResponse` → use as default
- On format change → re-download with new format
- Loading spinner during download
- Error toast if download fails

**Accept:**
- Download CSV works against real backend.
- Download Excel produces valid file.
- Default format matches `original_format`.

---

## Sprint 3 — Dataset Detail + Platform Polish (Aug 24 – Sep 4)

Backend state: Sprint 3 (Excel, JSON, Parquet formats, format detection).

### Card F3.1 — Dataset detail: show original format

**Who:** J2
**Label:** `frontend`, `sprint-3`, `format`
**Depends on:** Card 3.4 (backend format detection)

Update `DatasetSidebar` and `DatasetView`:

- Show `original_format` as a badge next to the dataset title
- Format icon per type (CSV, Excel, JSON, Parquet, SQLite — use Lucide icons)
- `DatasetStatusBadge`: add `UPLOADED` status (new from backend Card 2.2) with appropriate color
- Download button uses `original_format` as default

**Accept:**
- Dataset detail shows format badge.
- UPLOADED status renders correctly.
- Download button defaults to original format.

---

### Card F3.2 — Upload endpoint error handling polish

**Who:** J1
**Label:** `frontend`, `sprint-3`, `format`
**Depends on:** Card F2.1

Handle all upload error states:

- Unsupported format (backend returns 400 with "not yet supported") → show format-specific message
- File too large → "File exceeds X MB limit — please reduce size"
- Malformed file → "This file appears to be corrupt — please check and try again"
- Network error → "Connection lost — retry"
- Timeout → "Processing is taking longer than expected — we'll notify you when ready" (poll active-task)

**Accept:**
- Each error type has a distinct, actionable message.
- Polling starts automatically on timeout.

---

### Card F3.3 — Format-aware file input

**Who:** J3
**Label:** `frontend`, `sprint-3`, `format`
**Depends on:** Card F1.1

Enhance the file upload component:

- Show allowed formats as friendly chips below the upload area
- On file select: validate extension client-side (fast feedback before upload)
- Drag-and-drop zone for file upload
- Preview icon based on detected format (spreadsheet icon for Excel, code icon for JSON, etc.)

**Accept:**
- Drag-and-drop works.
- Invalid extension shows warning before upload starts.
- Format icon updates after file selection.

---

### Card F3.4 — E2E: upload + download round-trip per format

**Who:** J3
**Label:** `frontend`, `sprint-3`, `e2e`
**Depends on:** Card F2.1, F2.4

Playwright test for each format:

1. Upload `sample.xlsx` → verify columns displayed
2. Download as CSV → verify file received
3. Download as Excel → verify file received
4. Upload `sample.json` → verify columns displayed
5. Download as Parquet → verify file received

Use mock API for now, switch to real API when backend is ready.

**Accept:**
- All format round-trips pass in CI.
- Test matrix mirrors backend round-trip matrix (Card 4.2).

---

## Sprint 4 — Profile Management (Sep 7 – Sep 18)

Backend state: Sprint 4 (SQLite, round-trip matrix, profile model + CRUD).

### Card F4.1 — Profile list page

**Who:** J1
**Label:** `frontend`, `sprint-4`, `profiles`
**Depends on:** Card 4.4 (backend profiles CRUD)

New page: `/profiles`

- Card list: each card shows name, level badge, "Built-in" or "Private" tag
- Filter: All / Built-in / My profiles
- Empty state: "No profiles yet" + link to create
- Click card → navigate to profile detail/edit
- Admin sees "Create system profile" button

**Accept:**
- Profile list loads from `/api/v1/profiles`.
- Filters work.
- Admin can create system profiles.
- Navigation to detail works.

---

### Card F4.2 — Profile detail / edit page

**Who:** J2
**Label:** `frontend`, `sprint-4`, `profiles`
**Depends on:** Card F4.1

Page: `/profiles/{id}`

- View mode: name, level badge, strategy params displayed as a table (strategy → params)
- Edit mode (owner or admin): editable name, level selector, per-strategy param inputs
- Delete button (with confirmation modal, blocked for built-in)
- "Duplicate" button → creates private copy

**Accept:**
- View mode shows profile details correctly.
- Edit mode saves changes via PUT.
- Delete works (except built-in).
- Duplicate creates private copy.

---

### Card F4.3 — Admin profile management

**Who:** J3
**Label:** `frontend`, `sprint-4`, `profiles`
**Depends on:** Card F4.1

Admin-only features:

- "System" badge on built-in profiles in the list
- Admin can edit any profile (including built-in — for parameter tuning)
- Admin cannot delete built-in profiles (button disabled with tooltip)
- Admin can create system profiles (POST with `is_builtin: true`)

**Accept:**
- Admin CRUD works for all profiles.
- Built-in protection is enforced in UI.

---

### Card F4.4 — Profile type definitions + mocks

**Who:** Exp dev
**Label:** `frontend`, `sprint-4`, `profiles`
**Depends on:** Card F1.4 (contract)

Implement TypeScript types and mock data:

```typescript
// src/models/privacy-profile.ts
interface PrivacyProfile {
  id: number;
  name: string;
  level: "high_privacy" | "balanced" | "high_utility";
  strategy_params: Record<string, Record<string, number>>;
  is_builtin: boolean;
  owner_id: number | null;
  is_active: boolean;
}

interface ProfileLevel {
  level: string;
  label: string;
  description: string;
  strategy_params: Record<string, Record<string, number>>;
}

interface ColumnRecommendation {
  column: string;
  suggested_strategy: string | null;
  confidence: "high" | "medium" | "low" | null;
  params: Record<string, number> | null;
  reason?: string;
}
```

Wire MSW handlers for all profile endpoints so UI development can proceed before backend is ready.

**Accept:**
- Types match the contract.
- MSW mocks return realistic data.
- All profile pages render with mock data.

---

## Sprint 5 — Guided Flow: Slider + Level Selection (Sep 21 – Oct 2)

Backend state: Sprint 5 (SQLite polish, level definitions, heuristic engine).

### Card F5.1 — Profile level selector in anonymization flow

**Who:** J1
**Label:** `frontend`, `sprint-5`, `profiles`
**Depends on:** Card F1.2 (segmented control), Card F2.2 (column table), Card 5.3 (backend levels)

Integrate `SegmentedControl` into the anonymization page:

- Position: above the column table
- Fetches levels from `GET /profiles/levels`
- Default selection: "Balanced"
- On level change: re-fetch recommendations for selected columns
- Disabled state: when no columns are selected
- Loading state: spinner while recommendations update

**Accept:**
- Level selector renders above column table.
- Changing level triggers recommendation refresh.
- Disabled when no columns selected.

---

### Card F5.2 — Guided mode layout

**Who:** Exp dev
**Label:** `frontend`, `sprint-5`, `profiles`
**Depends on:** Card F2.2, F2.3, F5.1

Build the full guided mode layout:

```
┌─────────────────────────────────────────┐
│ [Upload file area]                      │
├─────────────────────────────────────────┤
│ [High Privacy] [Balanced] [High Utility]│  ← SegmentedControl
├────┬────────────────────────────────────┤
│ ☑  │ Column    │ Type    │ Strategy     │  ← Column table
│ ☑  │ email     │ string  │ struct_aware │
│ ☐  │ age       │ numeric │ k_anonymity  │
│ ☑  │ unknown   │ string  │ ⚠ Needs asgn│  ← Unmatched
├────┴────────────────────────────────────┤
│ [Guided ○] [Expert ○]                   │  ← Toggle
│                                         │
│ (Expert panel collapse by default)      │
├─────────────────────────────────────────┤
│ [Submit Anonymization]                  │
└─────────────────────────────────────────┘
```

**Accept:**
- Layout renders at all states (empty, loading, columns loaded, submitted).
- Toggle switches between guided and expert modes.
- Responsive: table scrolls horizontally on narrow screens.

---

### Card F5.3 — Expert profile creation UI

**Who:** J2
**Label:** `frontend`, `sprint-5`, `profiles`
**Depends on:** Card F4.2, Card 6.4 (backend expert API)

Add "Save as Expert Profile" flow:

- After configuring in expert mode, user clicks "Save as profile"
- Modal: name the profile, confirm
- POST `/profiles/expert` with current config
- Profile appears in profile list
- Can be re-applied to other datasets

**Accept:**
- Save modal works.
- Profile appears in list after creation.
- Applying a saved expert profile loads its config into expert mode.

---

### Card F5.4 — State management for guided flow

**Who:** J3
**Label:** `frontend`, `sprint-5`, `profiles`
**Depends on:** Card F5.2

Manage the complex state of the guided flow:

- Use `useReducer` or a custom hook `useGuidedAnonymization`
- State shape: `{ file, schema, selectedColumns, level, recommendations, overrides, mode }`
- Actions: UPLOAD_FILE, SCHEMA_LOADED, TOGGLE_COLUMN, SET_LEVEL, SET_RECOMMENDATIONS, OVERRIDE_COLUMN, SET_MODE
- Reset state when navigating away or changing datasets
- Persist draft state? (decision: don't — YAGNI, user re-uploads if they leave)

**Accept:**
- State transitions are predictable.
- No stale state between dataset navigations.
- All UI components read from the same state object.

---

## Sprint 6 — Recommendations + Override (Oct 5 – Oct 16)

Backend state: Sprint 6 (recommendation API, review step, expert mode API).

### Card F6.1 — Wire recommendation API

**Who:** J1
**Label:** `frontend`, `sprint-6`, `profiles`
**Depends on:** Card F5.4 (state), Card 6.1 (backend recommend endpoint)

On column selection or level change:

1. `POST /datasets/{id}/recommend` with `{columns, profile_id}`
2. Response populates the recommendation column in the table
3. Matched columns show: badge with strategy name + key param (e.g. "structure_aware · p=0.6")
4. Unmatched columns show: "⚠ Needs assignment" in red

**Accept:**
- Recommendations appear after column selection.
- Changing level re-fetches and updates badges.
- Loading state while fetching.

---

### Card F6.2 — Inline column override panel

**Who:** Exp dev
**Label:** `frontend`, `sprint-6`, `profiles`
**Depends on:** Card F6.1

Click a column row to expand an inline override panel:

```
│ ☑ │ salary │ numeric │ DP · ε=1.0      │ ▼  ← clicked, panel opens below
│   │ ┌──────────────────────────────────┐ │
│   │ │ Strategy: [differential_privacy▼]│ │
│   │ │ Epsilon:  [1.0              ]    │ │
│   │ │ [Reset to recommendation]        │ │
│   │ └──────────────────────────────────┘ │
```

- Strategy dropdown: all available strategies
- Parameters: dynamic based on selected strategy (reuse `ParametersSection` logic)
- "Reset to recommendation" button reverts to the heuristic suggestion
- Overrides stored in state, sent with `overrides` field on submit

**Accept:**
- Click row → panel expands.
- Change strategy → params update.
- Reset button reverts to recommendation.
- Overrides captured in submit payload.

---

### Card F6.3 — Block-on-unmatched UX

**Who:** J2
**Label:** `frontend`, `sprint-6`, `profiles`
**Depends on:** Card F6.1

When any selected column has `suggested_strategy: null`:

- Submit button is disabled
- Red banner above column table: "2 columns need a strategy assigned before anonymizing"
- Unmatched columns highlighted in the table with a red border
- Clicking an unmatched column auto-expands the override panel
- User MUST assign a strategy or deselect the column to proceed

**Accept:**
- Submit blocked until all selected columns have a strategy.
- Banner shows count of unmatched columns.
- Highlighted columns are visually distinct.

---

### Card F6.4 — Column table: add strategy filter + batch actions

**Who:** J3
**Label:** `frontend`, `sprint-6`, `profiles`
**Depends on:** Card F6.1

Quality-of-life features for datasets with many columns:

- Filter bar above table: "All | Matched | Unmatched | Email | ID | Numeric"
- "Apply recommendation to all matched" button — accepts all heuristic suggestions at once
- "Deselect unmatched" button — unchecks all columns without a recommendation
- Column count summary: "12 columns · 10 matched · 2 need assignment"

**Accept:**
- Filter toggles work.
- Batch apply/deselect work.
- Summary line updates in real-time.

---

## Sprint 7 — Submit + Task Flow (Oct 19 – Oct 30)

Backend state: Sprint 7 (profile integration, block-on-unmatched, user profiles, audit).

### Card F7.1 — Submit anonymization with profile

**Who:** J1
**Label:** `frontend`, `sprint-7`, `profiles`
**Depends on:** Card F6.2, Card 7.1 (backend integration)

Wire the submit button:

- `POST /datasets/{id}/anonymize-with-profile`
- Payload: `{columns, profile_id, overrides}`
- On success: show `TaskProgress` component with the returned `task_id`
- On blocked (unmatched columns): show error from backend as fallback (frontend should already catch this)
- Transition: submit button → task progress bar → completion redirect

**Accept:**
- Submit sends correct payload.
- Task progress shows and updates.
- Redirect on completion.

---

### Card F7.2 — Task progress for two-phase flow

**Who:** J2
**Label:** `frontend`, `sprint-7`, `profiles`
**Depends on:** Card F7.1

Extend `TaskProgress` to handle the two-phase flow:

- Phase 1: "Processing file..." (backend `process_dataset_task`)
- Phase 2: "Anonymizing..." (backend `anonymize_and_persist_task`)
- Progress percentage from `meta_data.progress`
- Stage label from `meta_data.stage`
- Polling interval: 2 seconds
- On `PROCESSED`: redirect to dataset detail
- On `FAILURE`: show error with retry button

**Accept:**
- Two distinct progress phases visible.
- Percentage updates smoothly.
- Error state with retry.

---

### Card F7.3 — Expert mode submit path

**Who:** J3
**Label:** `frontend`, `sprint-7`
**Depends on:** Card F2.3, F7.1

Ensure the expert mode toggle path still works:

- Expert mode uses existing `/anonymization/submit` endpoint
- File is already uploaded (dataset in UPLOADED status) — no file re-upload needed
- Expert mode sets per-column algorithm + params manually
- Both modes share the same `TaskProgress` component on submit

**Accept:**
- Expert mode submits correctly.
- No file re-upload required.
- Task progress works for both modes.

---

### Card F7.4 — Dataset detail: show anonymization history

**Who:** J1
**Label:** `frontend`, `sprint-7`
**Depends on:** Card 7.4 (backend audit snapshot)

Add an "Anonymization History" section to the dataset detail page:

- List of past anonymization runs (from audit log or task history)
- Each entry: date, profile used, strategies applied per column
- Expandable to view the full config snapshot
- "View certificate" link if a certificate was generated

**Accept:**
- History list renders from API.
- Snapshot expands to show full config.
- Certificate link works.

---

## Sprint 8 — Edge Cases + Hardening (Nov 2 – Nov 13)

Backend state: Sprint 8 (permissions, edge cases, performance, docs).

### Card F8.1 — Edge case: empty recommendations

**Who:** J1
**Label:** `frontend`, `sprint-8`, `profiles`
**Depends on:** Card F6.2

Handle edge cases in the recommendation flow:

- All columns unmatched → show banner: "No columns matched our recommendation patterns. Switch to Expert mode to configure manually."
- No columns selected → segmented control disabled, empty table state
- File upload fails mid-processing → show retry button, don't lose the file
- User switches dataset mid-flow → confirm dialog "Discard current configuration?"

**Accept:**
- All edge cases handled without blank screens or console errors.
- Confirm dialog on navigation away.

---

### Card F8.2 — Edge case: level switch with overrides

**Who:** J2
**Label:** `frontend`, `sprint-8`, `profiles`
**Depends on:** Card F6.1, F6.2

When user has manual overrides and switches the privacy level:

- Warning toast: "Changing privacy level will reset manual overrides. Continue?"
- On confirm: reset all overrides, re-apply recommendations for new level
- On cancel: keep current level, preserve overrides
- Overrides that match the new recommendation (same strategy + params) are NOT treated as overrides — they blend in

**Accept:**
- Warning dialog appears if overrides exist.
- Confirm resets, cancel preserves.
- Matching configs don't count as overrides.

---

### Card F8.3 — Accessibility pass

**Who:** J3
**Label:** `frontend`, `sprint-8`, `a11y`
**Depends on:** Card F5.2 (layout complete)

- Segmented control: keyboard navigable, ARIA role="radiogroup"
- Column table: checkboxes have labels, keyboard selectable
- Recommendations: color is not the only indicator (add text labels alongside badges)
- Inline override panel: focus trap, Esc to close
- Submit button: focus management after task progress appears
- Download dropdown: keyboard open/close, ARIA menu role
- `aria-live` regions for dynamic content updates (recommendations loading, task progress)

**Accept:**
- Tab through entire flow without mouse.
- Screen reader announces recommendation updates.
- Color contrast passes WCAG AA.

---

### Card F8.4 — Responsive + mobile pass

**Who:** J3
**Label:** `frontend`, `sprint-8`
**Depends on:** Card F5.2

- Column table: horizontal scroll on narrow screens
- Segmented control: stacks vertically on mobile
- Upload area: full-width on mobile
- Inline override panel: full-width on mobile, fixed position at bottom
- Profile list: single column on mobile
- Download button: full-width on mobile

**Accept:**
- All pages usable at 375px width.
- No horizontal overflow.
- Touch targets ≥ 44px.

---

## Sprint 9 — Integration + Buffer (Nov 16 – Nov 27)

### Card F9.1 — End-to-end integration test with real backend

**Who:** Exp dev + J1
**Label:** `frontend`, `sprint-9`, `e2e`
**Depends on:** Card 9.1 (backend integration test)

Playwright test against real backend:

1. Upload Excel → verify columns → select columns → pick High Privacy → submit → verify task completes → download as CSV → verify anonymized
2. Upload CSV → select columns → switch to Expert → configure manually → submit → verify
3. Upload JSON → select columns → Balanced → override one column → submit → verify override applied
4. Create expert profile → apply to new dataset → verify params match

**Accept:**
- All 4 scenarios pass against real backend.
- Run as part of CI (backend + frontend services together).

---

### Card F9.2 — Loading, empty, and error states audit

**Who:** J2
**Label:** `frontend`, `sprint-9`
**Depends on:** All preceding cards

Audit every component for its states:

- Loading: skeleton or spinner
- Empty: "No X yet" with illustration and CTA
- Error: actionable message + retry button
- Success: confirmation state

Check each component:
- Upload: loading, error (invalid file), success (schema returned)
- Column table: loading, empty (no file), populated
- Recommendations: loading, empty (none matched), error
- Submit: ready, submitting, success, failure
- Download: ready, downloading, error
- Profile list: loading, empty, populated

**Accept:**
- Every state has a designed, implemented view.
- No raw "Error: undefined" messages.

---

### Card F9.3 — Bug buffer

**Who:** All
**Label:** `frontend`, `sprint-9`
**Depends on:** Card F9.1

Fix bugs from integration testing. No new features.

**Accept:**
- Bug list empty.
- TL signs off on both initiatives.

---

## Summary timing

| Sprint | Dates | Backend milestone | Frontend focus |
|--------|-------|-------------------|----------------|
| 1 | Jul 27–Aug 7 | Interfaces + migration | Components + API contracts |
| 2 | Aug 10–21 | Pipeline rewrite + upload endpoint | Upload wire-up + column table + expert mode toggle |
| 3 | Aug 24–Sep 4 | Excel, JSON, Parquet | Format detail + download + E2E |
| 4 | Sep 7–18 | SQLite + profile CRUD | Profile management pages |
| 5 | Sep 21–Oct 2 | Profile engine + levels | Guided flow layout + state management |
| 6 | Oct 5–16 | Recommendations + review | Recommendations + override + block-unmatched |
| 7 | Oct 19–30 | Integration + audit | Submit + task progress + history |
| 8 | Nov 2–13 | Hardening | Edge cases + a11y + responsive |
| 9 | Nov 16–27 | Integration + buffer | Integration + polish + buffer |

Total: **27 cards** across 9 sprints.
