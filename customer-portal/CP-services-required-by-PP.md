# CP Services Required by Provider Portal

> **Status:** Agreed (Reviewed & Confirmed by Customer Portal team; CP is the owner of these operations).

**Owner:** Customer Portal · **Consumer:** Provider Portal

Customer Portal implements these partner-facing services inside its **Modular Monolith**, where each owning business module (`RatingModule`, `MembershipModule`, `EventModule`) runs its own Kafka adapter under `api/external/partner/messaging/*` (`kafka.listen.ts` / `kafka.request.ts`).

---

## Operation Index

| File | Operation(s) | Kafka topics | Summary |
|---|---|---|---|
| [CP-01-rating-statistics.md](./CP-01-rating-statistics.md) | `CP-OP-01 GetRatingStatistics` | `rs.rating-stats.request.v1` → `rs.rating-stats.response.v1` | On-demand provider rating statistics from the `providerId`-sharded review store (`review_shard_0` / `review_shard_1`; a second monolith instance joins group `cp-rating-service` for failover). |
| [CP-02-customer-membership.md](./CP-02-customer-membership.md) | `CP-OP-02 GetCustomerMembership` | `rs.membership.request.v1` → `rs.membership.response.v1` | Resolves the customer's owning shard via `core_db.account_shard_directory` and verifies active `PREMIUM` status from their latest `PAID` `PremiumPurchase` on that account shard. |
| [CP-04-regional-event-favorites.md](./CP-04-regional-event-favorites.md) | `CP-OP-05 EventFavoriteChanged` | `rs.event.favorite.v1` (one-way) | Publishes `FAVORITE_ADDED`, `FAVORITE_REMOVED`, `EVENT_DATES_CHANGED`, and `EVENT_DELETED` via `EventOutbox` to trigger PP top-2 stay suggestions. |

CP-OP-03 (Simplex simulated order) and CP-OP-04 (booking-event webhook) are not part of this contract. CP consumes booking status events on `rs.booking.events.v1` ([PP-04](../provider-portal/PP-04-booking-status-events.md)) in `cp-booking-events` (`BookingModule`) and `cp-payment-events` (`PaymentModule`).
