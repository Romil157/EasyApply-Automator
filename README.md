# EasyApply Automator

Engineering documentation for EasyApply Automator: a Python-based automation framework for LinkedIn Easy Apply applications with deterministic form resolution, multi-tier QA resolution, centralized submission verification, remote selector hot-swapping, self-healing DOM diagnostics, multi-candidate profile isolation, and pluggable ATS adapters.

---

## 1. Project Purpose & Scope

EasyApply Automator is designed to automate the discovery and submission flow for job postings offering LinkedIn Easy Apply. The system prioritizes deterministic rule matching, idempotent DOM interactions, strict validation gates, humanized session pacing, and real-time self-healing to provide predictable, inspectable automation.

### Current Implementation Status

| Capability | Status | Description |
| :--- | :--- | :--- |
| Job Search & Pre-Filtering | [Implemented] [Tested] | Scrapes job cards across search pagination, skips blacklisted titles and low-relevance postings before full page load. |
| Pluggable External ATS Engine | [Implemented] [Tested] | Extensible adapters for Greenhouse and Lever external redirects with contact autofill, resume upload, screening QA, and invariant checks. |
| Remote Locators Hot-Swapping | [Implemented] [Tested] | Syncs element selectors from remote manifest URLs with schema validation, atomic caching, and offline fallback. |
| Self-Healing DOM Engine | [Implemented] [Tested] | Automatically diagnoses failed action buttons (`submit`, `next`, `review`, `follow`), evaluates heuristic & LLM candidates, and hot-fixes locators at runtime. |
| SDUI & Modal Flow Engine | [Implemented] [Tested] | State machine supporting both standard modals and Server-Driven UI (SDUI) `/apply/?openSDUIApplyFlow=true` routes. |
| Multi-Tier QA Pipeline | [Implemented] [Tested] | 5-stage cascade: deterministic YAML regex rules, dynamic skill years, recruitment heuristics, LLM fallback, and default values. |
| Follow Company State Controller | [Implemented] [Tested] | Idempotent state-setting controller ensuring `follow_company == False` before submission across both SDUI custom components and legacy checkboxes. |
| Centralized Submission Gate | [Implemented] [Tested] | Pre-submission validator verifying 5 critical invariants before triggering submission. |
| Human Simulation Pacing | [Implemented] [Tested] | Randomized pauses, typing variance jitter, and cubic Bezier mouse trajectories. |
| Adaptive Circuit Breaker | [Implemented] [Tested] | Escalating cooldowns (60s to 300s) triggered after 3 consecutive submission failures. |
| Zero-Friction Resume Onboarding | [Implemented] [Tested] | Ingests PDF/DOCX/TXT/MD resumes, auto-extracts profile data, updates `resume.md`, merges `questions_answers.yaml`, and configures `.env` via UI wizard (`/onboarding`). |
| Multi-Session Profile Switching | [Implemented] [Tested] | Full candidate profile isolation under `.profiles/<profile_id>/` with independent configs, rules, resumes, and cookies. |
| SQLite WAL Relational Dual-Writing | [Implemented] [Tested] | Transactional SQLite storage (`results/automator.db` in WAL mode) dual-written alongside flat JSON/CSV records. |
| Observability & Snapshots | [Implemented] [Tested] | Append-only structured JSONL telemetry (`logs/events.jsonl`) and HTML/DOM debug snapshots upon stalls or failures. |
| Headless Execution with Session Cookies | [Implemented] [Tested] | Cookie serialization (`.auth/linkedin_cookies.json`) allowing persistent sessions without repeated manual authentication. |
| Automated Captcha Solving | [Planned] | Not supported. Manual user intervention is required for CAPTCHA challenges or security checkpoints. |

---

## 2. System Architecture

The codebase follows Clean Architecture principles, decoupling domain abstractions, application orchestration, browser infrastructure, and presentation services.

```text
+-----------------------------------------------------------------------------------------+
|                                EasyApply Automator Core                                 |
+----------------------------+----------------------------+-------------------------------+
|     Application Layer      |       Services Layer       |     Infrastructure Layer      |
|  +----------------------+  |  +----------------------+  |  +-------------------------+  |
|  | Orchestrator /       |  |  | ApplyFlowService     |  |  | Undetected ChromeDriver |  |
|  | SearchLoopMixin      |--|  | SubmitFlowMixin      |--|  | Browser Driver Factory  |  |
|  +----------------------+  |  | FormFillerMixin      |  +-------------------------+  |
|             |              |  +----------------------+               |               |
|  +----------------------+  |             |              +-------------------------+  |
|  | Web Dashboard        |  |  +----------------------+  | Human Simulation:       |  |
|  | Flask Control Center |  |  | QuestionService      |  | Bezier Curves, Jitter,  |  |
|  +----------------------+  |  | DiagnosticsService   |  | Adaptive Circuit Breaker|  |
|                            |  | SelfHealingEngine    |  +-------------------------+  |
|                            |  | ATS Adapters         |  +-------------------------+  |
|                            |  +----------------------+  | SQLite WAL Repository   |  |
|                            |                            | Candidate Profile Mgr   |  |
|                            |                            +-------------------------+  |
+-------------+--------------+-------------+--------------+---------------+---------------+
              |                            |                              |
    +-------------------+        +--------------------+        +---------------------+
    | questions_answers |        | Universal LLM API  |        | Atomic JSONL Logs & |
    | Local YAML Engine |        | Groq/Gemini/Claude |        | HTML Failure Dumps  |
    +-------------------+        +--------------------+        +---------------------+
```

### Layer Responsibilities

1. **Application Layer (`easy_apply_automator/app/`)**:
   * `LinkedInEasyApplyOrchestrator`: Coordinates session lifecycle, search loops, rate limiting, and debug traces.
   * `SearchLoopMixin`: Handles pagination, search filter query generation, and job card iteration.
   * `runner.py`: CLI entry point parsing command-line parameters (`--profile`) and orchestrating shutdown signals.
2. **Domain Layer (`easy_apply_automator/domain/`)**:
   * `models.py`: Strongly typed dataclasses (`AppConfig`, `RuntimeConfig`, `SessionMetrics`, `JobMetadata`).
3. **Services Layer (`easy_apply_automator/services/`)**:
   * `ApplyFlowService`: Composes form interaction and submission workflows via `FormFillerMixin` and `SubmitFlowMixin`.
   * `SelfHealingEngine`: Real-time heuristic and LLM repair for failed action selectors.
   * `QuestionService`: Form field extraction, question cleansing, numeric coercion, and typeahead handling.
   * `DiagnosticsService`: DOM stall diagnostics, metadata parsing, selector verification, and self-healing.
   * `ResumeIngestionService`: Pure-Python resume ingestion (PDF/DOCX/TXT/MD), candidate data extraction, and safe YAML merging.
   * `ats/`: Pluggable adapters (`GreenhouseAdapter`, `LeverAdapter`, `ATSRegistry`) for external redirects.
4. **Configuration Layer (`easy_apply_automator/config/`)**:
   * `LocatorRegistryService`: Manifest loading, remote URL synchronization, schema validation, and runtime hot-swapping.
   * `loader.py`: Hierarchical config parsing across environment variables, YAML defaults, and CLI overrides.
5. **Infrastructure Layer (`easy_apply_automator/infra/`)**:
   * `ProfileManager`: Isolated workspace management under `.profiles/<profile_id>/`.
   * `SQLiteRepository`: High-concurrency relational data store in WAL mode (`results/automator.db`).
   * Browser automation via Selenium and `undetected-chromedriver`.
   * Human simulation: randomized micro-pauses, typing cadence jitter, and Bezier mouse movement.
   * `AdaptiveCircuitBreaker`: Failure burst detection and progressive cooldown timers.
6. **Observability Layer (`easy_apply_automator/observability/`)**:
   * Structured logging, atomic JSONL event emission, and HTML debug snapshots.

---

## 3. Repository Layout

```text
EasyApply-Automator/
├── config.yaml                    # Search criteria, locations, filters, and pacing limits
├── locators.yaml                  # Decoupled Page Object Model selectors for LinkedIn DOM
├── questions_answers.yaml         # Deterministic regex rules and skill experience profile
├── resume.md                      # Candidate resume in Markdown format (context for LLM fallback)
├── dashboard.py                   # Control Center Web Dashboard launcher
├── easy_apply_bot.py              # CLI entry point to launch automation
├── run.bat                        # Windows interactive launcher
├── run.sh                         # Linux / macOS interactive launcher
├── pyproject.toml                 # Project metadata, dependencies, ruff, mypy, and pytest config
├── requirements.txt               # Pinned runtime dependencies
├── easy_apply_automator/
│   ├── app/                       # Runner, Orchestrator, Search Loop engine
│   ├── config/                    # YAML loaders, schema, and locator_sync.py
│   ├── dashboard/                 # Flask backend, onboarding wizard, and dashboard UI
│   ├── domain/                    # Domain dataclasses and models
│   ├── infra/                     # Browser factory, profile_manager, sqlite_repository
│   ├── observability/             # Structured JSONL logging and run summaries
│   ├── qa/                        # AutoAnswer engine, RelevanceScorer, LLM client
│   └── services/                  # Form filling, submit flow, self_healing, onboarding, ats/
├── debug/                         # HTML and JSON trace snapshots for inspected jobs
├── logs/                          # Daily application run logs and events.jsonl
├── results/                       # Dated JSON results of processed, applied, and skipped jobs
└── tests/                         # Automated unit and integration test suite (437 tests)
```

---

## 4. End-to-End Workflow & State Machine

```mermaid
flowchart TD
    Start[Load Search Results Page] --> Extract[Extract Job Cards from DOM]
    Extract --> Blacklist{Title Blacklisted?}
    Blacklist -- Yes --> Skip1[Skip Card: No Page Load]
    Blacklist -- No --> Relevance{Relevance Score >= 0.15?}
    Relevance -- No --> Skip2[Skip Card: Low Relevance]
    Relevance -- Yes --> OpenJob[Navigate to Job Posting]
    
    OpenJob --> ATSCheck{External ATS Redirect?\ne.g. Greenhouse, Lever}
    ATSCheck -- Yes & ATS Enabled --> ATSAdapter[Execute Pluggable ATS Adapter]
    ATSCheck -- Yes & ATS Disabled --> Skip3[Abort Flow: External ATS]
    ATSCheck -- No --> ClickApply[Click Easy Apply Button]
    
    ClickApply --> ModalCheck{Modal or SDUI Detected?}
    ModalCheck -- No --> DirectRoute[Attempt Direct SDUI Route Fallback]
    DirectRoute -- Failed --> StallExit[Record Stall & Abort Job]
    ModalCheck -- Yes --> StepLoop[Enter Form Step Loop]
    DirectRoute -- Ready --> StepLoop
    
    StepLoop --> StepDetect[Detect Step State: next / review / submit / done]
    StepDetect --> FormFill[Fill Form Fields, Selects, Radios, Comboboxes]
    FormFill --> ActionCheck{Action Resolved?}
    ActionCheck -- No --> HealAction[Self-Healing Engine: Repair Selector]
    HealAction -- Healed --> ClickNext
    ActionCheck -- "next / review" --> ClickNext[Click Next / Review Button]
    ClickNext --> StepLoop
    
    ActionCheck -- "submit" --> Gate[Centralized Submission Gate]
    Gate --> InvFollow{follow_company == False?}
    InvFollow -- No / Error --> BlockSubmit[Block Submission & Record Violation]
    InvFollow -- Yes --> InvFields{Required Fields Complete?}
    InvFields -- No --> BlockSubmit
    InvFields -- Yes --> InvErrors{Zero Active Errors?}
    InvErrors -- No --> BlockSubmit
    InvErrors -- Yes --> ClickSubmit[Click Submit Application Button]
    
    ClickSubmit --> VerifyConfirm{Submission Confirmed?}
    VerifyConfirm -- Yes --> RecordResult[Atomically Append to results.json & SQLite]
    VerifyConfirm -- No --> StallCheck[Log Submit Stall & Dump Diagnostics]
```

---

## 5. Centralized Submission Gate & Follow Company Checkbox Controller

### Problem Addressed
On the final application review step, LinkedIn presents an opt-out checkbox:
`Follow <Company> to stay up to date with their page` (e.g. "Follow The Information Company (TIC) to stay up to date with their page").
In modern LinkedIn Server-Driven UI (SDUI), this element is rendered as a custom component (`div[role='checkbox']` with dynamic input ID `_r_10_`) rather than the legacy static ID `follow-company-checkbox`.

### State-Setting Controller Implementation
Located in `easy_apply_automator/services/_form_filler.py` as `set_follow_company_state(desired_state=False, require_present=True)`:
1. **Multi-Strategy Locators**: Resolves `div[role='checkbox'][aria-label*='Follow ' i]`, text-anchored containers matching `follow .* to stay up to date`, and legacy IDs.
2. **Dual-Signal Inspection**: Evaluates both `aria-checked` on the semantic control and `.is_selected()` on the associated `<input type='checkbox'>`.
3. **Idempotence**: If the checkbox is already in the desired state (`False`), no click is performed.
4. **Controlled Transition**: If checked, clicks the accessible control (`label` or `div[role='checkbox']`), re-inspects state, and retries once using the alternate associated control if needed.
5. **Strict Verification**: If the state cannot be verified or remains checked, returns a structured error. Repeated calls never toggle the checkbox back on.

### Centralized Submission Invariants
Located in `easy_apply_automator/services/_submit_flow.py` as `validate_final_submission_invariants()`:
Before clicking `Submit application`, the gate verifies 5 critical invariants:
1. `follow_company == False`: Verified via the state controller.
2. `required_fields_complete`: No empty required text inputs, radios, or comboboxes.
3. `required_uploads_attached`: Resume and required documents attached.
4. `no_unresolved_validation_errors`: Zero active `.artdeco-inline-feedback--error` messages.
5. `modal_valid_state`: Application container is open and the submit button is present and enabled.

If any invariant fails:
* Submission is immediately aborted.
* A structured event `submission_invariant_failed` is emitted.
* An HTML failure dump `invariant_<name>_failed` is captured in `debug/failed/`.
* Control is returned safely to the orchestrator.

---

## 6. Multi-Tier QA Resolution Pipeline

When Easy Apply forms present screening questions, `AutoAnswer` resolves them through a deterministic-first pipeline:

```text
[Incoming Form Question]
         │
         ▼
1. Deterministic YAML Regex Rules (`questions_answers.yaml`)
   ├── Matched -> Returns configured answer (0ms latency, zero API cost)
   └── Unmatched
         │
         ▼
2. Dynamic Skill Years Extraction
   ├── Matches target keywords -> Extracts integer years from `profile.years`
   └── Unmatched
         │
         ▼
3. Recruitment Heuristics
   ├── Standard questions (notice period, sponsorship, commute, degree completion)
   └── Unmatched
         │
         ▼
4. Zero-Shot LLM Reasoning (`LLMClient`)
   ├── Formulates prompt with question, job context, and candidate `resume.md`
   ├── Enforces bounded HTTP timeout (10-15s)
   ├── Validates model output (sanitizes length, strips boilerplate)
   ├── Persists novel answer to `questions_answers.yaml` (if auto-learn is enabled)
   └── Provider unavailable / Timeout / Empty
         │
         ▼
5. Safe Defaults Fallback
   └── Emits configured default (`unknown_text` or `unknown_years`)
```

---

## 7. Configuration Model

Configuration is partitioned into 3 distinct layers:

### 1. Environment Secrets (`.env` - Gitignored)
```env
LINKEDIN_USERNAME=your_email@example.com
LINKEDIN_PASSWORD=your_password
LINKEDIN_FULL_NAME=Your Full Name
LINKEDIN_FIRST_NAME=YourFirstName
LINKEDIN_LAST_NAME=YourLastName
LINKEDIN_EMAIL=your_email@example.com
LINKEDIN_PHONE_NUMBER=9876543210
LINKEDIN_LOCATION_COUNTRY=IN
LINKEDIN_LOCATION_CITY=Mumbai
LINKEDIN_SALARY=1000000

# Optional AI Engine Configuration
GROQ_API_KEY=gsk_your_groq_api_key
AI_PROVIDER=groq
AI_MODEL=openai/gpt-oss-120b
AI_AUTO_LEARN=1
```

### 2. Operational Search Configuration (`config.yaml`)
```yaml
positions:
  - "Software Engineer Intern"
  - "Python Developer"
  - "Backend Developer"

locations:
  - Mumbai
  - Remote
  - Bengaluru

workplace_types:
  - remote
  - hybrid
  - onsite

experience_level:
  - 1  # Internship
  - 2  # Entry level

max_applications: 40
follow_company: false

# External ATS Engine
enable_external_ats: false
allowed_ats_providers:
  - "greenhouse"
  - "lever"

# Remote Locators & Self-Healing DOM Engine
remote_locators_url: ""
auto_update_locators: false
self_healing_enabled: true
```

---

## 8. Pluggable External ATS Engine (Greenhouse & Lever)

When LinkedIn job cards redirect off-platform to external Applicant Tracking Systems, EasyApply Automator can either safely abort or hand off automation to pluggable ATS adapters.

### Supported Platforms
* **Greenhouse** (`boards.greenhouse.io`, `job-boards.greenhouse.io`): Autocompletes contact information, uploads resume files, answers custom screening questions via `AutoAnswer`, and verifies pre-submission field completeness and zero validation errors.
* **Lever** (`jobs.lever.co`): Detects overview vs application pages, auto-navigates to `/apply`, populates candidate inputs and social URLs (`urls[LinkedIn]`, `urls[GitHub]`), attaches resume documents, answers screening question textareas, and validates form invariants.

### Safety and Invariant Verification
Each adapter implements `validate_invariants(driver)` before executing submission:
1. `required_fields_complete`: Verifies all displayed `input[required]`, `select[required]`, and `textarea[required]` elements contain valid values.
2. `no_validation_errors`: Checks for inline error selectors (`.field-error`, `.application-error`, `[aria-invalid='true']`).
3. `dry_run_safety`: When `dry_run: true`, the adapter fills the form and validates all invariants, but skips clicking the final submission button.

---

## 9. Remote Locators Hot-Swapping & Self-Healing DOM Engine

To protect automation from breaking when LinkedIn updates CSS classes or DOM hierarchies, EasyApply Automator provides real-time selector resilience.

### Remote Manifest Hot-Swapping (`LocatorRegistryService`)
* **Remote Manifest URL**: Configure `remote_locators_url` in `config.yaml` or set `LOCATOR_MANIFEST_URL`.
* **Schema Validation**: Guarantees that downloaded manifests conform strictly to `[strategy, selector]` schema before updating in-memory mappings.
* **Atomic Cache & Fallback**: Downloads are cached under `.cache/locators.remote.yaml`. If remote endpoints are unreachable or malformed, the system falls back gracefully to local selectors without interruption.
* **Hot-Swapping**: Locators can be updated at runtime without stopping running jobs.

### Self-Healing DOM Engine (`SelfHealingEngine`)
* **Deterministic Heuristic Recovery**: Ranked fallbacks for critical action buttons (`submit`, `next`, `review`, `follow`, `easy_apply_button`) based on semantic ARIA roles and labels.
* **LLM-Assisted Selector Synthesis**: When heuristics are exhausted, `LLMClient.query` inspects compact candidate DOM structures and synthesizes a precision selector.
* **Negative Action Guardrails**: Strictly rejects cancel, close, back, or dismiss buttons (`aria-label='Dismiss'`, `artdeco-modal__dismiss`).
* **Telemetry**: Successfully repaired selectors emit `selector_self_healed` events and update the active locator registry in real time.

---

## 10. Multi-Session Candidate Profile Manager & SQLite WAL Storage

For agencies and power users managing multiple job seeker accounts:

### Candidate Profiles (`.profiles/<profile_id>/`)
* Complete workspace isolation: each candidate profile has independent `config.yaml`, `questions_answers.yaml`, `resume.md`, `.env`, and session cookies (`.auth/linkedin_cookies.json`).
* Switch profiles on the CLI via `--profile <profile_id>` or through the Web Control Center header selector.

### Transactional SQLite Storage (`results/automator.db`)
* Configured in WAL (Write-Ahead Logging) mode with 5000ms busy timeout for concurrent multi-threaded execution.
* Tables: `profiles`, `applications` (with unique `(profile_id, job_id)` constraint), `qa_audit_log`, and `session_metrics`.
* Dual-writing: every application record is written simultaneously to SQLite tables and dated JSON/CSV files.

---

## 11. Observability & Event Schema

All operational events are logged to standard output and appended to `logs/events.jsonl` in structured JSON format:

```json
{
  "timestamp": "2026-10-08T14:02:46.120",
  "event": "selector_self_healed",
  "element_type": "submit",
  "original_selector": ["css", "button[aria-label='Submit application']"],
  "healed_strategy": "css",
  "healed_selector": "button[aria-label*='Submit application' i]"
}
```

### Key Event Types

| Event Name | Attributes | Description |
| :--- | :--- | :--- |
| `job_processed` | `job_id`, `job_title`, `company`, `result`, `reason` | Emitted when a job card completes evaluation or submission. |
| `easy_apply_step_enter` | `loop`, `progress` | Records entry into an Easy Apply modal form step. |
| `submission_invariants_verified` | `None` | Emitted when all 5 submission gate invariants pass. |
| `submission_invariant_failed` | `violations`, `diagnostics` | Emitted when the submission gate blocks submission. |
| `selector_self_healed` | `element_type`, `original_selector`, `healed_selector` | Emitted when an action selector is dynamically repaired. |
| `external_ats_detected` | `provider`, `url` | Emitted when a candidate job redirects to an external ATS board. |
| `external_ats_result` | `provider`, `success`, `reason`, `submitted`, `dry_run` | Telemetry record of external ATS automation attempt. |
| `circuit_breaker_cooldown` | `duration_seconds` | Emitted when 3 consecutive failures trigger a cooldown break. |
| `results_write_ok` | `record`, `results_json` | Confirms atomic persistence of application record to disk and SQLite. |

---

## 12. Local Setup & Execution

### Prerequisites
* Python 3.12 or newer.
* Google Chrome installed on the host machine.

### Installation Steps

```bash
# 1. Clone repository
git clone https://github.com/Romil157/EasyApply-Automator.git
cd EasyApply-Automator

# 2. Create virtual environment
python -m venv venv
source venv/bin/activate       # Linux / macOS
venv\Scripts\activate          # Windows

# 3. Install package with dev dependencies
pip install -e ".[dev]"

# 4. Initialize configuration templates
cp .env.example .env
cp questions_answers.example.yaml questions_answers.yaml
```

### Candidate Onboarding Wizard (Zero-Friction Setup)

Rather than manually editing `.env`, `resume.md`, and `questions_answers.yaml`, launch the Web Control Center to use the automated onboarding wizard:

```bash
# 1. Start the Control Center
python dashboard.py --port 5000

# 2. Open http://localhost:5000/onboarding in your browser
# 3. Drag and drop your resume (PDF, DOCX, TXT, or Markdown)
# 4. Review the extracted contact details, skill-years, and structured markdown
# 5. Click "Apply Configuration to Workspace" to automatically configure resume.md, questions_answers.yaml, and .env
```

### Running the System

```bash
# Start Easy Apply automation for default workspace
python easy_apply_bot.py

# Start Easy Apply automation for an isolated candidate profile
python easy_apply_bot.py --profile client_acme

# Launch the Web Control Center dashboard on port 5000
python dashboard.py --port 5000

# Execute the test suite
pytest
```

---

## 13. Testing Strategy

The test suite contains **437 automated tests** spanning unit logic, DOM parsing, state machine flows, onboarding ingestion, profile switching, SQLite concurrency, external ATS adapters, remote locator sync, self-healing, and regression gates:

```bash
# Run full pytest suite
pytest -v

# Run with coverage report
pytest --cov=easy_apply_automator --cov-report=term-missing

# Run code style and import linter
ruff check easy_apply_automator tests

# Run static type checking
mypy easy_apply_automator
```

### Regression Test Coverage (`tests/test_submission_gate_and_follow_checkbox.py`)
* `test_selected_checkbox_becomes_unchecked`: Verifies selected checkbox is toggled to unchecked.
* `test_already_unchecked_remains_unchecked`: Verifies already unchecked checkbox is left untouched without clicks.
* `test_normalization_is_idempotent`: Verifies repeated sequential calls never toggle checkbox back on.
* `test_dom_changes_retry_works`: Verifies retry mechanism toggles alternate control when first attempt fails.
* `test_missing_checkbox_blocks_submission_when_required`: Verifies missing checkbox blocks submission.
* `test_final_state_cannot_be_verified_blocks_submission`: Verifies unverified state blocks submission.
* `test_unrelated_checkboxes_are_not_modified`: Verifies job alert switches and terms checkboxes are ignored.
* `test_exact_regression_case_from_tic_screenshot`: Verifies exact TIC SDUI component structure from production logs.
* `test_submission_gate_blocks_on_validation_errors`: Verifies active validation errors block submission.
* `test_submission_gate_passes_when_all_invariants_satisfied`: Verifies gate passes and permits submission when clean.

---

## 14. Security & PII Protection

* **Source Control Hygiene**: Credentials (`LINKEDIN_USERNAME`, `LINKEDIN_PASSWORD`), phone numbers, email addresses, and `resume.md` are ignored by git.
* **Telemetry Sanitization**: Passwords and session cookies are never logged to `events.jsonl` or written to debug snapshots.
* **Cookie Storage**: Saved session cookies are stored in `.auth/linkedin_cookies.json` and `.profiles/*/.auth/linkedin_cookies.json`, which are explicitly gitignored.
* **No Bypass Capabilities**: This tool does not contain mechanisms to bypass CAPTCHAs, circumvent rate limits, or defeat platform access controls.

---

## 15. Known Limitations & Operational Considerations

1. **LinkedIn Rate Limits**: LinkedIn enforces rolling limits on daily Easy Apply submissions (typically 50–100 applications per 24-hour window). Exceeding this limit triggers a daily limit modal that the bot detects and exits from gracefully.
2. **Platform A/B Tests**: LinkedIn frequently alters DOM component hierarchies. With the Phase 4 self-healing engine and remote manifest hot-swapping, selectors adapt automatically in real time.
3. **Session Checkpoints**: If LinkedIn presents SMS 2FA or a security puzzle, launch the bot with `headless: false` to complete the verification manually once; cookies will be cached for subsequent runs.

---

## 16. Engineering Roadmap

* `[Implemented]` Server-Driven UI (SDUI) progress bar and step transition support.
* `[Implemented]` Idempotent follow company checkbox state controller.
* `[Implemented]` Centralized pre-submission invariant gate.
* `[Implemented]` Adaptive circuit breaker with progressive cooldowns.
* `[Implemented]` Universal lightweight LLM client with self-learning YAML cache.
* `[Implemented]` Zero-friction resume onboarding wizard (`/onboarding`).
* `[Implemented]` Headless multi-session candidate profile switching (`.profiles/<id>/`).
* `[Implemented]` High-concurrency SQLite persistence with WAL mode (`results/automator.db`).
* `[Implemented]` Pluggable external ATS engine (Greenhouse and Lever adapters).
* `[Implemented]` Remote locators.yaml hot-swapping & self-healing DOM diagnostics.
* `[Planned]` Prometheus metrics exporter endpoint.
* `[Planned]` Webhook notifications for completed sessions (Discord/Slack).

---

## License

Distributed under the **MIT License**. See [`LICENSE`](LICENSE) for complete terms.
