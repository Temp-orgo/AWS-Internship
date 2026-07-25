# Event Consumer Contract

This contract applies to domain events dispatched from the backend transactional
outbox to the production SQS Standard queue.

## Envelope

Every message body is a JSON object:

```json
{
  "eventId": "uuid",
  "eventType": "application.submitted.v1",
  "schemaVersion": 1,
  "occurredAt": "2026-07-22T00:00:00Z",
  "aggregate": {
    "type": "job_application",
    "id": "42",
    "version": 1
  },
  "command": {
    "name": "submit",
    "causationId": "uuid"
  },
  "correlationId": "uuid-or-null",
  "data": {}
}
```

SQS message attributes include `eventId`, `eventType`, `schemaVersion`,
`aggregateType`, `aggregateId`, and `correlationId` when present. Consumers must
read the JSON body as the source of truth.

## Delivery Semantics

- Delivery is at least once.
- Duplicate messages are expected after retries, dispatcher restarts, SQS
  redelivery, or consumer failures.
- Consumers must store processed `eventId` values and make handling idempotent.
- Consumers must not rely on global ordering.
- For one aggregate, the producer dispatches lower aggregate versions before
  higher versions. SQS Standard can still redeliver duplicates or reorder at the
  transport layer, so consumers should ignore or defer stale aggregate versions
  according to their own state model.

## Versioning

- `eventType` is versioned with a suffix such as `.v1`.
- `schemaVersion` is the envelope schema version.
- Additive `data` fields are allowed within the same event version.
- Removing or changing the meaning of an existing field requires a new event
  type version.
- Consumers should ignore unknown fields.

## Failure Handling

Producer transport failures are handled by the outbox dispatcher before the
message reaches SQS. Consumer processing failures are owned by the consumer group
and by the SQS queue redrive policy.

Consumers should:

- Use the SQS message receipt handle only for transport acknowledgement.
- Delete messages only after durable consumer-side work and `eventId`
  deduplication state are committed.
- Treat poison messages as consumer dead-letter events after bounded retries.
- Never log full message bodies if they may contain future sensitive fields.

## Current Events

| Event type | Aggregate type | Key data fields |
| --- | --- | --- |
| `application.submitted.v1` | `job_application` | `status`, `jobId`, `candidateUserId`, `attachedDocumentIds` |
| `application.advanced.v1` | `job_application` | `fromStatus`, `toStatus`, `jobId`, `candidateUserId` |
| `application.rejected.v1` | `job_application` | `fromStatus`, `toStatus`, `jobId`, `candidateUserId` |
| `application.withdrawn.v1` | `job_application` | `fromStatus`, `toStatus`, `jobId`, `candidateUserId` |
| `job.published.v1` | `job` | `fromStatus`, `toStatus`, `companyId` |
| `job.closed.v1` | `job` | `fromStatus`, `toStatus`, `companyId` |
| `job.reopened.v1` | `job` | `fromStatus`, `toStatus`, `companyId` |
| `job.archived.v1` | `job` | `fromStatus`, `toStatus`, `companyId` |
| `job.draft_deleted.v1` | `job` | `fromStatus`, `toStatus`, `companyId` |
