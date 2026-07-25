# ADR-001: Production Event Transport

Status: Accepted

Date: 2026-07-22

## Context

Phase 2C introduced a transactional PostgreSQL outbox. Events are inserted in the
same database transaction as selected workflow mutations and later claimed by
dispatcher workers with row locks and leases.

The repository targets AWS/EKS for production and kind for local Kubernetes. AWS
SDK usage already exists through backend `boto3/botocore` for S3 and chat-service
AWS SDK v3 for DynamoDB. Infrastructure is managed with raw Kubernetes YAML and
deployment scripts; no Terraform, CloudFormation, CDK, or LocalStack event
transport support exists in the repository.

The current concrete production need is one logical outbox destination. Future
notification, search, analytics, document, or AI consumers may require independent
fan-out, but those consumers do not exist in Phase 2C.5. Strict FIFO is not a
product requirement. Same-aggregate ordering is enforced before transport by the
outbox claim query.

## Decision

Use Amazon SQS Standard as the Phase 2C.5 production outbox transport.

The backend dispatcher sends the canonical event envelope to one configured SQS
Standard queue using the AWS default credential chain. In EKS, credentials come
from the existing IRSA service account mechanism. Static AWS keys are not added
to Kubernetes manifests.

Local development keeps `OUTBOX_PUBLISHER=logging`. Tests may use
`OUTBOX_PUBLISHER=recording`. Production-like runtimes require
`OUTBOX_PUBLISHER=sqs` and `OUTBOX_QUEUE_URL`; missing or unknown publisher
configuration fails at dispatcher startup.

## Consequences

- Delivery is at least once, not exactly once.
- Consumers must deduplicate by `eventId`.
- SQS Standard does not guarantee global FIFO ordering.
- Same-aggregate ordering remains a producer-side database guarantee before send.
- Non-retryable transport failures such as bad queue URL, invalid event message,
  authentication, or authorization errors are moved to the internal `DEAD` state
  immediately after the failed publish attempt.
- Retryable transport failures such as throttling, timeouts, connection errors,
  and service unavailability are retried with bounded exponential backoff until
  `OUTBOX_MAX_ATTEMPTS`.
- If multiple independent production consumers become real requirements,
  migrate to EventBridge with one SQS queue per consumer group, preserving the
  same event envelope and consumer idempotency contract.

## Alternatives Considered

- EventBridge plus SQS: better for fan-out, but premature while there is only one
  concrete destination and no production consumers in this phase.
- SQS FIFO: unnecessary because strict FIFO is not required, and FIFO throughput
  and message-group design would add constraints before a real consumer contract
  needs them.
- Kafka/RabbitMQ/Celery/BullMQ: not present in the production infrastructure
  surface and would introduce a larger operational dependency for this phase.
