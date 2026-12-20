# ADR-0010: Client-Driven Admin User Deletion and Catalog Preservation

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #521)

## Context

Orchestrating full multi-table user deletion inside a single Lambda (`adminDeleteUser`) risked timeouts and unnecessary compute cost, while catalogs can be referenced across profiles and historical orders.

## Decision

1. **Client-driven deletion order (cost decision)**:
   - The admin UI invokes per-entity mutations in order: `adminDeleteUserOrders` → `adminDeleteUserCampaigns` → `adminDeleteUserShares` → `adminDeleteUserProfiles` → `adminPurgeUserAccount(profileIds)` last.
   - `adminDeleteUser` (handler, schema field, resolver, dispatch entry) was deliberately removed in #521; do not reinstate it.
2. **`adminPurgeUserAccount` responsibilities** (runs in the shared `admin-operations` Lambda):
   - Accepts required `profileIds` read via `adminGetUserProfiles` before profile rows are deleted.
   - Strongly-consistently `get_item`-verifies every supplied profile is actually deleted; refuses with `ErrorCode.CONFLICT` (deleting nothing) if any remain.
   - Sweeps browser-unreachable resources using shared `deletion_cascade` helpers: `delete_invites_for_owned_profiles` and `delete_user_s3_reports` (using supplied `profileIds`, never re-reading profiles), plus `delete_inbound_shares` and `delete_all_user_qr_codes` (by account).
   - Only then deletes the `accounts` record and the Cognito user so a mid-cascade failure leaves the account intact and recoverable.
3. **Catalogs are never deleted** (product decision):
   - `adminDeleteUserCatalogs` and its soft-delete helpers were removed in #521.
   - The admin confirmation dialog explicitly states that catalogs are preserved.

## References

- `src/handlers/admin_account_purge.py`, `src/handlers/deletion_cascade.py`, `src/handlers/admin_operations.py`
- `tests/unit/test_admin_operations.py::TestAdminPurgeUserAccount::test_catalog_survives_a_purge`
- `frontend/tests/` (`AdminPage.interactions.test.tsx`)
