# Concurrency Policy

## Scope

This policy covers the current horizontally scaled Kubernetes shape:

- Stateless FastAPI backend pods writing PostgreSQL through SQLAlchemy.
- Stateless chat-service pods writing DynamoDB and broadcasting through Socket.IO.
- Redis only as the Socket.IO adapter for cross-pod broadcast.
- Kubernetes Services only as load balancers, not write serializers.

## Current Risks Found

| Area | Finding | Evidence | Risk |
| --- | --- | --- | --- |
| Backend DB session | One SQLAlchemy session is opened per request and closed after the dependency exits. | `backend/app/db/database.py:51`, `backend/app/db/database.py:55` | Concurrent requests commit independently. Correctness must be enforced by DB constraints or conditional updates. |
| Backend pool | Engine now has explicit `pool_size`, `max_overflow`, and `pool_timeout` for non-SQLite URLs. | `backend/app/db/database.py:44` | HPA must account for `replicas * (pool_size + max_overflow)`. |
| User create | `users.email` is unique and register now rolls back and returns 409 on `IntegrityError`. | `backend/app/db/models.py:20`, `backend/app/routers/auth.py:24`, `backend/app/routers/auth.py:39` | Duplicate signup cannot become 500. |
| Company create | `companies.owner_user_id` is unique and create now rolls back and returns 409 on `IntegrityError`. | `backend/app/db/models.py:162`, `backend/app/routers/companies.py:19`, `backend/app/routers/companies.py:31` | Duplicate HR company profile cannot become 500. |
| Candidate apply | `(job_posting_id, candidate_user_id)` is unique. Requests with `Idempotency-Key` persist a scoped idempotency record and replay the stored response for exact retries. | `backend/app/db/models.py:230`, `backend/app/db/models.py:318`, `backend/app/routers/jobs.py:109`, `backend/app/routers/jobs.py:301` | Two pods applying with the same key produce one logical result; duplicate business applications remain 409 conflicts. |
| Attachment create | Duplicate document IDs are rejected before hitting the attachment unique constraint. | `backend/app/db/models.py:273`, `backend/app/routers/jobs.py:126` | Avoids accidental duplicate attachment writes inside one apply command. |
| HR job workflow | Named job commands require `expectedVersion`, perform transition-specific conditional updates, and keep legacy status PATCH as a deprecated delegator only. | `backend/app/routers/hr.py`, `backend/app/services/workflow_commands.py`, `backend/app/services/workflow_idempotency.py` | Phase 2C persists command events atomically; Phase 2C.5 adds SQS production transport. |
| HR application workflow | Named advance/reject commands require `expectedVersion`, conditionally update the application row, and keep history in the same transaction. | `backend/app/routers/hr.py`, `backend/app/services/workflow_commands.py` | Phase 2C persists command events atomically; Phase 2E frontend uses explicit commands. |
| Candidate withdraw | Candidate withdrawal is now a POST command with `expectedVersion`; legacy PATCH is deprecated and delegates to the same command helper. | `backend/app/routers/candidate.py`, `backend/app/services/workflow_commands.py` | Terminal-state withdrawals and stale withdrawals return bounded 409 conflicts. |
| Job deletion/archive | Permanent deletion is limited to draft jobs with no applications and matching `expectedVersion`; active or historical jobs use close/archive semantics that preserve applications. | `backend/app/routers/hr.py`, `backend/app/services/workflow_commands.py` | Legacy DELETE is deprecated, version-gated, and no longer unconditional. |
| DynamoDB creates | Chat repository uses conditional create for users, groups, and messages. | `chat-service/repositories/chatRepository.js:71`, `chat-service/repositories/chatRepository.js:162`, `chat-service/repositories/chatRepository.js:263` | Duplicate primary-key writes fail instead of overwriting. |
| Chat retry | `clientMessageId` is scoped into a deterministic message ID and duplicate retries replay the existing item. | `chat-service/repositories/chatRepository.js:31`, `chat-service/repositories/chatRepository.js:267` | Retried sends do not create duplicate logical messages. |
| Chat read/member updates | Read markers and group member adds use atomic `UpdateExpression` instead of full-item overwrite. | `chat-service/repositories/chatRepository.js:119`, `chat-service/repositories/chatRepository.js:338`, `chat-service/repositories/chatRepository.js:425` | Concurrent list appends do not overwrite each other. |
| Socket.IO broadcast | REST and Socket.IO send paths skip broadcast when a write is an idempotency replay. | `chat-service/controller/messageController.js:133`, `chat-service/controller/groupController.js:230`, `chat-service/server.js:228` | Retried ACKs do not emit duplicate realtime messages. |
| Kubernetes | Backend and chat both run 2 replicas with HPA max 5. Chat ingress has cookie affinity; backend REST does not. | `k8s/app/backend.yaml:12`, `k8s/app/chat.yaml:12`, `k8s/app/autoscaling.yaml:12`, `k8s/app/ingress.local.yaml:30` | Scaling increases concurrency, so database-level guards are required. |

## Route-To-Policy Matrix

| Route or flow | UI policy | Write policy | Current status |
| --- | --- | --- | --- |
| `POST /auth/register` | Pessimistic | Unique `users.email`; rollback and 409 on duplicate. | Implemented |
| `POST /companies` | Pessimistic | Unique `companies.owner_user_id`; rollback and 409 on duplicate. | Implemented |
| `GET /jobs`, `/search` | Optimistic query UI | Read-only; stable pagination/indexing still needed. | Not implemented |
| `POST /jobs/{job_id}/apply` | Pessimistic | Unique `(job_posting_id, candidate_user_id)`; optional `Idempotency-Key` persisted by `(scope, idempotency_key)`; validate status, ownership, documents; rollback and 409 on business conflict. | Implemented through Phase 1.5 |
| `POST /candidate/job-applications/{id}/withdraw` | Pessimistic | Body must include `expectedVersion`; conditional command update blocks stale withdraws and terminal-state withdraws; optional `Idempotency-Key` replays exact retries. | Implemented in Phase 2B |
| `PATCH /candidate/job-applications/{id}/withdraw` | Pessimistic | Deprecated delegator to the POST withdraw command; returns `Deprecation`, `Sunset`, and `X-Replaced-By` headers on success and delegated command errors. | Legacy compatibility only |
| `POST /hr/jobs` | Pessimistic | Server-generated ID; no special concurrency guard beyond transaction. | Existing |
| `PUT /hr/jobs/{id}` | Pessimistic | Body must include `expectedVersion`; non-status edits use `UPDATE job_postings ... WHERE id = :id AND version = :expectedVersion`; status in this body is rejected so workflows cannot bypass commands. | Implemented through Phase 2B |
| `POST /hr/jobs/{id}/publish` | Pessimistic | Draft-to-published command; requires `expectedVersion`; optional `Idempotency-Key` replays exact retries. | Implemented in Phase 2B |
| `POST /hr/jobs/{id}/close` | Pessimistic | Published-to-closed command; requires `expectedVersion`; optional `Idempotency-Key` replays exact retries. | Implemented in Phase 2B |
| `POST /hr/jobs/{id}/reopen` | Pessimistic | Closed-to-published command; requires `expectedVersion`; optional `Idempotency-Key` replays exact retries. | Implemented in Phase 2B |
| `POST /hr/jobs/{id}/archive` | Pessimistic | Published-to-closed retention command; requires `expectedVersion`; preserves applications; optional `Idempotency-Key` replays exact retries. | Implemented in Phase 2B |
| `POST /hr/jobs/{id}/delete-draft` | Pessimistic | Hard-delete command only for owned draft jobs with no applications and matching `expectedVersion`; optional `Idempotency-Key` replays exact retries. | Implemented in Phase 2B |
| `DELETE /hr/jobs/{id}` | Pessimistic | Deprecated compatibility route; requires query `expectedVersion` and delegates to `delete-draft`; no request body and no unconditional destructive delete. | Legacy compatibility only |
| `POST /hr/applications/{id}/advance` | Pessimistic | Requires `expectedVersion` plus `targetStage`; conditional update and history insert commit together. | Implemented in Phase 2B |
| `POST /hr/applications/{id}/reject` | Pessimistic | Requires `expectedVersion`; conditional update and rejection history row commit together. | Implemented in Phase 2B |
| `PATCH /hr/jobs/{id}/status` | Pessimistic | Deprecated delegator to publish, close, or reopen based on target status and current state; no direct generic update path remains. | Legacy compatibility only |
| `PATCH /hr/applications/{id}/status` | Pessimistic | Deprecated delegator to advance or reject; HR cannot set withdrawn. | Legacy compatibility only |
| Saved tracker delete | Optimistic with undo | Should soft delete with owner and version condition. | Not implemented |
| Direct chat message | Optimistic send bubble | Conditional message create plus idempotent `clientMessageId`; ACK only after persist. | Implemented |
| Group chat message | Optimistic send bubble | Conditional message create; group `lastMessage` update after new persist; no duplicate broadcast on replay. | Implemented |
| Chat read markers | Optimistic | Atomic `UpdateExpression`; no read-position regression model yet. | Partially implemented |
| Group member add | Pessimistic or pending | Atomic unique append to `members`. | Partially implemented |
| Documents | Pessimistic upload completion | Upload remains request-confirmed, while PDF text extraction now returns cached results or `202 Accepted` with a processing job. | Implemented in Phase 2D for text extraction |
| AI parsing/reranking | Pessimistic pending job | Job parsing, CV parsing, and application reranking mark source rows pending and enqueue worker-owned jobs. API requests no longer call the external AI provider inline. | Implemented in Phase 2D |

## PostgreSQL Policy

- Duplicate creates: keep unique constraints and translate `IntegrityError` into `409 Conflict` after `rollback()`.
- Candidate apply idempotency: reserve `(scope, idempotency_key)` by inserting a row protected by `uq_idempotency_records_scope_key`. Competing transactions use PostgreSQL unique-index behavior, not Python locks. The second insert waits for the first transaction outcome, then either replays the completed response or returns a bounded conflict.
- Mutable job and submitted-application edits: `job_postings.version` and `job_applications.version` are `integer not null default 1`. Protected routes require `expectedVersion` and update with `WHERE id = :id AND version = :expectedVersion`, incrementing `version = version + 1`.
- Workflow transitions: Phase 2B uses named commands with command-specific source states. Deprecated generic routes delegate to those commands and cannot bypass the version or transition predicates.
- Safe job deletion/archive: hard delete only an owned `draft` job with no applications and matching `expectedVersion`; active or historical jobs must be closed or archived so submitted applications remain inspectable.
- Multi-row consistency: perform business row changes, history/audit rows, and outbox inserts in the same transaction.
- External side effects: never send email, call AI, or upload/process documents inside an open DB transaction.
- Pooling: calculate capacity as `backend replicas * (DB_POOL_SIZE + DB_MAX_OVERFLOW)` plus worker pools. Add PgBouncer before raising HPA beyond PostgreSQL capacity.

## DynamoDB Policy

- Creates use `ConditionExpression: attribute_not_exists(_id)`.
- Message retries use `clientMessageId` scoped by sender and conversation to derive one logical message key.
- Duplicate client-message writes fetch and return the existing item with replay metadata.
- Mutable attributes use `UpdateExpression` instead of get-modify-put.
- List additions use atomic `list_append(if_not_exists(...))` plus `NOT contains(...)` where duplicate membership/read markers must be blocked.
- Multi-item chat changes that must be all-or-nothing should move to `TransactWriteItems` in a later phase.

## HTTP Conflict Policy

- `409 Conflict`: duplicate operation, optimistic-lock mismatch, invalid state transition due to concurrent change.
- `403 Forbidden`: actor does not own or cannot access the resource.
- `404 Not Found`: resource does not exist.
- `422 Unprocessable Entity`: syntactically valid request with invalid business input, such as duplicate document IDs in one apply request.
- `500 Internal Server Error`: unexpected failures only. Expected concurrency conflicts must not reach 500.

## Idempotency Policy

- Chat messages accept `clientMessageId`; retries must reuse the same value.
- A replay returns the persisted message and does not rebroadcast.
- Candidate apply accepts `Idempotency-Key`. The scope is `user:{candidate_id}:candidate_apply`, so different users cannot collide on the same client-generated key.
- The request hash includes operation, route `job_id`, cover letter, candidate note, and sorted document IDs. It excludes timestamps, tracing data, and header ordering.
- Exact replay returns the stored response with `Idempotency-Replayed: true` and creates no second application.
- Reusing the same scoped key with a different payload returns `409` with `code=idempotency_key_reused`.
- If the candidate already applied and uses a new key, the endpoint keeps the business conflict policy: `409` with `You have already applied to this job`. That deterministic response is stored for replay.
- Status values are database bounded to `processing`, `completed`, and `failed`.
- A normal successful apply keeps the reservation and application write in one transaction and commits the idempotency row as `completed` with the sanitized response body. Business conflicts are stored as completed replay records after rollback so the losing key is deterministic on retry.
- If a process dies before commit, PostgreSQL rolls back the uncommitted `processing` reservation. If a committed `processing` row exists and later expires, replay returns `409` with `code=idempotency_request_expired`; clients should retry with a new idempotency key after confirming the original request did not complete.
- Apply idempotency records expire after 7 days. There is no worker yet. The cleanup foundation is `cleanup_expired_terminal_idempotency_records(db)`, which deletes only expired terminal rows (`completed` or `failed`) and leaves active or abandoned `processing` rows for explicit conflict handling.
- Phase 2B workflow commands optionally accept `Idempotency-Key`. The scope is `{resource_type}:{resource_id}:{command}:actor:{actor_id}`, so one actor's retry cannot collide with another actor or command.
- Workflow command request hashes include the command, resource type, resource ID, and command payload including `expectedVersion`. Exact replay returns the stored response with `Idempotency-Replayed: true`; same scoped key with a different payload returns `409 idempotency_key_reused`.
- Workflow command idempotency is a retry guard, not an outbox. Successful commands now persist domain events through the Phase 2C outbox in the API transaction; production notification/cross-service transport integration remains future work.

## Phase 1.5 PostgreSQL Idempotency Proof

The PostgreSQL integration suite runs with `pytest -m postgres` and requires `POSTGRES_TEST_DATABASE_URL`. The test fixture resets the PostgreSQL `public` schema, applies real Alembic migrations through `head`, and sends concurrent HTTP requests through separate `TestClient(app)` instances. Each request uses the production `get_db` dependency, which means independent SQLAlchemy sessions and separate database connections.

The candidate apply reservation is an insert into `idempotency_records`. Correctness comes from the database unique constraint on `(scope, idempotency_key)`. There are no Python process locks, Redis locks, or Kubernetes affinity assumptions in this path.

The PostgreSQL suite proves:

- concurrent exact replay creates one `job_applications` row, one attachment row, one submitted history row, and one completed idempotency result;
- payload mismatch returns `409 idempotency_key_reused` and creates no second application;
- duplicate apply with different keys creates one application, persists the losing business conflict, and replays that conflict for the losing key;
- duplicate-conflict rollback leaves no partial application rows and the SQLAlchemy session remains usable.

CI has a separate `backend-postgres` job with a PostgreSQL service container. The standard backend job still uses SQLite for fast unit tests; PostgreSQL correctness is proved only by the marked integration job.

## Phase 2A Optimistic Concurrency

Phase 2A versioned roots are only:

- `job_postings`, owned by `job_postings.version`;
- `job_applications`, owned by `job_applications.version`.

Protected routes:

| Route | Operation | Root | `expectedVersion` location | Success response | Stale conflict |
| --- | --- | --- | --- | --- | --- |
| `PUT /hr/jobs/{id}` | Edit non-status job fields | Job | JSON body | Updated job with incremented `version` | `409 detail.code=stale_version` |
| `PATCH /hr/jobs/{id}/status` | Deprecated delegator to a named job command | Job | JSON body | Updated job with incremented `version` | `409 detail.code=stale_version` |
| `PATCH /hr/applications/{id}/status` | Deprecated delegator to an HR application command | Candidate application | JSON body | Updated application detail with incremented `version` and one history row | `409 detail.code=stale_version` |
| `PATCH /candidate/job-applications/{id}/withdraw` | Deprecated delegator to candidate withdraw command | Candidate application | JSON body | Updated application detail with incremented `version` and one history row | `409 detail.code=stale_version` |

Successful versioned mutation responses expose the new current `version`. Stale writes return:

```json
{
  "detail": {
    "code": "stale_version",
    "message": "The resource was changed by another request.",
    "resourceType": "job",
    "resourceId": 123,
    "expectedVersion": 3,
    "currentVersion": 4
  }
}
```

The service first attempts the conditional update. If no row is returned, it then classifies the failure as not found, forbidden, stale, or invalid transition. Current version is not returned to unauthorized callers.

Idempotency and optimistic concurrency solve different problems. Idempotency prevents duplicate execution of the same logical create command. Optimistic concurrency prevents a stale client from overwriting a newer mutation. A workflow may need both: for example, candidate apply uses idempotency for create/retry safety today and can later use versions for post-submit workflow commands.

## Phase 2B Explicit Workflow Commands

Phase 2B command endpoints are the only non-legacy status mutation surface for job and submitted-application workflows. Every command requires `expectedVersion`; successful commands increment the aggregate version exactly once. Optional `Idempotency-Key` support is available for exact command retries.

| Endpoint | Command | Allowed transition | Actor | Legacy route |
| --- | --- | --- | --- | --- |
| `POST /hr/jobs/{id}/publish` | `publish` | `draft` -> `published` | Owning HR | `PATCH /hr/jobs/{id}/status` target `published` when current state is `draft` |
| `POST /hr/jobs/{id}/close` | `close` | `published` -> `closed` | Owning HR | `PATCH /hr/jobs/{id}/status` target `closed` |
| `POST /hr/jobs/{id}/reopen` | `reopen` | `closed` -> `published` | Owning HR | `PATCH /hr/jobs/{id}/status` target `published` when current state is `closed` |
| `POST /hr/jobs/{id}/archive` | `archive` | `published` -> `closed` | Owning HR | none |
| `POST /hr/jobs/{id}/delete-draft` | `delete_draft` | `draft` with no applications -> hard-deleted | Owning HR | `DELETE /hr/jobs/{id}?expectedVersion=N` |
| `POST /hr/applications/{id}/advance` | `advance` | one approved stage forward using `targetStage` | Owning HR | `PATCH /hr/applications/{id}/status` for advance statuses |
| `POST /hr/applications/{id}/reject` | `reject` | active review states -> `rejected` | Owning HR | `PATCH /hr/applications/{id}/status` target `rejected` |
| `POST /candidate/job-applications/{id}/withdraw` | `withdraw` | active candidate states -> `withdrawn` | Owning candidate | `PATCH /candidate/job-applications/{id}/withdraw` |

Legacy routes remain for compatibility but are deprecated delegators. They set `Deprecation: true`, `Sunset: 2026-10-01`, and `X-Replaced-By` on normal responses and delegated command errors. They do not perform direct row mutation.

`PUT /hr/jobs/{id}` rejects a `status` field with `409 invalid_state_transition`; callers must use a command endpoint for workflow changes.

### Safe Delete And Archive

`DELETE /hr/jobs/{id}` is no longer an unconditional destructive route. The compatibility route requires query `expectedVersion` and delegates to `delete_draft`; it does not accept a request body for concurrency state.

Permanent deletion is allowed only when all conditions match in one database predicate:

- the job is owned by the authenticated HR user's company;
- the job is still `draft`;
- `job_postings.version == expectedVersion`;
- no `job_applications` rows reference the job.

Published jobs, closed jobs, and any job with application history must use `close` or `archive`. In Phase 2B, `archive` maps to `closed` because candidate discovery already filters to `published`, while HR history remains queryable.

## Affected Route Guarantees

| Resource | Operation | Storage | Conflict risk | Concurrency strategy | Idempotency mechanism | UI policy | Expected conflict response | Tests |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Job application | `POST /jobs/{job_id}/apply` | PostgreSQL `job_applications`, `job_application_documents`, `application_status_history`, `idempotency_records` | Duplicate submit, request retry, key reuse with different payload | Unique application constraint; unique `(scope, idempotency_key)`; one transaction for successful application plus completed idempotency result | `Idempotency-Key` header, 7-day retention, deterministic request hash | Pessimistic: disable submit until server confirms | `409` duplicate application, `409` `idempotency_key_reused`, `422` duplicate document IDs | `backend/tests/test_apply_idempotency.py`, `backend/tests/test_concurrency_phase1.py` |
| Job posting | `PUT /hr/jobs/{id}`, `POST /hr/jobs/{id}/publish`, `POST /hr/jobs/{id}/close`, `POST /hr/jobs/{id}/reopen`, `POST /hr/jobs/{id}/archive`, `POST /hr/jobs/{id}/delete-draft` | PostgreSQL `job_postings` | Lost update from two HR clients/pods, invalid lifecycle jump, unsafe hard delete | Conditional `UPDATE` or `DELETE` on owner, `version`, and command-specific state; success increments version once except draft hard delete | Optional `Idempotency-Key` for workflow commands | Pessimistic save/action controls; refresh on stale | `409 stale_version`, `409 invalid_state_transition`, `403` unauthorized, `404` not found | `backend/tests/test_optimistic_concurrency.py`, `backend/tests/test_optimistic_concurrency_postgres.py`, `backend/tests/test_workflow_commands.py` |
| Candidate application workflow | `POST /hr/applications/{id}/advance`, `POST /hr/applications/{id}/reject`, `POST /candidate/job-applications/{id}/withdraw` | PostgreSQL `job_applications`, `application_status_history` | Lost status transition, invalid lifecycle jump, duplicate history row | Conditional `UPDATE` on actor access, `version`, and allowed source states; history and update commit once | Optional `Idempotency-Key` for workflow commands | Pessimistic action controls; refresh on stale | `409 stale_version`, `409 invalid_state_transition`, `403` unauthorized, `404` not found | `backend/tests/test_optimistic_concurrency.py`, `backend/tests/test_optimistic_concurrency_postgres.py`, `backend/tests/test_workflow_commands.py` |

## State Transition Policy

Actual job states:

- `draft`
- `published`
- `closed`

Actual submitted-application states:

- `submitted`
- `under_review`
- `shortlisted`
- `interview`
- `offered`
- `rejected`
- `withdrawn`

Phase 2B command transition matrix:

| Aggregate | Current state | Command | Result state | Allowed actor |
| --- | --- | --- | --- | --- |
| Job | `draft` | `publish` | `published` | Owning HR |
| Job | `published` | `close` | `closed` | Owning HR |
| Job | `closed` | `reopen` | `published` | Owning HR |
| Job | `published` | `archive` | `closed` | Owning HR |
| Job | `draft` with no applications | `delete_draft` | hard-deleted | Owning HR |
| Application | `submitted` | `advance` to `under_review` | `under_review` | Owning HR |
| Application | `under_review` | `advance` to `shortlisted` | `shortlisted` | Owning HR |
| Application | `shortlisted` | `advance` to `interview` | `interview` | Owning HR |
| Application | `interview` | `advance` to `offered` | `offered` | Owning HR |
| Application | `submitted`, `under_review`, `shortlisted`, `interview` | `reject` | `rejected` | Owning HR |
| Application | `submitted`, `under_review`, `shortlisted`, `interview` | `withdraw` | `withdrawn` | Owning candidate |

No `archived` state is added in Phase 2B. `closed` is sufficient for current product semantics: candidate discovery already returns only `published` jobs, while owning HR users can still list and inspect closed jobs. A later lifecycle model can split `closed` and `archived` if the product needs separate retention or reporting behavior.

Each command must include `expectedVersion`, actor identity, and transition-specific fields such as rejection reason where needed.

## Transactional Outbox Policy

Phase 2C adds `outbox_events` and persists one canonical event envelope in the same database transaction as each successful selected workflow mutation. Phase 2C.5 selects Amazon SQS Standard as the production transport and runs a separate `backend-outbox-dispatcher` Kubernetes Deployment that sends committed outbox rows to the configured queue.

The accepted decision is documented in `docs/architecture/adr/ADR-001-production-event-transport.md`. Local development keeps the `logging` publisher. Tests may use the `recording` publisher. Production-like runtimes require `OUTBOX_PUBLISHER=sqs` and `OUTBOX_QUEUE_URL`; missing or unknown publisher configuration fails at dispatcher startup.

No affected Phase 2B workflow currently performs a direct email, notification, webhook, analytics, or chat side effect. The outbox currently establishes a reliable domain-event foundation. Document upload/delete and AI routes still perform direct storage/AI work, but those workflows are Phase 2D scope.

## Transactional Outbox Guarantee

- Atomic persistence: domain mutation, history/audit row when present, idempotency completion when present, and outbox insert commit or roll back together.
- Delivery: dispatcher delivery is at least once after commit.
- Event identity: every event has a UUID `eventId` generated before insertion.
- Duplicates: duplicate delivery is possible if a dispatcher publishes and dies before marking the event `PUBLISHED`.
- Consumer contract: consumers must deduplicate by `eventId` and persist their processed-event record with the consumer-side effect where practical.
- Ordering: no global ordering is promised. Later events for one aggregate are blocked while any earlier same-aggregate version is not `PUBLISHED`, including `DEAD`.
- Leases: dispatchers claim events with PostgreSQL `FOR UPDATE SKIP LOCKED`, set `locked_by`, `locked_at`, and `locked_until`, commit the claim, publish outside the DB transaction, then mark success or retry/dead in a short transaction.
- Retry: retryable failed publishes clear the lease, increment `attempts`, return the event to `PENDING`, and set `available_at` using exponential backoff with jitter.
- Dead letter: after `OUTBOX_MAX_ATTEMPTS`, or immediately for non-retryable transport failures, the event becomes `DEAD`; it is preserved until an operator requeues or inspects it.
- Transport boundaries: the database `DEAD` state is the producer-side dead-event store. The SQS DLQ is for downstream queue receive/consumer failures after a message has reached SQS.
- Cleanup: only old `PUBLISHED` rows are eligible for bounded cleanup. `PENDING`, `PROCESSING`, and `DEAD` are never automatically deleted.

HTTP idempotency, producer outbox delivery, and consumer idempotency are separate guarantees. HTTP idempotency prevents duplicate command execution for exact retries. The outbox prevents losing a committed domain event. Consumers still need their own `eventId` deduplication.

## Event Matrix

| Originating command | Event type | Aggregate | Aggregate version | Payload fields | Transaction boundary | Retry behavior | Expected consumers | Transport status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `POST /jobs/{id}/apply` | `application.submitted.v1` | `job_application` | created application version, currently `1` | `status`, `jobId`, `candidateUserId`, `attachedDocumentIds` | application row, attachments, submitted history, optional idempotency completion, outbox event | dispatcher retries only after commit | future notification/analytics/workflow consumers | SQS Standard in production; logging locally |
| `publish` | `job.published.v1` | `job` | new job version | `fromStatus`, `toStatus`, `companyId` | guarded job update and outbox event | dispatcher retries only after commit | future search/notification/analytics consumers | SQS Standard in production; logging locally |
| `close` | `job.closed.v1` | `job` | new job version | `fromStatus`, `toStatus`, `companyId` | guarded job update and outbox event | dispatcher retries only after commit | future search/notification/analytics consumers | SQS Standard in production; logging locally |
| `reopen` | `job.reopened.v1` | `job` | new job version | `fromStatus`, `toStatus`, `companyId` | guarded job update and outbox event | dispatcher retries only after commit | future search/notification/analytics consumers | SQS Standard in production; logging locally |
| `archive` | `job.archived.v1` | `job` | new job version | `fromStatus`, `toStatus`, `companyId` | guarded job update and outbox event | dispatcher retries only after commit | future retention/analytics consumers | SQS Standard in production; logging locally |
| `delete_draft` | `job.draft_deleted.v1` | `job` | terminal version `expectedVersion + 1` | `fromStatus`, `toStatus`, `companyId` | guarded draft delete and terminal outbox event | dispatcher retries only after commit | future audit/analytics consumers | SQS Standard in production; logging locally |
| `advance` | `application.advanced.v1` | `job_application` | new application version | `fromStatus`, `toStatus`, `jobId`, `candidateUserId` | guarded application update, status history, outbox event | dispatcher retries only after commit | future notification/analytics consumers | SQS Standard in production; logging locally |
| `reject` | `application.rejected.v1` | `job_application` | new application version | `fromStatus`, `toStatus`, `jobId`, `candidateUserId` | guarded application update, status history, outbox event | dispatcher retries only after commit | future notification/analytics consumers | SQS Standard in production; logging locally |
| `withdraw` | `application.withdrawn.v1` | `job_application` | new application version | `fromStatus`, `toStatus`, `jobId`, `candidateUserId` | guarded application update, status history, outbox event | dispatcher retries only after commit | future notification/analytics consumers | SQS Standard in production; logging locally |

Payload classification is whitelist-only operational metadata. Events do not include tokens, cookies, authorization headers, raw `Idempotency-Key`, password hashes, attachment bytes, resume contents, candidate emails, arbitrary request headers, free-form rejection reason text, or exception traces.

## Outbox Failure Matrix

| Failure | Behavior |
| --- | --- |
| DB mutation fails | No outbox row is inserted; the request returns the existing conflict/error behavior. |
| Event insert fails | The surrounding API transaction rolls back, including domain mutation, history row, and idempotency completion. |
| API pod dies before commit | PostgreSQL rolls back the mutation and outbox insert. |
| API pod dies after commit | The outbox row remains `PENDING`; a dispatcher can claim it. |
| Dispatcher dies before publish | Claimed row remains `PROCESSING` until `locked_until`, then another dispatcher may reclaim it. |
| Dispatcher dies after publish but before mark-published | Duplicate delivery is possible after lease expiry; consumers deduplicate by `eventId`. |
| Transport timeout or retryable failure | Attempts increments, lease clears, status returns to `PENDING`, and `available_at` is delayed with bounded exponential backoff and jitter. |
| Non-retryable transport failure | Attempts increments once, status becomes `DEAD`, and `last_error` stores a bounded message. Categories include `configuration_error`, `authentication_error`, `authorization_error`, and `invalid_event`. |
| Maximum attempts | Event becomes `DEAD`, preserving payload and bounded `last_error`. |
| Earlier same-aggregate event is `DEAD` | Later same-aggregate events are blocked until an operator requeues/resolves the dead event. |

## Outbox Operational Procedures

### Local Migration

```powershell
cd C:\disk D\Internship-Application\backend
.\.venv\Scripts\alembic.exe upgrade head
```

```bash
cd backend
alembic upgrade head
```

### Local Dispatcher

Run one dispatcher iteration with the local logging publisher:

```powershell
cd C:\disk D\Internship-Application\backend
$env:OUTBOX_PUBLISHER='logging'
.\.venv\Scripts\python.exe -m app.workers.outbox_dispatcher --once
```

Run the continuous dispatcher locally:

```powershell
cd C:\disk D\Internship-Application\backend
$env:OUTBOX_PUBLISHER='logging'
.\.venv\Scripts\python.exe -m app.workers.outbox_dispatcher
```

```bash
cd backend
OUTBOX_PUBLISHER=logging python -m app.workers.outbox_dispatcher --once
OUTBOX_PUBLISHER=logging python -m app.workers.outbox_dispatcher
```

### Production Queue And IAM

Provision the SQS Standard queue and DLQ with AWS CLI credentials for the target account:

```powershell
cd C:\disk D\Internship-Application
$env:AWS_REGION='ap-southeast-1'
.\scripts\aws\provision-outbox-sqs.ps1
```

```bash
cd /path/to/Internship-Application
AWS_REGION=ap-southeast-1 scripts/aws/provision-outbox-sqs.sh
```

The scripts create:

- main SQS Standard queue `internship-outbox-events`
- DLQ `internship-outbox-events-dlq`
- SQS-managed server-side encryption
- redrive policy with max receive count `5`
- output values for `OUTBOX_QUEUE_URL`, queue ARN, DLQ URL, and DLQ ARN

Attach the least-privilege policy shape in `k8s/eks/iam/outbox-dispatcher-sqs-policy.example.json` to the IRSA role referenced by `k8s/eks/serviceaccount.yaml`. The dispatcher needs `sqs:SendMessage` and `sqs:GetQueueAttributes` on the main queue. Do not place static AWS access keys in EKS Kubernetes secrets.

### Production Deployment

Set `OUTBOX_QUEUE_URL` in the generated `internship-secrets` Secret and deploy:

```bash
export BACKEND_IMAGE='123456789012.dkr.ecr.ap-southeast-1.amazonaws.com/internship-api:tag'
export CHAT_IMAGE='123456789012.dkr.ecr.ap-southeast-1.amazonaws.com/internship-chat:tag'
export SECRET_KEY='replace-me'
export DATABASE_URL='postgresql+psycopg2://user:password@rds-private-endpoint:5432/internship_tracker'
export REDIS_URL='rediss://default:password@elasticache-primary-endpoint:6379'
export AWS_REGION='ap-southeast-1'
export OUTBOX_QUEUE_URL='https://sqs.ap-southeast-1.amazonaws.com/123456789012/internship-outbox-events'
export IRSA_ROLE_ARN='arn:aws:iam::123456789012:role/internship-app-irsa'
scripts/k8s/deploy-eks.sh
```

`k8s/app/backend-outbox-dispatcher.yaml` runs `python -m app.workers.outbox_dispatcher` as a separate Deployment with one initial replica. Multiple replicas are safe because PostgreSQL row locks and leases coordinate claims; no leader election is required. Scale only after monitoring DB pool usage and SQS throttling.

### Dead-Event Operations

Inspect dead events:

```powershell
cd C:\disk D\Internship-Application\backend
.\.venv\Scripts\python.exe -m app.workers.outbox_admin list-dead --limit 50
```

Requeue one dead event:

```powershell
cd C:\disk D\Internship-Application\backend
.\.venv\Scripts\python.exe -m app.workers.outbox_admin requeue --event-id <event-id>
```

Clean old published events using the default 30-day retention:

```powershell
cd C:\disk D\Internship-Application\backend
.\.venv\Scripts\python.exe -m app.workers.outbox_admin cleanup-published --older-than-days 30 --batch-size 500
```

```bash
cd backend
python -m app.workers.outbox_admin list-dead --limit 50
python -m app.workers.outbox_admin requeue --event-id <event-id>
python -m app.workers.outbox_admin cleanup-published --older-than-days 30 --batch-size 500
```

The admin CLI validates event UUIDs, caps list output, and exits nonzero when an event cannot be requeued.

### Operational Metrics

- `outbox_events_enqueued_total`
- `outbox_events_claimed_total`
- `outbox_publish_total`
- `outbox_retry_total`
- `outbox_dead_total`
- `outbox_lease_reclaimed_total`
- `outbox_transport_error_total`
- `outbox_pending_events`
- `outbox_dead_events`
- `outbox_oldest_pending_age_seconds`
- `outbox_publish_duration_seconds`
- `outbox_dispatcher_heartbeat_timestamp`
- `outbox_last_successful_publish_timestamp`

Metrics use bounded labels: `event_family`, `outcome`, `publisher`, `error_category`, and `retryable`. They do not label by event ID, aggregate ID, actor ID, idempotency key, correlation ID, or exception message.

Structured transport logs include event ID, event type, aggregate type, aggregate ID, attempt, worker ID, publisher, outcome, and bounded error category. They do not log payload bodies, secrets, headers, tokens, or exception traces for normal publisher rejections.

Prometheus alert thresholds in `k8s/observability/prometheus-rules.yaml`:

- `outbox_dead_events > 0` for 5 minutes is critical.
- `outbox_oldest_pending_age_seconds > 300` for 5 minutes is warning.
- any `outbox_transport_error_total` rate over 5 minutes is warning.
- dispatcher heartbeat older than 120 seconds for 2 minutes is warning.

### Rollout Strategy

1. Apply database migrations through `backend-migration-job`.
2. Provision the SQS queue and DLQ, then attach the SQS send policy to the existing IRSA role.
3. Put `OUTBOX_QUEUE_URL` in `internship-secrets`.
4. Deploy API pods and `backend-outbox-dispatcher` with `OUTBOX_PUBLISHER=sqs`.
5. Start with one dispatcher replica.
6. Watch pending age, dead events, transport error categories, and SQS queue metrics.
7. Scale dispatcher replicas only if pending age grows and PostgreSQL/SQS capacity is healthy.
8. Keep consumers idempotent before attaching real downstream side effects.

## Async Processing Worker Policy

Phase 2D moves long-running AI and document processing out of API request handlers. The database-backed queue is `async_processing_jobs`; it is separate from `outbox_events` because these jobs are user-visible work with status, retries, result metadata, and source-version guards. The outbox remains the reliable domain-event transport foundation.

Implemented job types:

- `document_text_extraction`: extracts PDF text from an uploaded document and writes `document_texts`.
- `job_description_parse`: calls the AI provider for structured job criteria.
- `cv_parse`: extracts CV text if needed, calls the AI provider, and writes application CV parse data.
- `application_rerank`: calls the AI provider to rank completed CV parses against completed job criteria.

The API writes domain state and enqueues the processing job in the same database transaction. Workers claim rows with `FOR UPDATE SKIP LOCKED` on PostgreSQL, set a lease, commit the claim, then run storage/AI work outside the API request and outside long-lived domain transactions. A worker records terminal failures on the source resource only when the queued source version still matches the current resource version.

Affected route behavior:

- `POST /documents/{id}/extract-text` returns cached text with `200` when available, otherwise returns `202` plus `ProcessingJobRead`.
- `POST /hr/jobs/{id}/applicants/extract-text` returns cached rows and/or queued processing jobs; status is `202` if any job was queued.
- `POST /hr/jobs/{id}/parse` returns `202` with `{ job, processing_job }`.
- `POST /hr/applications/{id}/parse-cv` returns `202` with `{ application, processing_job }`.
- `POST /hr/jobs/{id}/rerank` returns `202` with `{ rerank_run, processing_job }`.
- `GET /processing-jobs/{id}` exposes job state to the owner, requester, or admin.

Run locally:

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.workers.processing_worker --once
.\.venv\Scripts\python.exe -m app.workers.processing_worker
```

```bash
cd backend
python -m app.workers.processing_worker --once
python -m app.workers.processing_worker
```

Kubernetes runs `k8s/app/backend-processing-worker.yaml` as a separate Deployment with two replicas, a metrics Service on port `9102`, an HPA, and a PDB. Local Compose also has a `processing-worker` service sharing the backend image and upload directory.

Operational metrics:

- `processing_jobs_enqueued_total`
- `processing_jobs_claimed_total`
- `processing_jobs_succeeded_total`
- `processing_jobs_failed_total`
- `processing_jobs_retried_total`
- `processing_jobs_lease_reclaimed_total`
- `processing_queue_depth`
- `processing_oldest_queued_age_seconds`
- `processing_job_duration_seconds`
- `processing_worker_heartbeat_timestamp`
- `ai_provider_duration_seconds`
- `ai_provider_failures_total`
- `document_processing_failures_total`

Alerts cover worker scrape failure, stale heartbeat, old queued jobs, terminal processing failures, and AI provider failures.

## Schema Changes Planned

Phase 1 required no PostgreSQL schema migration because the necessary duplicate-create constraints already existed for users, companies, job applications, and attachments.

Phase 1.5 migration:

- Add `idempotency_records` with `scope`, `idempotency_key`, `request_hash`, status/result fields, resource reference, timestamps, and `expires_at`.
- Add unique constraint `uq_idempotency_records_scope_key`.
- Rollback: dropping the table removes replay memory only; it does not remove submitted applications.

Phase 2A migration:

- Add `version integer not null default 1` to `job_postings`.
- Add `version integer not null default 1` to `job_applications`.
- Existing rows receive version `1`; downgrade drops only these two version columns.

Phase 2B migration impact:

- No PostgreSQL migration is required for explicit workflow commands; the Phase 2A version columns are reused.
- No new `archived` status is added. `archive` maps to `closed` until a separate lifecycle model is justified.

Phase 2C migration:

- Add `outbox_events` with bounded statuses `PENDING`, `PROCESSING`, `PUBLISHED`, and `DEAD`.
- Add unique `deduplication_key` and indexes for claimable lookup, expired leases, aggregate inspection, published cleanup, and dead-event inspection.
- Downgrade drops only `outbox_events`; downgrading discards unpublished event records and does not alter submitted applications or workflow states.

Phase 2D migration:

- Add `async_processing_jobs` with bounded statuses `queued`, `running`, `succeeded`, `failed`, and `cancelled`.
- Add unique `deduplication_key`, owner/requester references, related/source entity references, source version/checksum fields, JSON input/result payloads, attempts, leases, and indexes for claiming and status inspection.
- Downgrade drops only `async_processing_jobs`; downgrading loses unprocessed job records but does not drop existing document text, AI parse fields, outbox rows, or application/job state.

Phase 2D migrations still planned:

- Add soft-delete fields to saved tracker applications or split saved trackers from submitted applications if tracker versioning is selected later.

Phase 3 migrations:

- Add document upload session/status fields.

## Implementation Plan

### Phase 1 - Data Integrity

- Implemented: backend rollback-plus-409 handling for duplicate register, company create, and candidate apply.
- Implemented: backend conflict metrics `db_conflict_total` and `unique_violation_total`.
- Implemented: bounded SQLAlchemy pool settings for non-SQLite deployments.
- Implemented: DynamoDB conditional create helper and atomic update helper.
- Implemented: chat `clientMessageId` idempotency for REST and Socket.IO sends.
- Implemented: no duplicate broadcast on idempotency replay.
- Partially implemented: atomic read markers and group member add.

### Phase 1.5 - Candidate Apply Idempotency

- Implemented: `Idempotency-Key` support for candidate apply without breaking no-header clients.
- Implemented: persisted idempotency records scoped to the authenticated candidate and apply operation.
- Implemented: exact replay returns the stored response and `Idempotency-Replayed: true`.
- Implemented: same key with different payload returns `409 idempotency_key_reused`.
- Implemented: duplicate application with a different key remains a `409` business conflict and is replayable for that key.
- Implemented: bounded metrics for reservation, replay, mismatch, duplicate conflict, and execution failure.
- Implemented: PostgreSQL integration tests with real migrations and separate connections.
- Implemented: bounded status values and expired terminal-record cleanup service foundation.
- Not implemented: cleanup worker for expired idempotency records.

### Phase 2A - Optimistic Concurrent Updates

- Implemented: version columns on `job_postings` and `job_applications`.
- Implemented: read schemas expose `version` for jobs, job summaries, application summaries, and application details.
- Implemented: `expectedVersion` is required for HR job edits, HR job status changes, HR application status changes, and candidate withdrawal.
- Implemented: protected updates use database conditional writes and increment version exactly once on success.
- Implemented: stale conflicts return stable `409 detail.code=stale_version` with current version for authorized callers.
- Implemented: application status updates and history writes share one transaction.
- Superseded in Phase 2B: generic status routes remain only as deprecated delegators.

### Phase 2B - Explicit Workflow Commands

- Implemented: named job commands for publish, close, reopen, archive, and delete-draft.
- Implemented: named application commands for HR advance/reject and candidate withdraw.
- Implemented: `PUT /hr/jobs/{id}` rejects status changes so it cannot bypass command validation.
- Implemented: legacy PATCH/DELETE routes are deprecated delegators with replacement headers.
- Implemented: safe delete/archive policy: hard delete only draft jobs with no applications; active and historical jobs close/archive.
- Implemented: optional `Idempotency-Key` support for workflow command retries.
- Implemented: bounded `workflow_command_total` metrics labeled by resource type, command, and outcome.
- Superseded in Phase 2C: successful commands now persist outbox events in the same transaction.
- Superseded in Phase 2E: maintained frontend workflow actions now call explicit command routes.
- Superseded in Phase 2D: external AI/document processing is queued for worker execution.

### Phase 2C - Transactional Outbox

- Implemented: `outbox_events` migration and SQLAlchemy model.
- Implemented: canonical versioned event envelope and whitelist payload builders.
- Implemented: events for candidate apply and Phase 2B job/application workflow commands.
- Implemented: outbox insert inside the caller-owned domain transaction; enqueue never commits independently.
- Implemented: dispatcher entrypoint `python -m app.workers.outbox_dispatcher` with `--once`, continuous mode, configurable batch/poll/lease/retry settings, and graceful SIGTERM handling.
- Implemented: PostgreSQL `FOR UPDATE SKIP LOCKED` claiming with leases, expired-lease recovery, retry/dead-letter state transitions, metrics, and structured logs.
- Implemented: per-aggregate ordering gate where earlier non-`PUBLISHED` events block later same-aggregate versions.
- Implemented in Phase 2C.5: SQS Standard publisher adapter, production publisher fail-fast configuration, Kubernetes dispatcher Deployment, SQS queue/DLQ provisioning scripts, IRSA policy template, admin CLI, transport metrics, and alerts.
- Not implemented: real downstream notification/search/analytics/document/AI consumers.

### Phase 2D - Async Processing Workers

- Implemented: `async_processing_jobs` migration and SQLAlchemy model.
- Implemented: API routes enqueue document extraction, job parsing, CV parsing, and reranking jobs instead of running provider calls in request handlers.
- Implemented: source revision guards for job parsing, CV parsing, and reranking so stale worker results do not overwrite newer user changes.
- Implemented: processing worker entrypoint `python -m app.workers.processing_worker` with `--once`, continuous polling, leases, retry/backoff, and graceful SIGTERM handling.
- Implemented: worker metrics, queue-depth gauges, provider/document failure metrics, Kubernetes Deployment, ServiceMonitor, HPA, PDB, and alerts.
- Partial: document processing covers PDF text extraction; upload sessions, antivirus scanning, and richer document pipeline states remain future work.
- Still synchronous by design for now: `/applications/{id}/ai/analyze` and interview-question generation use local CPU helpers, not the external AI provider.

### Phase 2E - Frontend Optimistic Workflow UX

- Implemented: maintained frontend workflow actions use explicit command endpoints instead of deprecated PATCH/DELETE routes.
- Implemented: candidate apply and workflow commands send stable client-generated `Idempotency-Key` values per logical action.
- Implemented: job/application commands send the loaded resource `version` as `expectedVersion` and reconcile returned versions into local state.
- Implemented: stale-version and invalid-transition UX refreshes latest server state without silently overwriting job-edit draft input.
- Implemented: job workflow UI renders only valid publish, close, reopen, archive, and delete-draft commands for the current job state.
- Implemented: HR application UI advances one bounded stage at a time and rejects only from active states.
- Partial: there is no existing frontend E2E harness or package-level frontend test script; Phase 2E adds dependency-free Node contract tests for API/error behavior and validates with Vite build.

### Phase 3 - Reliability

- Add independent downstream consumers and consider EventBridge fan-out when more than one real consumer group exists.

### Phase 4 - Kubernetes Scaling

- Add metrics-based worker scaling.
- Revisit backend pool settings against real PostgreSQL max connections and consider PgBouncer.
- Keep REST non-sticky; keep chat affinity only if transport requires it.

## Files Changed In Phase 1

- `backend/app/core/config.py`
- `backend/app/core/metrics.py`
- `backend/app/db/database.py`
- `backend/app/db/conflicts.py`
- `backend/app/db/models.py`
- `backend/app/db/models.pyi`
- `backend/app/services/idempotency_service.py`
- `backend/alembic/versions/0004_idempotency_records.py`
- `backend/app/routers/auth.py`
- `backend/app/routers/companies.py`
- `backend/app/routers/jobs.py`
- `backend/app/routers/platform_helpers.py`
- `backend/tests/test_concurrency_phase1.py`
- `backend/tests/test_apply_idempotency.py`
- `chat-service/lib/dynamo.js`
- `chat-service/src/metrics.js`
- `chat-service/repositories/chatRepository.js`
- `chat-service/controller/messageController.js`
- `chat-service/controller/groupController.js`
- `chat-service/server.js`
- `chat-service/tests/chatRepository.concurrency.test.js`

## Files Changed In Phase 1.5 Hardening And Phase 2A

Phase 1.5 hardening:

- `backend/pyproject.toml`
- `backend/tests/conftest.py`
- `.github/workflows/ci.yml`
- `scripts/ci/required_gate.py`
- `backend/alembic/versions/0005_idempotency_status_check.py`
- `backend/app/services/idempotency_service.py`
- `backend/tests/test_apply_idempotency_postgres.py`
- `backend/tests/test_idempotency_cleanup.py`

Phase 2A optimistic concurrency:

- `backend/alembic/versions/0006_job_application_versions.py`
- `backend/app/core/metrics.py`
- `backend/app/db/models.py`
- `backend/app/db/models.pyi`
- `backend/app/db/schemas.py`
- `backend/app/routers/candidate.py`
- `backend/app/routers/hr.py`
- `backend/app/routers/jobs.py`
- `backend/app/routers/platform_helpers.py`
- `backend/app/services/optimistic_concurrency.py`
- `backend/tests/test_optimistic_concurrency.py`
- `backend/tests/test_optimistic_concurrency_postgres.py`

Phase 2B explicit workflow commands:

- `backend/app/core/metrics.py`
- `backend/app/db/schemas.py`
- `backend/app/routers/candidate.py`
- `backend/app/routers/hr.py`
- `backend/app/services/optimistic_concurrency.py`
- `backend/app/services/workflow_commands.py`
- `backend/app/services/workflow_idempotency.py`
- `backend/tests/test_optimistic_concurrency.py`
- `backend/tests/test_optimistic_concurrency_postgres.py`
- `backend/tests/test_platform_two_sided.py`
- `backend/tests/test_workflow_commands.py`

Phase 2C transactional outbox:

- `backend/alembic/versions/0007_outbox_events.py`
- `backend/app/core/config.py`
- `backend/app/core/metrics.py`
- `backend/app/db/models.py`
- `backend/app/db/models.pyi`
- `backend/app/routers/jobs.py`
- `backend/app/routers/hr.py`
- `backend/app/services/outbox.py`
- `backend/app/services/outbox_publishers.py`
- `backend/app/services/workflow_commands.py`
- `backend/app/workers/__init__.py`
- `backend/app/workers/outbox_dispatcher.py`
- `backend/tests/test_outbox_events.py`
- `backend/tests/test_outbox_postgres.py`

Phase 2C.5 production event transport:

- `backend/app/services/outbox_publishers.py`
- `backend/app/workers/outbox_admin.py`
- `backend/app/workers/outbox_dispatcher.py`
- `backend/tests/test_outbox_admin.py`
- `backend/tests/test_outbox_publishers.py`
- `docs/architecture/adr/ADR-001-production-event-transport.md`
- `docs/architecture/event-consumer-contract.md`
- `k8s/app/backend-outbox-dispatcher.yaml`
- `k8s/eks/iam/outbox-dispatcher-sqs-policy.example.json`
- `scripts/aws/provision-outbox-sqs.ps1`
- `scripts/aws/provision-outbox-sqs.sh`

Phase 2D async processing workers:

- `backend/alembic/versions/0008_async_processing_jobs.py`
- `backend/app/core/config.py`
- `backend/app/core/metrics.py`
- `backend/app/db/models.py`
- `backend/app/db/models.pyi`
- `backend/app/db/schemas.py`
- `backend/app/main.py`
- `backend/app/routers/documents.py`
- `backend/app/routers/hr.py`
- `backend/app/routers/jobs.py`
- `backend/app/routers/processing_jobs.py`
- `backend/app/services/document_text_service.py`
- `backend/app/services/processing_executors.py`
- `backend/app/services/processing_jobs.py`
- `backend/app/workers/processing_worker.py`
- `backend/tests/test_ai_recruitment.py`
- `backend/tests/test_processing_jobs.py`
- `docker-compose.yml`
- `.env.example`
- `backend/.env.example`
- `k8s/app/backend-processing-worker.yaml`
- `k8s/app/autoscaling.yaml`
- `k8s/app/configmap.yaml`
- `k8s/eks/configmap.yaml`
- `k8s/eks/secret.example.yaml`
- `k8s/observability/service-monitors.yaml`
- `k8s/observability/prometheus-rules.yaml`
- `scripts/k8s/deploy-local.ps1`
- `scripts/k8s/deploy-local.sh`
- `scripts/k8s/deploy-eks.sh`

## Required Tests

- Backend duplicate register returns 409.
- Backend duplicate company create returns 409.
- Backend duplicate apply returns 409 and leaves one job application.
- Backend duplicate document IDs in apply return 422.
- First idempotent apply creates one application and one completed idempotency record.
- Exact idempotent replay returns the same response and creates no second application.
- Same key with a different payload returns 409 `idempotency_key_reused`.
- Concurrent identical idempotent apply requests create exactly one application and one replayed response.
- Duplicate application with a different key preserves the existing 409 policy and stores that response for replay.
- Stored response excludes sensitive document storage fields.
- Idempotency metrics use bounded labels and do not expose raw keys.
- PostgreSQL idempotency tests prove concurrent exact replay, payload mismatch, replayable business duplicate, and rollback behavior with real migrations.
- Job update requires `expectedVersion`, increments version once, rejects stale writes, and exposes the new version.
- Application status updates require `expectedVersion`, increment version once, write exactly one history row on success, and write no history row on stale conflict.
- PostgreSQL concurrent job update permits exactly one writer and leaves final version `2`.
- PostgreSQL concurrent application transition permits exactly one writer and one transition history row.
- Stale application updates can fetch latest state and retry with the latest version.
- Optimistic concurrency metrics use bounded labels.
- Job workflow commands publish, close, reopen, archive, and delete-draft enforce allowed source states.
- `PUT /hr/jobs/{id}` rejects status changes instead of bypassing commands.
- Deprecated HR job status PATCH, HR application status PATCH, candidate withdraw PATCH, and HR job DELETE delegate to command helpers and emit deprecation headers on success and delegated errors.
- Safe draft delete permanently deletes only owned draft jobs with no applications and matching version.
- Active or historical jobs cannot be hard-deleted; archive/close preserves application history.
- Application advance/reject/withdraw commands write exactly one status-history row on success and none on stale or invalid transitions.
- Workflow command idempotency replays exact retries and rejects scoped key reuse with different payloads.
- Workflow command metrics use bounded labels for resource type, command, and outcome.
- Successful candidate apply creates one `application.submitted.v1` outbox event in the same transaction.
- Exact candidate-apply idempotency replay, key mismatch, duplicate application conflict, stale writes, invalid transitions, unauthorized writes, and validation failures create no additional outbox events.
- Job commands create `job.published.v1`, `job.closed.v1`, `job.reopened.v1`, `job.archived.v1`, and `job.draft_deleted.v1` with the resulting aggregate version; draft-delete uses terminal version `expectedVersion + 1`.
- Application commands create `application.advanced.v1`, `application.rejected.v1`, and `application.withdrawn.v1` with bounded `fromStatus` and `toStatus`.
- Forced outbox insert failure rolls back the domain mutation and history row.
- Outbox deduplication key reuse is safe through the service and database-rejected when manually duplicated.
- Dispatcher `--once` publishes available events, marks `PUBLISHED`, clears leases, retries failures with bounded backoff, and marks `DEAD` after max attempts.
- Dispatcher marks non-retryable transport failures `DEAD` immediately with one attempt.
- SQS publisher sends the canonical event envelope and bounded message attributes using Botocore Stubber tests.
- SQS publisher classifies throttling as retryable and configuration/authentication/authorization/invalid-event failures as non-retryable.
- Publisher selection allows local logging, allows recording only in test, requires SQS configuration in production, and rejects unknown publishers.
- Admin CLI lists bounded dead events, validates requeue UUIDs, requeues one dead event, and cleans only old `PUBLISHED` rows.
- PostgreSQL outbox tests prove multiple workers claim distinct events, non-expired leases block reclaim, expired leases are reclaimable, same-aggregate ordering blocks later versions, and a dead earlier event blocks later aggregate events until operator resolution.
- Document text extraction endpoints return `202` processing jobs when extraction is not cached and return cached text with `200` when already succeeded.
- HR applicant bulk text extraction enqueues one processing job per uncached CV and preserves the original HR job ID in the response.
- Manual HR job parse, CV parse, and rerank routes return `202` with a processing job instead of scheduling FastAPI background tasks.
- Candidate apply creates the application, outbox event, and CV parse processing job in the same request transaction.
- Processing job status is visible only to the owner, requester, or admin.
- Processing workers claim available jobs with leases, reclaim expired leases, retry retryable failures, and mark terminal failures after max attempts.
- Processing executors reject stale source revisions and leave newer job/application parse state untouched.
- Processing worker `--once` can execute a queued job and mark it succeeded.
- Frontend command API tests prove explicit command endpoint coverage, `expectedVersion`, `Idempotency-Key`, replay parsing, normalized mutation errors, and no maintained deprecated workflow route usage.
- Chat duplicate `clientMessageId` stores one message and replays the existing item.
- Chat concurrent group member appends preserve both members.
- Chat repeated group seen update stores one read marker.

Run:

```powershell
cd backend
python -m pytest tests/test_concurrency_phase1.py
python -m pytest tests/test_apply_idempotency.py
python -m pytest tests/test_optimistic_concurrency.py
python -m pytest tests/test_workflow_commands.py
python -m pytest tests/test_outbox_events.py
python -m pytest tests/test_outbox_publishers.py tests/test_outbox_admin.py
python -m pytest tests/test_processing_jobs.py tests/test_ai_recruitment.py
$env:POSTGRES_TEST_DATABASE_URL='postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/internship_tracker'
$env:DATABASE_URL=$env:POSTGRES_TEST_DATABASE_URL
python -m pytest -m postgres --no-cov
python -m app.workers.outbox_dispatcher --once
python -m app.workers.outbox_admin list-dead --limit 50
python -m app.workers.processing_worker --once

cd ..\chat-service
npm test -- --run tests/chatRepository.concurrency.test.js
```

Frontend:

```powershell
cd frontend
node --test src\api\workflowCommands.test.mjs
npm run build
```

## Migration And Rollback

- Apply `0004_idempotency_records` before rolling out clients that send `Idempotency-Key`.
- Apply `0005_idempotency_status_check` to bound idempotency status values.
- Apply `0006_job_application_versions` before rolling out clients that call protected job/application mutation routes with `expectedVersion`.
- Rolling back this migration disables persisted apply replay but does not affect existing `job_applications`.
- Rolling back `0006` removes only `job_postings.version` and `job_applications.version`; protected routes must be rolled back with it because they require the columns.
- Candidate apply remains backward compatible for clients that do not send `Idempotency-Key`.
- Phase 2B command routes require no new migration beyond Phase 2A. Rollback can restore direct generic PATCH behavior only if the old route code and clients are rolled back together.
- Apply `0007_outbox_events` before rolling out Phase 2C event emission.
- Rolling back `0007` drops only `outbox_events`; downgrading discards unpublished event records and should not be done while dispatchers or consumers rely on them.
- Roll out `backend-outbox-dispatcher` only after `OUTBOX_QUEUE_URL` and IRSA SQS permissions are configured in the target cluster.
- If the SQS adapter must be rolled back, first scale `backend-outbox-dispatcher` to zero, keep API event inserts enabled, then redeploy a fixed dispatcher. Do not switch production to the logging or recording publisher.
- Apply `0008_async_processing_jobs` before rolling out APIs that return processing job IDs or workers that claim jobs.
- Roll out `backend-processing-worker` after the API and migration complete; API requests can safely accumulate queued jobs while the worker is stopped.
- If Phase 2D must be rolled back, first scale `backend-processing-worker` to zero, then roll back API code that enqueues/returns processing jobs, then downgrade `0008`. Downgrading loses queued/running/failed processing job history, so export rows first if operators need a forensic record.
- Protected Phase 2A/2B mutation routes are not backward compatible for missing `expectedVersion`; missing values return request validation errors.
- Legacy `DELETE /hr/jobs/{id}` now requires query `expectedVersion`; older clients that called unconditional DELETE must migrate to `POST /hr/jobs/{id}/delete-draft` for draft deletion or `POST /hr/jobs/{id}/archive` for retention.
- If rollback is needed after clients depend on replay, expect retries to fall back to the duplicate-application `409` policy.

## Guarantee Classes

- Database enforced: unique user email, unique company owner, unique `(job_posting_id, candidate_user_id)`, unique `(scope, idempotency_key)`, unique attached document per application, version-predicated job/application updates, state-predicated workflow command updates, unique outbox and processing job deduplication keys, and PostgreSQL row-lock/lease claiming.
- Application enforced: deterministic apply and workflow request hashes, idempotency replay/mismatch behavior, conflict response mapping, no duplicate replay side effects, stale-version classification after zero-row conditional updates, command transition matrix, safe delete/archive policy, event payload whitelist, retry/dead-letter policy, per-aggregate outbox ordering gate, processing job source-version checks, and bounded processing error categories.
- Client assisted: client-generated `Idempotency-Key` for candidate apply and workflow commands, `clientMessageId` for chat, and current `version` echoed back as `expectedVersion` for protected mutations.
- Eventually consistent: outbox dispatch is at least once, not exactly once; consumers must deduplicate by `eventId`.

## Risks And Remaining Verification

- PostgreSQL integration tests reset the `public` schema and are intended for disposable test databases only.
- Expired terminal idempotency records have a cleanup service foundation but no scheduled cleanup worker yet.
- Expired `processing` idempotency rows are not reclaimed by a lease system; later requests receive `409 idempotency_request_expired`.
- Maintained frontend code has migrated off deprecated workflow PATCH/DELETE routes, but older deployed clients may still call backend compatibility routes until they are retired.
- Frontend command UX is implemented for maintained pages, but E2E browser coverage is still pending because no existing frontend E2E harness is configured.
- Production event delivery is not complete in a target AWS account until the SQS queue/DLQ exist, `OUTBOX_QUEUE_URL` is present in `internship-secrets`, and the IRSA role has the SQS send policy attached.
- Production AI processing is not complete until `AI_SERVICE_BASE_URL` resolves from the worker pods and any required `AI_SERVICE_API_KEY` is present in `internship-secrets`.
- Dead earlier events block later same-aggregate events until an operator requeues/resolves the dead event.
- Downgrading `0007_outbox_events` loses unpublished events.
- Downgrading `0008_async_processing_jobs` loses queued/running/failed processing job records.
- Dispatchers can deliver duplicates when a worker publishes and dies before marking `PUBLISHED`; consumers must deduplicate by `eventId`.
- Workers can execute a job more than once after lease expiry; result application is guarded by deduplication keys and source versions, while external AI providers should tolerate duplicate calls.
- Do not run dispatchers inside API pods or deploy the local logging or recording publisher for production delivery.
- Do not run processing workers inside API pods; scale the separate worker Deployment and monitor queue age, provider failures, and heartbeat freshness.
- SQS Standard can redeliver and can reorder messages at the transport layer; consumer idempotency and stale-version handling are required.
- `archive` currently maps to `closed`; a future product requirement for separate retention/reporting semantics will need a distinct state and migration.
- DynamoDB email/username uniqueness is still application-level scanning because the current table design has only `_id` as a key.
- Group member removal still needs a stronger membership item model or transactional pattern.
- Documents still support local storage in development and are not yet modeled as upload sessions with antivirus scanning.
- Candidate-owned `/applications/{id}/ai/analyze` and interview questions remain synchronous local helper endpoints; external AI-backed job/CV/rerank flows are queued.
