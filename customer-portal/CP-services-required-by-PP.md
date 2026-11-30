# CP Services Required by Provider Portal

> **Status:** Agreed (Reviewed & Confirmed by Customer Portal team; CP is the owner of these operations).

**Owner:** Customer Portal · **Consumer:** Provider Portal

Customer Portal implements these partner-facing services inside its **Modular Monolith** (`PartnerIntegrationModule` -> external service interfaces `IRatingExternalService`, `IMembershipExternalService`, `IEventExternalService`, `IBookingExternalService`).

---

## Operation Index

| File | Operation(s) | Kafka topics | Summary |
|---|---|---|---|
| [CP-01-rating-statistics.md](./CP-01-rating-statistics.md) | `CP-OP-01 GetRatingStatistics` | `rs.rating-stats.request.v1` → `rs.rating-stats.response.v1` | On-demand provider rating statistics from `providerId`-sharded review store (a second monolith instance joins consumer group `cp-rating-service` for redundancy). |
| [CP-02-customer-membership.md](./CP-02-customer-membership.md) | `CP-OP-02 GetCustomerMembership` | `rs.membership.request.v1` → `rs.membership.response.v1` | Verifies active `PREMIUM` membership status from `countryOfResidence`-sharded customer accounts. |
| [CP-04-regional-event-favorites.md](./CP-04-regional-event-favorites.md) | `CP-OP-05 EventFavoriteChanged` | `rs.event.favorite.v1` (one-way) | Publishes `FAVORITE_ADDED`, `FAVORITE_REMOVED`, `EVENT_DATES_CHANGED` and `EVENT_DELETED` events to trigger PP top-2 stay suggestions. |

CP-OP-03 (Simplex simulated order) and CP-OP-04 (booking-event webhook) are not part of this contract. CP consumes booking status changes from `rs.booking.events.v1` ([PP-04](../provider-portal/PP-04-booking-status-events.md)).
