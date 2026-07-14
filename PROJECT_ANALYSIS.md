# Email Intelligence Engine — Architecture Analysis

## Scope and audit method

This report covers the complete repository as present on 2026-07-14: 17 Python modules, project metadata, the input dataset, cache files, and generated logs. No application code or existing data was modified. The only new artifact is this requested report.

Static inspection was used. The Python launcher is not installed or available on `PATH` in this environment, so no Python test suite or runtime import check could be executed. The repository also contains no `tests/` files or test configuration.

Current data inventory:

| Artifact | Observed state |
|---|---:|
| `input/Data.csv` | 1,058 records, 12 columns; matches `CSVReader.REQUIRED_COLUMNS` |
| `database/cache.json` | Valid empty JSON object |
| `database/company_patterns.json` | Valid empty JSON object |
| `database/mx_cache.json` | Valid JSON object with 1,058 entries |
| `README.md`, `.gitignore` | Empty |
| `output/`, `tests/`, `api/`, `backup/`, `docs/`, `config/` | Present as directories but empty |

## 1. Project structure

```text
Email_Intelligence_Engine/
├── main.py                         # Fixed-path executable entry point
├── config.py                       # Runtime constants and API key list
├── requirements.txt                # Dependency declaration
├── README.md                       # Empty
├── .gitignore                      # Empty
├── core/
│   ├── __init__.py                 # Empty package marker
│   ├── main_engine.py              # Phase-1 workflow orchestrator
│   ├── csv_reader.py               # CSV schema validation and output columns
│   ├── domain_finder.py            # Website → domain extraction
│   ├── mx_checker.py               # Concurrent, cached MX lookup
│   ├── dns_checker.py              # Simple MX/SPF/DMARC lookup (unused)
│   ├── pattern_generator.py        # Candidate generation and pattern learning
│   ├── smtp_validator.py           # SMTP RCPT validation (unused)
│   ├── emailawesome.py             # Third-party validation client (unused)
│   ├── email_score.py              # Candidate scoring/selection (unused)
│   ├── company_memory.py           # Pattern persistence helper (unused)
│   ├── cache.py                    # Generic JSON cache helper (unused)
│   ├── api_manager.py              # Round-robin API-key selector
│   ├── logger.py                   # Console/file logger singleton
│   └── utils.py                    # Text/name/domain helpers
├── input/Data.csv                  # Source prospect data
├── database/                       # JSON caches and learned patterns
├── logs/engine.log                 # Runtime log output
└── api/, backup/, config/, docs/, output/, tests/  # Empty placeholders
```

The codebase is a single-process, pandas-centric batch application. It has no packaging metadata, command-line interface, service boundary, database, output writer, CI configuration, or test suite.

## 2. Module dependencies

### Import-level dependency map

```text
main.py
  └── core.main_engine
        ├── core.logger
        ├── core.csv_reader ─── core.logger, pandas, pathlib
        ├── core.domain_finder ─── core.utils, core.logger
        └── core.mx_checker ─── config.Config, core.logger, dnspython

core.emailawesome ─── config.EMAIL_AWESOME_KEYS, core.api_manager,
                       core.logger, requests
core.api_manager ─── core.logger
core.pattern_generator ─── config.Config, core.logger
core.smtp_validator ─── config.Config, core.logger
core.email_score ─── core.logger
core.company_memory ─── core.logger
core.dns_checker ─── core.logger, dnspython
core.cache ─── json, pathlib
core.utils ─── re, urllib.parse
```

Only `main.py`, `MainEngine`, `CSVReader`, `DomainFinder`, `MXChecker`, `Logger`, `utils`, and `Config` participate in the invoked path. The remaining operational modules are orphaned: they can be imported and used manually but are not composed into a product workflow.

### Module responsibility assessment

| Module | Responsibility | Called by production flow? | Assessment |
|---|---|---:|---|
| `main.py` | Creates `MainEngine` for `input/Data.csv`; prints three columns | Yes | Hard-coded path and no output persistence |
| `config.py` | Settings, DNS servers, concurrency, cache paths, API keys | Yes | Duplicated constants; secrets embedded in source |
| `core/main_engine.py` | Loads CSV, extracts domains, checks MX | Yes | Explicitly stops at “PHASE 1” |
| `core/csv_reader.py` | Reads and validates input, adds output fields | Yes | Good baseline validation; schema conflicts with later modules |
| `core/domain_finder.py` | Extracts host from each `Website` cell | Yes | Does not validate extracted domain or preserve failures |
| `core/mx_checker.py` | Parallel DNS MX lookup and JSON cache | Yes | Most developed component; cache has no expiry |
| `core/logger.py` | Singleton rotating logger | Yes | Side effect at import; duplicate handlers possible on reload |
| `core/utils.py` | Shared normalizers | Yes | Domain parsing is permissive and incomplete |
| `core/dns_checker.py` | Simple MX/SPF/DMARC checks | No | Duplicates part of MX checker; lacks configured resolver/retries |
| `core/pattern_generator.py` | Build candidates and learn domain patterns | No | Domain normalization corrupts dots; persistence format conflicts |
| `core/smtp_validator.py` | Batch SMTP recipient probing | No | Unsafe pooled SMTP concurrency; catch-all logic invalid |
| `core/emailawesome.py` | Create/poll external validation jobs | No | Debug output and weak failure/rate-limit handling |
| `core/email_score.py` | Score candidates and select highest score | No | Input/output columns conflict with CSV schema |
| `core/company_memory.py` | Persist learned patterns | No | Duplicate implementation and incompatible format with generator |
| `core/cache.py` | Generic JSON key/value cache | No | Duplicate persistence primitive, non-atomic, unused |
| `core/api_manager.py` | Cycles supplied API keys | Indirect only | Does not track quotas, failures, or key state |
| `core/__init__.py` | Package marker | N/A | Empty |

## 3. Data flow

### Current executed flow

```text
input/Data.csv
  │
  ▼
CSVReader.read()
  ├─ verifies the 12 required source fields
  ├─ trims string cells and replaces a few literal null spellings
  └─ appends blank output fields to a pandas DataFrame
  │
  ▼
DomainFinder.extract_from_website()
  └─ Website → urllib host → Company Domain
  │
  ▼
MXChecker.check_domains()
  ├─ normalizes and deduplicates domains
  ├─ loads/reuses JSON cache or resolves MX through configured DNS servers
  └─ returns {domain: {valid, mx, provider, error, checked_at}}
  │
  ▼
MainEngine.check_mx()
  └─ writes MX Status and MX Provider to the in-memory DataFrame
  │
  ▼
main.py prints a 10-row preview; no result file is produced
```

`Company Domain` is currently derived from the `Website` field. For a non-empty domain, the MX layer sets `MX Status` to `VALID`/`INVALID` and places the first, lowest-priority MX host in `MX Provider`. This name is misleading: it is a hostname, not a detected provider.

### Intended but disconnected flow

```text
Company Domain + First Name + Last Name
  └─ PatternGenerator → Email Candidates (pipe-delimited)
       └─ SMTPValidator + MX Provider → Verified Email, SMTP Status, Code, Catch All
            ├─ EmailScore → Email Score / best candidate
            └─ EmailAwesome → external validation status
                 └─ PatternGenerator.learn_dataframe() → persistent domain pattern memory
```

There is no authoritative final-selection policy, no stage coordinator, and no writer that maps the result to `Final Email` or `Verification Source` as declared by `CSVReader`.

## 4. Missing implementations and integration gaps

1. **End-to-end pipeline orchestration.** `MainEngine.run()` ends after MX validation. It never invokes candidate generation, SMTP validation, external verification, scoring, learning, or result export.
2. **Result persistence.** The `output/` directory is empty and no code writes an enriched CSV/XLSX/Parquet file, manifest, summary, or error/reject file.
3. **Command-line/configuration layer.** The source file and all operational parameters are hard-coded or module constants. There is no CLI argument parsing, environment settings, validation, or profile support.
4. **Tests and quality gates.** There are no unit, integration, contract, concurrency, or fixture-based tests; no formatter, linter, type checker, coverage target, or CI workflow.
5. **Domain intelligence.** Installed dependencies such as `tldextract`, `validators`, and `python-whois` are unused. There is no registrable-domain parsing, IDN normalization, disposable-domain policy, or invalid-domain rejection flow.
6. **Provider and DNS policy.** SPF/DMARC data is not integrated into the main workflow. There is no provider classification, cache TTL, stale-cache refresh, DNS observability, or resolver health policy.
7. **Operational safeguards.** There are no rate limits, circuit breakers, quotas, resumable job metadata, per-domain concurrency controls, cancellation, dead-letter handling, or structured metrics.
8. **Security/compliance implementation.** No secret manager, access controls, encryption/retention policy, consent/suppression handling, audit trail, or policy around recipient verification is present.
9. **Documentation.** README, docs, and configuration guidance are absent. Setup, required CSV schema, API semantics, and expected output are undocumented.

## 5. Bugs and risks

### Critical

| Finding | Evidence and impact | Recommended correction |
|---|---|---|
| Secrets committed to source | `config.py` contains multiple Email Awesome API keys as plaintext literals. Anyone with source access can use them; they can also leak via backups or version control. | Revoke/rotate these keys immediately, remove them from history where applicable, load secrets from an approved secret store/environment, and add a non-empty `.gitignore` plus secret scanning. |
| `PatternGenerator` corrupts domains | `PatternGenerator.clean()` removes every non-letter. Thus `example.com` becomes `examplecom`; `generate()` subsequently creates `name@examplecom`. Pattern-memory keys are also corrupted/collide. | Use a domain-specific normalizer that preserves dots, hyphens, digits, and valid IDNs; keep name cleaning separate. |
| SMTP pooled connections are shared concurrently | `validate_candidates()` sends many tasks concurrently, and `_get_connection()` returns the same `smtplib.SMTP` object for an MX host without exclusive use. SMTP commands/responses can interleave across threads, producing corrupted protocol state and false results. | Do not share an SMTP connection between worker threads; use per-worker/per-connection locks or eliminate pooling and use bounded per-domain workers. |

### High

| Finding | Evidence and impact | Recommended correction |
|---|---|---|
| Schema names are inconsistent across stages | CSV setup creates `Catch-All`, `Confidence Score`, `Generated Email`, `Email Pattern`, `Final Email`, and `Verification Source`. SMTP creates/uses `Catch All`, `SMTP Code`, `Verified Email`; scoring expects `Verified Email`, `SMTP Status`, `Email Pattern`, `Catch All` and emits `Email Score`. Integration would create duplicate columns and leave declared fields unpopulated. | Define one typed, versioned result schema and have all stages read/write it consistently. |
| Catch-all detection is incorrect | SMTP treats SMTP codes 251/252 as catch-all and code 250 as valid. Those codes mean forwarding/cannot-verify semantics, not proof of catch-all; a catch-all requires comparing a known candidate with a randomized nonexistent recipient at the same domain. | Implement a bounded, policy-controlled random-recipient probe and report uncertainty explicitly. |
| Cache results never expire | MX and SMTP cache entries store no TTL/freshness policy. Temporary resolver failures, non-existent domains, and stale routing can become permanent results. | Add status-specific TTLs, schema versioning, timestamps, cache invalidation, and refresh policies. |
| External API client exposes raw response data | `EmailAwesome.create_validation()` and `get_validation()` print response bodies to stdout, which may contain recipient data and service details. It also attaches the selected API key to the response dictionary. | Remove prints and key-bearing response data; use redacted structured logs and a resilient HTTP client with retry/backoff and status-specific handling. |
| Pattern-memory implementations disagree | `CompanyMemory` saves `{domain: {"pattern": ..., "source": ...}}`; `PatternGenerator` expects `{domain: "pattern"}`. They target the same file and cannot safely interoperate. | Consolidate on one repository and one explicit, validated persistence schema. |

### Medium

| Finding | Evidence and impact | Recommended correction |
|---|---|---|
| Generic `Cache` ignores configured path and is non-atomic | It always uses `database/cache.json`, ignores `Config.CACHE_FILE`, writes synchronously per `set`, has no locking, and fails on malformed JSON. | Replace with one atomic, locked cache abstraction configured through settings. |
| Dead/duplicated code obscures ownership | `DNSChecker`, `CompanyMemory`, `Cache`, and `utils.clean_name/clean_company/is_valid_domain/remove_www` are not used by the actual path. DNS responsibilities are duplicated. | Remove after migration or integrate intentionally with tests and clear ownership. |
| DNS metadata is reduced to an MX hostname | `MX Provider` holds the first MX exchange, so downstream callers assume a provider name where there is only a host. | Rename to `mx_host` and add a separate, tested provider classifier if required. |
| Error handling loses diagnosis | Several broad `except Exception` blocks return `False`, `None`, or blank fields. `DomainFinder` leaves blank reasons invisible; `SMTPValidator` drops worker exceptions. | Return typed status/error codes; preserve stage errors in the result and log exception context. |
| Stats are misleading in SMTP stage | `self.total` resets for each row, cached count is incremented outside `stats_lock`, and cached results are not counted as checked/status outcomes. | Scope metrics to a job/stage and update them atomically. |
| Domain parsing is permissive | `extract_domain()` accepts arbitrary hosts and does not remove ports, validate TLDs, normalize IDNs, or use a public-suffix-aware parser. | Use `tldextract`/IDNA and validate the normalized domain before DNS calls. |
| Logger setup can duplicate handlers | `Logger.get_logger()` avoids duplication only via its class singleton; import/reload or external logger setup can still add duplicate handlers. It also creates `logs/` on import. | Configure logging in application startup and guard by handler identity; make filesystem side effects explicit. |

### Design and operational risks

- Direct SMTP recipient probing is often blocked, rate limited, legally sensitive, and cannot reliably establish mailbox deliverability. Treat it as a probabilistic signal, use a compliant provider where appropriate, and respect domain/recipient policy.
- Concurrency defaults are aggressive (`MX_THREADS=100`, SMTP default configurable to 50) without global or per-domain backpressure.
- `requirements.txt` contains numerous unused packages and only lower bounds, reducing reproducibility and expanding the vulnerability surface.
- Input PII, log files, and caches are unignored. `README.md` and `.gitignore` are empty; the current Git working tree shows the project is entirely untracked.

## 6. Enterprise improvements

### Immediate remediation (before broader use)

1. Rotate the exposed API credentials, remove plaintext secrets, and enforce secret scanning in pre-commit/CI.
2. Stop treating SMTP responses as definitive deliverability and put policy, consent, rate limits, and provider terms around verification.
3. Repair domain normalization and establish a single DataFrame/result schema.
4. Remove unsafe shared SMTP pooling and bound concurrency by provider/domain.
5. Produce an explicit output artifact with job ID, input row ID, normalized domain, status, reason, timestamps, and provenance.

### Target architecture

```text
CLI / job submission
  └─ Settings + secret provider + validation
       └─ Batch coordinator (job/run ID, checkpoints, cancellation)
            ├─ Input adapter and schema validator
            ├─ Domain normalization/enrichment service
            ├─ DNS service (MX/SPF/DMARC, TTL cache, provider classifier)
            ├─ Candidate-pattern service (versioned repository)
            ├─ Verification adapters (SMTP and/or approved API provider)
            ├─ Decision/scoring policy service
            └─ Output adapter (CSV/XLSX/Parquet + manifest + rejected rows)
                 ├─ SQLite/PostgreSQL/Redis state as appropriate
                 └─ logs, metrics, traces, audit events
```

Recommended foundations:

- Use a typed settings object (for example `pydantic-settings`) and inject all dependencies rather than importing global config.
- Define immutable domain models (`InputRow`, `DomainResult`, `Candidate`, `VerificationResult`, `FinalDecision`) with enums for statuses and serializable error codes.
- Introduce adapter interfaces for DNS, cache, SMTP/provider verification, pattern repository, clock, and output storage. This makes external behavior mockable.
- Replace ad-hoc JSON shared state with SQLite for a local batch tool or a managed data store for multi-worker usage. Include migrations, indexes, retention, encryption, and cache TTLs.
- Use `requests.Session` with connect/read timeouts, retries only for safe transient failures, exponential jitter, circuit breakers, and quota-aware API-key selection.
- Add structured JSON logs with redaction, OpenTelemetry traces, stage counters/latencies, and alertable error-rate metrics. Never log raw credentials or unnecessary recipient data.
- Add input/output contracts and a job manifest so reruns are deterministic and resumable.
- Pin/hash production dependencies, remove unused ones, run vulnerability checks, and add a supported Python version declaration.
- Establish legal/compliance review for data sources, PII retention, suppression lists, regional requirements, and SMTP/API provider terms.

## 7. Refactoring suggestions

### Recommended sequence

1. **Stabilize the contract.** Create `core/models.py` (or a `domain/` package) with shared enums/dataclasses and one canonical column map. Change all stages to accept/return models or a documented DataFrame schema.
2. **Separate pure logic from I/O.** Keep domain parsing, candidate formatting, scoring, and provider classification as deterministic functions. Put DNS, SMTP, HTTP, files, and pandas adapters at the edges.
3. **Consolidate persistence.** Merge `Cache`, `CompanyMemory`, and module-specific JSON logic into repositories such as `MxCacheRepository` and `PatternRepository`, each with atomic writes, locking, validation, TTL, and schema versions.
4. **Replace the monolithic workflow.** Make `MainEngine` a coordinator of explicit stages and return a `RunResult` rather than a partially modified DataFrame. Add a `PipelineOptions`/settings object instead of hard-coded paths.
5. **Unify verification.** Define a `Verifier` protocol. Implement the third-party API client and SMTP checker as independent adapters returning the same `VerificationResult`, with a policy layer deciding which to run.
6. **Repair and split `PatternGenerator`.** Separate `NameNormalizer`, `DomainNormalizer`, `CandidateGenerator`, and `PatternLearner`; preserve domains exactly in memory keys and record confidence/source for learned patterns.
7. **Make outputs explicit.** Add an output writer plus CLI flags such as `--input`, `--output`, `--resume`, `--max-workers`, and `--verification-mode`. Persist results incrementally with row identifiers.
8. **Test before optimizing.** Start with fixtures for malformed URLs, internationalized/port-bearing domains, empty names, MX response classes, SMTP outcome mapping, schema compatibility, cache expiry, and pattern-memory migration. Mock all network interactions.
9. **Remove dead code only after migration.** Either integrate or delete `DNSChecker`, `CompanyMemory`, and `Cache`; prune unused dependencies once imports and tests confirm they are unnecessary.

### Suggested package layout

```text
src/email_intelligence/
├── cli.py
├── settings.py
├── domain/        # models, enums, pure normalizers and policies
├── application/   # pipeline orchestration and use cases
├── infrastructure/# pandas, DNS, HTTP, SMTP, cache, repositories, writers
└── observability/ # logging, metrics, tracing, redaction
tests/
├── unit/
├── integration/
└── fixtures/
```

## Conclusion

The repository is a promising phase-one prototype with a working CSV/domain/MX path and substantial, but disconnected, building blocks for later stages. It is not yet an end-to-end email intelligence engine. The immediate priorities are credential remediation, correct domain/schema handling, safe verification behavior, an integrated pipeline with persisted outputs, and a testable architecture.
