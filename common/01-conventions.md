# 01: Common Conventions

These rules apply to **every** operation in this contract unless an operation says otherwise.

## 1. Transport and endpoints

**Every request, response and event between CP and PP is a Kafka message.** There is no partner REST, webhook or WebSocket API (`INT-U01` to `INT-U03`; Common Req. §7: Ultimo integration uses Kafka request/response instead of duplicate REST implementations).

| Component | Environment | Address |
|---|---|---|
| Kafka broker | Deployed (Machine 4, DEP-U04) | `kafka.<squad>.roomscanner.local:9093` (SASL_SSL) |
| Kafka broker | Local development | `localhost:9092` (PLAINTEXT on a developer machine only; the security rules in §4 and `04-kafka.md` §6 apply to the deployed broker) |

**Subsystem architectures (Common Req. §5, chosen independently per team):**

| Team | Frontend | Backend |
|---|---|---|
| Provider Portal (PP) | **Ultimo**: headless components (`FE-U01`, `FE-U02`) | **Ultimo**: microservices (`BE-U01`–`BE-U09`) |
| Customer Portal (CP) | **Ultimo**: headless components (`FE-U01`, `FE-U02`) | **Medium**: modular monolith (`BE-M01`–`BE-M08`) |

Frontends never call the partner subsystem. Each frontend talks only to its own backend over that backend's REST API, and the backends talk to each other only through the Kafka topics in this contract.

- PP's own frontend reaches PP's microservices through PP's API Gateway, service discovery and circuit breaker (`BE-U05` to `BE-U08`). Those routes are PP-internal and not part of this contract.
- CP runs its Kafka producers and consumers directly inside each of its 6 partner-facing business modules (`SearchModule`, `MembershipModule`, `EventModule`, `RatingModule`, `BookingModule`, `PaymentModule`) under `api/external/partner/kafka/*` (`kafka/request` and `kafka/listen`). Cross-module in-process calls use `IPaymentExternalService`, `IRatingExternalService`, `IBookingExternalService`, and `IMembershipExternalService`.
- **Images and logos:** `logoUrl`, `thumbnailUrl` and `imageUrls` are public static file URLs hosted by PP (`https://cdn.<squad>.roomscanner.local/...`). CP's frontend loads them directly as images. This is static file hosting, not a partner API: the URLs carry no credentials and return no private data (D-16).

## 2. Data formats

| Concern | Rule | Example |
|---|---|---|
| Encoding | UTF-8 JSON message values | |
| Field naming | `camelCase` | `checkInDate` |
| Identifiers | UUID v4 strings (lower-case, hyphenated). Clients must treat them as opaque. Human-readable codes such as `bookingCode` are separate fields. | `"7c1f6d0e-3b7a-4a8e-9f0d-2a6b1c9e4f11"` |
| Stay dates | ISO-8601 calendar date, interpreted in the **branch's local time zone** | `"2027-04-10"` |
| Timestamps | ISO-8601 UTC with `Z` (optional `.SSS` milliseconds accepted by both subsystems) | `"2026-11-20T11:00:00Z"` or `"2027-02-15T10:00:00.000Z"` |
| Money | `Money` object, amount in **minor units** (integer), ISO-4217 currency. This avoids floating-point rounding. | `{ "amountMinor": 9000, "currency": "USD" }` = USD 90.00 |
| Country | ISO 3166-1 alpha-2 | `"VN"` |
| Email | Partner snapshots use an email string. For **local registration**, additionally enforce `< 255` characters, one `@`, alphanumeric/`-`/`_` local part and dot-separated domain labels with at least one dot (PP-REG-M02, CP-REG-M02). SSO registration is exempt from that local validation, so PP must accept CP's SSO-provided addresses, including dotted local parts. | `"customer@example.com"` |
| Phone | E.164: `+`, an assigned international calling code, then fewer than 13 subscriber digits; at most 15 digits total. Schema checks syntax; backend checks the calling code and subscriber length (PP-REG-M03, CP-REG-M03). | `"+84901234567"` |
| Enums | `UPPER_SNAKE_CASE`, defined in `02-shared-types.md` | `"PENDING_APPROVAL"` |
| Nulls | Omit optional fields that have no value. Never send `""` to mean "none". | |

## 3. Message identifiers

Every message carries the [Kafka envelope](04-kafka.md#1-message-envelope). Its identifiers have one meaning each:

| Envelope field | Meaning |
|---|---|
| `messageId` | One transport attempt. A resend gets a new `messageId`. |
| `correlationId` | One logical operation. Reused only for that operation's resends and copied into its response (`INT-U02`). |
| `traceId` | One business flow (e.g. quote → booking → events). Never used for correlation or de-duplication. |
| `idempotencyKey` | Write identity for `CREATE_QUOTE`, `CREATE_BOOKING` and `CANCEL_BOOKING`, scoped to the authenticated producer and operation. Unchanged on every resend. |

Reusing the same `idempotencyKey` and payload returns the original business result without repeating the write. Redis caches replay results for 24 h; [booking, order and payment uniqueness](../provider-portal/PP-03-bookings.md#pp-op-06-createbooking) outlasts that cache. One-way events are de-duplicated on their own IDs (`eventId`, `notificationId`, `messageId`).

## 4. Partner authentication and authorization

At Ultimo, the broker authenticates each subsystem and topic ACLs authorize it. This replaces the Medium partner-token and webhook-signature scheme (`INT-M03`); no tokens travel between the subsystems.

- Each subsystem connects as its own **SASL/SCRAM-SHA-512** principal over TLS: `pp-svc` for PP, `cp-svc` for CP. Share each password out of band, store it in an environment variable and never commit it.
- Topic ACLs decide who may produce to and consume from each topic ([`04-kafka.md` §6](04-kafka.md#6-security-and-acls)). Topic auto-creation is disabled.
- An unknown principal fails authentication at the broker, and a principal without an ACL cannot produce or consume. Neither case reaches the other subsystem, so neither produces a Kafka reply.
- The consumer also checks that the envelope `source` matches the producing principal (`cp-svc` → `"CP"`, `pp-svc` → `"PP"`) and that `type` and `replyTo` match the topic. A mismatch is logged and the message goes to the DLQ.

| Operations | Producer principal (request / event) | Serving principal |
|---|---|---|
| PP-OP-01…04 search and catalogue | `cp-svc` | `pp-svc` |
| PP-OP-05…10 quote, booking, cancellation, eligibility | `cp-svc` | `pp-svc` |
| PP-OP-11 booking status events, PP-OP-13 event notifications | `pp-svc` | consumed by `cp-svc` |
| CP-OP-01 rating statistics, CP-OP-02 membership | `pp-svc` | `cp-svc` |
| CP-OP-05 event favorites | `cp-svc` | consumed by `pp-svc` |

> End-user identity tokens (JWE, CP/PP-LOGIN-M01) are **never** forwarded between subsystems. CP sends the `customerId` and a membership snapshot in the payload instead.

## 5. Error format

Every Kafka response whose `status` is `ERROR` carries this payload:

| Field | Type | Notes |
|---|---|---|
| error.code | string | Stable machine code (table below) |
| error.httpStatus | integer | **Required.** HTTP-style status class (400–599). The requester uses it to decide whether to resend (503, 504) and to map the error to its own frontend REST response without a lookup table. |
| error.message | string | Human-readable message, safe to show to end users |
| error.details | object[] | Optional. Field-level problems: `{ "field": string, "issue": string }` |
| error.refundRequiredByPayer | boolean | PP-OP-06 only: `true` when CP must refund a payment it already captured (Ultimo `ESCROW`, D-14) |
| error.refundIssuedByBeneficiary | boolean | PP-OP-06 only, Medium `DIRECT`: `true` once PP has a refund reference for the unbound capture. Read `returnPaymentStatus` for the outcome (D-14). |
| error.returnPaymentReference | string | With `refundIssuedByBeneficiary=true`: the PayPal refund ID |
| error.returnPaymentStatus | ReturnPaymentStatus | With `refundIssuedByBeneficiary=true`: `PENDING`, `SUCCEEDED` or `FAILED` |
| error.availableQuantity | integer | `INSUFFICIENT_AVAILABILITY` only |
| error.requestId | string | `messageId` of the request attempt this error answers |
| error.timestamp | string | UTC timestamp |

```json
{
  "error": {
    "code": "BOOKING_QUANTITY_EXCEEDS_GUESTS",
    "httpStatus": 422,
    "message": "Requested room quantity (4) must not exceed adults + children (3).",
    "details": [{ "field": "quantity", "issue": "must be <= adults + children" }],
    "requestId": "0b6f8f4c-5a5e-4c55-8a39-31b2f1b9b0a7",
    "timestamp": "2026-11-20T11:00:00Z"
  }
}
```

### 5.1 Common error codes

| httpStatus | Code | When |
|---|---|---|
| 400 | `VALIDATION_ERROR` | Malformed or missing fields |
| 404 | `RESOURCE_NOT_FOUND` | Unknown or archived ID (archived rooms and branches are **not** returned) |
| 409 | `IDEMPOTENCY_CONFLICT` | Same `idempotencyKey` reused with a different payload |
| 409 | `STATE_CONFLICT` | Operation not allowed in the current state |
| 422 | `BUSINESS_RULE_VIOLATION` | Generic business-rule failure (specific codes per operation) |
| 503 | `SERVICE_UNAVAILABLE` | Destination or shard down, or circuit open. Retryable. Always **distinct** from 4xx business errors (CP/PP-LOGIN-U06). |
| 504 | `UPSTREAM_TIMEOUT` | A dependency (e.g. the payment gateway) timed out. Retryable. |

There are no `401`, `403` or `429` replies between the subsystems: authentication and authorization happen at the broker (§4), and throttling delays messages instead of rejecting them (§7).

### 5.2 Customer Portal frontend error translation (Kafka → `/api/v1/customer/*`)

For `/api/v1/customer/*`, the calling module's `api/external/partner/kafka/request` adapter and `GlobalExceptionFilter` map the Kafka error payload to the customer-facing format (`roomscanner-customer-portal/docs/server/api_conventions_standards.md` §5):

| Partner error field (Kafka) | CP customer-facing field (`/api/v1/customer/*`) | Mapping rule |
|---|---|---|
| `error.httpStatus` | HTTP status line | Used as-is. A timeout after the [resend budget](04-kafka.md#4-resend-policy-int-u03) becomes `503`. |
| `error.code` | `error.errorCode` | Mapped 1:1 (e.g. `BOOKING_QUANTITY_EXCEEDS_GUESTS`, `QUOTE_EXPIRED`, `CANCELLATION_WINDOW_CLOSED`, `SERVICE_UNAVAILABLE`). |
| `error.message` | `error.description` | Human-readable summary describing the error. |
| `error.details[0].issue` (or `error.message`) | `error.cause` | Specific violated rule or failure cause. |
| *(Derived by CP per endpoint)* | `error.validInputExample` | Single valid input value example (`string \| null`; `null` for `503 SERVICE_UNAVAILABLE`). |

## 6. Pagination (lazy loading, PP-SEARCH-M02 / CP-SEARCH-M02)

List operations use **cursor pagination**, so incremental loading (`Load More` button, CP `DOM-07`) stays stable while new rooms are added.

| Payload field | Type | Default | Notes |
|---|---|---|---|
| limit | integer | 10 | 1-50 |
| cursor | string | N/A | Opaque value from the previous `pageInfo.nextCursor`. Cursors expire after **30 minutes**; an expired or tampered cursor returns `INVALID_CURSOR` (`httpStatus` 400) and the client restarts from the first page. |

Response wrapper:

```json
{
  "items": [],
  "pageInfo": { "limit": 10, "nextCursor": "eyJzY29yZSI6MC44MSwiaWQiOiJiLTEyIn0", "hasMore": true }
}
```

## 7. Rate limits

Partner traffic enters through Kafka, not through an HTTP gateway, so it is limited with **Kafka client quotas** per principal. The broker throttles a client that exceeds its quota by delaying it; it does not reject messages.

| Principal | Producer quota | Consumer quota | When exceeded |
|---|---|---|---|
| `cp-svc` | 1 MiB/s | 2 MiB/s | Broker delays the client's produce/fetch responses. Delayed requests still count against the requester's [resend budget](04-kafka.md#4-resend-policy-int-u03). |
| `pp-svc` | 1 MiB/s | 2 MiB/s | Same |

Each responder also bounds its own work with a fixed number of consumer threads per group, so a burst queues in the topic instead of overloading the service.

`BE-U04` (rate-limiting requests entering PP's microservice system) is applied by PP's API Gateway to PP's own frontend traffic. It is PP-internal and outside this contract.

## 8. Frontend requests waiting for a Kafka reply

When a portal's frontend REST request waits for a partner reply (for example CP's `POST /api/v1/customer/bookings` waiting for `CREATE_BOOKING_RESULT`), the HTTP timeout is the operation's [Kafka resend budget](04-kafka.md#4-resend-policy-int-u03) plus 5 s (50 s for booking writes, 17 s for searches).

A timeout is not a new write: keep the same `idempotencyKey` and reconcile the CP order before any compensation (D-14). Late replies are still applied by business identity (`04-kafka.md` §3).

## 9. Versioning

- The major version is in the topic name (`.v1`); the payload version is the envelope's `schemaVersion` (`"1.0"`).
- Additive changes (new optional fields) are non-breaking. Consumers **must ignore unknown fields**.
- Removing or renaming fields, or changing their meaning, needs new `.v2` topics (see README §5).
