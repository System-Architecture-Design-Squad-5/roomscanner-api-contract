# CP-02: Customer Membership (provided by CP)

**Owner:** Customer Portal · **Consumer:** Provider Portal · **Transport:** Kafka `rs.membership.request.v1` → `rs.membership.response.v1` (PP produces as `pp-svc`, CP serves as `cp-svc`)
**SRS:** PP-DISCOUNT-S02 · CP-SUB-S01, S02 · **Decisions:** D-06

Customer Portal is the authoritative owner of customer accounts (`AuthModule`) and \$100/year Premium subscriptions (`MembershipModule`, CP-SUB-S01/S02). Within CP's **Modular Monolith**, `MembershipModule` serves `CP-OP-02` directly via `membership/api/external/partner/messaging/kafka.listen.ts` → `partner.interface.ts` (`IMembershipPartnerService`) → `MembershipService`. Event modules do not own membership data.

---

## CP-OP-02 GetCustomerMembership

| Binding | Value |
|---|---|
| Kafka | PP → `rs.membership.request.v1` (`type=GET_MEMBERSHIP`, key `customerId`) · CP → `rs.membership.response.v1` (`type=GET_MEMBERSHIP_RESULT`, same `correlationId`) |

### Request payload (`GET_MEMBERSHIP`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `customerId` | string (uuid) | yes | CP application user ID |

```json
{ "customerId": "7d1e2f30-0000-4000-8000-000000000901" }
```

### Response payload (`GET_MEMBERSHIP_RESULT`, `status=OK`)

| Field | Type | Notes |
|---|---|---|
| `customerId` | string | |
| `tier` | MembershipTier | `STANDARD` or `PREMIUM` |
| `status` | MembershipStatus | `ACTIVE`, `EXPIRED`, or `NONE` |
| `validFrom` / `validUntil` | string | UTC. Present for `PREMIUM` (active or expired). |

`STANDARD` pairs with `NONE` and omits subscription dates. `PREMIUM` pairs with `ACTIVE` or `EXPIRED` and includes both dates. Expiry never grants Premium entitlement.

**Response (Kafka envelope)**

```json
{
  "messageId": "7d1e2f30-0000-4000-8000-000000000909",
  "correlationId": "0c4a7d22-0000-4000-8000-00000000c0bb",
  "traceId": "7ace0000-0000-4000-8000-000000000001",
  "causationId": "0c4a7d22-0000-4000-8000-00000000c002",
  "type": "GET_MEMBERSHIP_RESULT",
  "schemaVersion": "1.0",
  "source": "CP",
  "timestamp": "2026-12-01T04:00:01Z",
  "status": "OK",
  "payload": {
    "customerId": "7d1e2f30-0000-4000-8000-000000000901",
    "tier": "PREMIUM",
    "status": "ACTIVE",
    "validFrom": "2026-08-01T00:00:00Z",
    "validUntil": "2027-08-01T00:00:00Z"
  }
}
```

### Data Storage & Lookup (`CP-SUB-S01`, `CP-SUB-S02`)
`MembershipModule` stores `PremiumPurchase` and `MembershipEmailLog` on the **customer's account shard** (`shard_vn`, `shard_sg`, or `shard_intl`), co-located with `Account` and `CustomerProfile` (and migrated atomically when the customer changes country of residence). `CP-OP-02` resolves the owning shard in one lookup via `core_db.account_shard_directory`, then reads that single shard (protected by `ShardCircuitBreaker`, no scatter-gather scans) for the customer's latest `PAID` `PremiumPurchase` to compute `tier`, `status`, `validFrom` (`starts_at`), and `validUntil` (`ends_at`).

### Errors (`status=ERROR`, `httpStatus` in brackets)
- `VALIDATION_ERROR` (400): `customerId` is not a UUID.
- `RESOURCE_NOT_FOUND` (404): unknown `customerId`.
- `SERVICE_UNAVAILABLE` (503): `core_db` account directory lookup or the customer's account shard is unavailable. PP resends, then fails closed: no Premium discount is applied without verification (`D-06`).

```json
{
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "httpStatus": 404,
    "message": "Customer 7d1e2f30-0000-4000-8000-000000000999 was not found.",
    "requestId": "0c4a7d22-0000-4000-8000-00000000c003",
    "timestamp": "2026-12-01T04:00:02Z"
  }
}
```
