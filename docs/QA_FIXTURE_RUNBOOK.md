# QA login fixture on the dev stack

QA cannot test a feature it cannot log in to. This runbook is the answer to
"no credentials": one script, five identities, and the state of the dev Cognito
pool as it can actually be observed. Nothing here needs a mailbox, a GitHub
secret, or an interactive confirmation flow.

Script: `scripts/qa_fixture.py` · Tests: `tests/unit/test_qa_fixture.py`

## The five identities

Pool `us-east-1_sDiuCOarb` (`kernelworx-users-ue1-dev`, `us-east-1`), group
`show-sell-preview` (retired, see below), domain `dev.kernelworx.app`:

| Identity | Role in the journey | `show-sell-preview` |
| --- | --- | --- |
| `qa-show-sell-admin@dev.kernelworx.app` | creates the Unit and the Unit Campaign, invites the second admin | not a member |
| `qa-show-sell-admin2@dev.kernelworx.app` | accepts the invite, redeems it, acts as the second admin | not a member |
| `qa-show-sell-scout@dev.kernelworx.app` | joins a campaign by code, appears on the roster | not a member |
| `qa-show-sell-outside@dev.kernelworx.app` | an account that never joins and holds no Unit grant | not a member |
| `qa-show-sell-api@dev.kernelworx.app` | a share target for the Stage 6 security lane's API authorization probes | not a member |

No identity is a member. The group used to be what put a persona in front of the
Unit UI: `frontend/src/ShowSellRoutes.tsx` gated the **whole** `/show-sell/*`
tree, `/show-sell/join` included, so a scout outside the group was redirected to
`/`. WORK-183 removed that gate — the wave-7 reveal — and no screen reads
`cognito:groups` any more. What answers an account is the Unit grant behind each
resolver: `outside` opens `/show-sell/units` and sees an empty list, because no
grant names it. The Cognito group itself stays provisioned (the wave-1 storage
contract pins it) and is simply unused. `up` asserts that shape every run: it
removes every fixture identity from the group, so a membership left over from
before the reveal is cleared rather than inherited.

## Commands

Run from a clean checkout with nothing but a configured AWS profile. `boto3` comes
from the repository's environment, so `uv sync` runs first:

```bash
uv sync                                             # the script's boto3 comes from here
uv run python scripts/qa_fixture.py status          # read-only: users, group, leaks
uv run python scripts/qa_fixture.py up              # create or refresh the five
uv run python scripts/qa_fixture.py down            # plan, confirm, delete rows + users
uv run python scripts/qa_fixture.py down --yes      # same, non-interactive
```

`up` is idempotent: an existing identity is refreshed (new password, forced
`email_verified`, group state asserted out) and never re-created, so re-running it
cannot grow the pool. `down` prints every user and every row it intends to
delete before it writes anything, and refuses to delete any row it cannot tie to
a fixture `sub`.

## What `down` guarantees

Order and failure handling are the contract, because the script must never create
the unattributable state it exists to clear:

1. **Rows first, users last.** A row is attributable only while the user whose
   `sub` owns it still exists. Deleting the user in front of a row that failed
   would strand that row forever.
2. **One item, one attempt, one line.** A failed `delete_item` is printed as
   `FAILED row <table> <key> <error>` and the sweep keeps going; it does not
   abort the table and it does not delete any identity.
3. **A partial teardown exits non-zero and keeps the secrets file.** The message
   says to re-run `down`; the next run re-derives the same subs from the users
   that are still there and finishes the job. `tests/unit/test_qa_fixture.py::test_a_failed_row_delete_keeps_the_users_and_a_second_down_finishes`
   pins exactly that sequence.
4. **A row is deleted only when it names a fixture identity.** A key part equal
   to a fixture `sub` or a fixture address (`…/ROLE#<fixture address>` — a grant
   naming the fixture), or the owner attribute carrying it, qualify. A row that
   merely shares a partition key with a fixture row does **not**:
   `UNIT#u1/ROLE#someone-else@example.com` is another tenant's grant on a fixture
   Unit, and it is reported and left alone. Each planned row prints *why* it was
   selected — `[key names a fixture sub]`, `[key names a fixture address]`,
   `[createdByAccountId names a fixture sub]` — so a person reading the plan can
   check every row against those shapes instead of trusting the rule.
5. **A stale secrets file is dropped even when there is nothing to delete.**

### Which rows a real teardown claimed, as measured

A dry run against `us-east-1_sDiuCOarb` and the three sweep tables on 2026-11-16
(answered `n`, so nothing was written) planned 4 users and 107 rows, and reported
60 rows as left:

| shape | rows | evidence that selected it |
| --- | --- | --- |
| `ACCOUNT#<sub>` | 4 | key names a fixture sub |
| `IDEM#<sub>#<action>#<uuid>` / `IDEM#<request-uuid>` | 72 | key names a fixture sub (the caller is segment 2) |
| `UNIT#<id>/GRANT#<sub>` | 11 | key names a fixture sub |
| `UNIT#<id>/METADATA` | 10 | `createdByAccountId=ACCOUNT#<sub>` |
| `UNIT#<id>/INVITE#…` | 1 | `createdByAccountId=ACCOUNT#<sub>` |
| `UNIT_CAMPAIGN#<id>/METADATA` | 9 | `createdByAccountId=ACCOUNT#<sub>` |
| **left**: `ACCOUNT#<other sub>` | 33 | no fixture identity in key or owner |
| **left**: `UNIT_CAMPAIGN#<id>/MEMBERSHIP#PROFILE#<other>` | 9 | another tenant's membership on a fixture campaign |
| **left**: `SCOUT_CAMPAIGN#CAMPAIGN#<id>/MEMBERSHIP_GUARD` | 9 | no fixture identity anywhere |
| **left**: `JOIN_CODE#<code>/POINTER` | 9 | the code is an opaque id, the owner is not in the key |

So every deleted row spells a fixture identity in its own key or owner attribute,
and the two shapes that would be tempting to sweep up by partition — a third
party's `MEMBERSHIP#PROFILE#…` and the `JOIN_CODE` pointers inside a fixture
campaign — are the ones reported and left.
`tests/unit/test_qa_fixture.py::test_a_third_party_row_on_a_fixture_partition_is_never_deleted`
pins that half.

### Known gap: which tables the sweep can even read

`down` sweeps `accounts`, `units` and `unit-campaigns`, and its plan prints
`sweep tables: …` so the coverage is visible at teardown rather than discovered
later. Fixture rows also appear in `kernelworx-inventory-ue1-dev`,
`kernelworx-orders-ue1-dev` and `kernelworx-order-fulfillments-ue1-dev` once a
Show & Sell Stage 2 lane runs; those are in `SWEEP_TABLES`, which `sweep` uses,
and `down` still leaves them. `TABLES` in the script is the one place to extend.

The reach is bounded by the IAM identity, not just by `TABLES`: measured on
2026-11-16, `kernelworx-qa-ue1-dev` is denied `dynamodb:Scan` on
`user-campaigns`, `scout-credit`, `we-owe`, `show-and-sells`,
`campaign-inventory`, `inventory`, `order-fulfillments`, `user-profiles` and
`tokens` (dev suffixes). Closing the gap therefore needs a table read grant
first — an owner action outside this card's no-IAM-change boundary — before a
`TABLES` entry would do anything but fail.

The same IAM boundary blocks releasing a catalog's `unitCampaignCount` claim
during `sweep`. Measured on 2026-12-21 with `kernelworx-qa-ue1-dev`'s own
credentials, `dynamodb:GetItem`, `dynamodb:Query`, `dynamodb:UpdateItem`,
`dynamodb:DeleteItem` and `dynamodb:DescribeTable` are all denied on
`kernelworx-catalogs-ue1-dev`. Because `_delete_unit_campaign_metadata` fails
closed when it cannot read the catalog or decrement `unitCampaignCount` in the
same transaction as the metadata delete, every Show & Sell lane that created a
Unit Campaign with a `catalogId` leaves its `UNIT_CAMPAIGN#…/METADATA` row and
catalog count behind until the owner grants `dynamodb:GetItem`,
`dynamodb:UpdateItem` and `dynamodb:TransactWriteItems` on
`kernelworx-catalogs-ue1-dev` to `kernelworx-qa-ue1-dev` (an owner action
outside this repository; the QA identity is not defined in `tofu/`). When that
denial happens, `sweep` reports
`BLOCKED kernelworx-catalogs-ue1-dev: <action> is not granted to this identity …`
and attributes the kept metadata row as residue instead of printing a masked
`FAILED row … ClientError`.

### `sweep`: one acceptance lane's rows, identities kept

`down` removes the pool and everything attributable to it. `sweep` removes one
acceptance lane's rows and keeps the pool, because a Stage 2 run leaves rows the
product cannot delete: the SDL carries no `deleteUnit` and no
`deleteUnitCampaign`; `removeUnitCampaignMembership` keeps the roster row as
removal audit and `guard_release_action` only clears the active-join guard's
attributes; and nothing deletes a join-code pointer or an idempotency marker once
its mutation is done.

```bash
uv run python scripts/qa_fixture.py sweep \
    --lane data-id=stage2-1118169 --lane unit=<unitId> \
    --lane unit-campaign=<unitCampaignId> --lane campaign=<scoutCampaignId> \
    --lane profile=<profileId> --lane join-code=<CODE> \
    --lane order=ORDER#<campaignId>#<suffix> --yes
```

**A token is `kind=value` and must match the stored shape of its kind**
(`TOKEN_SHAPES`). Free text, a prefix of an id, or an unknown kind is refused
before any table is read: `--yes` is already given, so a token that could name
another run's rows is a defect, not a typo. A kind is compared only to the field
it names — a Unit id is matched against a row's partition key, never against
every string in its payload.

Sweeping an **earlier** run works the same way, and the tokens have to come from
reads, not guesses: its Unit number is derived from its `DATA_ID`, its Unit
Campaign ids come from `unitCampaigns(unitId)`, and its Scout Campaign ids come
from `unitCampaignRoster(unitCampaignId)` while the join still exists. A run that
names only a `profile` gets no guard back, and the sweep says so: that profile is
one of the five shared fixture identities, and it has a guard per Campaign.

**One reviewed rule per key shape** then decides each row the tokens name,
written against the builders that mint it (`unit_models.py`,
`unit_campaign_models.py`, `inventory_models.py`, `order_fulfillment_models.py`,
`order_keys.py`, `mutations.py`):

| key shape | rule |
| --- | --- |
| `UNIT#<unitId>/METADATA` | delete when `createdByAccountId` names a fixture identity |
| `UNIT#<unitId>/GRANT#ACCOUNT#…` | delete when every account in the grant is a fixture identity; a third party's grant on a lane Unit is reported and kept |
| `UNIT_CAMPAIGN#<id>/METADATA` | delete when `createdByAccountId` names a fixture identity |
| `UNIT_CAMPAIGN#<id>/MEMBERSHIP#PROFILE#…` | delete when the row's `profileId` is a lane profile; another profile's membership is reported and kept |
| `SCOUT_CAMPAIGN#<id>/MEMBERSHIP_GUARD` | delete only when that Campaign id is itself a named `campaign` token; a guard reached through a `profile` token alone is **unresolved** — never deleted, reported `UNKNOWN`, and the sweep fails — because one profile holds a guard per Campaign and every lane shares the fixture identities |
| `UNIT_CAMPAIGN#<unitCampaignId>#SCOUT_CAMPAIGN#CAMPAIGN#<campaignId>/SHOW_AND_SELL_TOTAL` | the §5.18 scoped Show & Sell credit total, which `total_key` writes into a **composite partition of its own** on the readable Unit Campaigns table — not in the Show & Sells table. Delete only when **both** Campaign ids are named tokens: the row is the pair, so a row whose other half no token names belongs to another run and is reported `UNKNOWN`, failing the sweep; any other sort key inside that partition is `UNKNOWN` as well |
| `JOIN_CODE#<code>/POINTER` | delete when the code or its `unitCampaignId` is the lane's |
| `IDEM#<actor>#<op>#<scope>` / `IDEM#<key>` | delete only when a fixture identity wrote it, and then when the key is named, carries the lane's `DATA_ID` prefix, or a fixture actor wrote it scoped to a lane resource. The idempotency key is caller-supplied, so the same key can exist for another actor: an exact `idem` token naming a marker no fixture identity wrote is reported and kept, as is a marker naming a lane resource that no fixture identity wrote. A marker no token says anything about is not reported at all, because the table holds every earlier run's markers |
| `inventory`, `UNIT_CAMPAIGN#<id>` | delete that campaign's balances, custody and allocations — and only rows in a campaign a `unit-campaign` token names, never on attribution alone; its `#MOVEMENT#` rows are the append-only audit trail and are reported as `HISTORY`, not deleted, which leaves the sweep non-zero until the owner accepts that residue. A custody row for a profile the lane did not name, or a movement whose `actorAccountId` is outside the fixture pool, is reported and kept |
| `orders` `{campaignId, orderId}` | delete when the Order's campaign or its id is the lane's |
| `order-fulfillments`, `pk = ORDER#…` | delete when that Order is the lane's |
| any other shape on a partition a token names | **Unresolved.** No reviewed rule describes it, so nothing is deleted and the sweep fails closed: residue nobody reviewed is never a clean result |

Attribution alone cannot carry this. An inventory balance or Scout custody row
carries no account at all (only a movement row has `actorAccountId`), a join-code
pointer carries `unitCampaignId` and `createdAt`, and a membership guard carries a
campaign id and a profile id — so a sweep that first asked "does this row name a
fixture identity?" reported *no residue* about rows that were still there. The
rules are keyed on what the row is, and narrowed by the principals on it so a
lane never reaches a third party's grant, membership, custody or marker on a
partition it names. Attribution is not a substitute for exact identity either: a
guard is one row per Scout Campaign, so only its Campaign id selects it, and an
idempotency key is caller-supplied, so only a fixture author makes a marker the
lane's. A row whose shape no rule describes is **not** a keep: it is `UNKNOWN`,
never deleted, and the sweep fails on it.

Exact identity of the *partition* is a third requirement, not a detail. The §5.18
scoped Show & Sell credit total lives on the readable Unit Campaigns table under a
composite partition key — `UNIT_CAMPAIGN#<unitCampaignId>#SCOUT_CAMPAIGN#CAMPAIGN#<campaignId>`
— so the text after `UNIT_CAMPAIGN#` is not a Unit Campaign id, and comparing it
against the lane's `unit-campaign` token matched nothing: every finalized lane's
money projection survived a sweep that reported the lane's Unit Campaign, roster
and markers gone, and no verdict named it. The rule now reads the pair, deletes only
when both Campaign ids are the lane's, and reports a half-matched partition as
`UNKNOWN`. A residue record that files these totals under the blocked Show & Sells
table has the wrong table: they were always readable, and always removable.

`sweep` then re-scans and applies the same rules, printing `LEFT <table>/<key>`
for a lane row the delete did not take (a `delete_item` that returned without an
error is not evidence), and one line per surviving row in the class it belongs
to: `kept` for a row a reviewed rule attributed to someone else — the proof that
another tenant's data survives, and the only survivor that does not fail the
sweep; `UNKNOWN` for a named row no rule describes or cannot attribute either
way; `HISTORY` for this lane's own append-only movement rows; and
`BLOCKED <table>: <action> is not granted to this identity (<error>)` for a table
the identity cannot read, because a denied scan is never treated as an empty table
and never reduced to a count. Any `LEFT`, `FAILED`, `UNKNOWN`, `HISTORY` or
`BLOCKED` line makes the exit code non-zero. The identities are never touched:
`sweep_lane_rows` is not even given the Cognito client.

Measured again on 2026-11-19 with the Stage 2 lane tables added to
`SWEEP_TABLES`: `accounts`, `units` and `unit-campaigns` read and delete;
`kernelworx-inventory-ue1-dev`, `kernelworx-orders-ue1-dev` and
`kernelworx-order-fulfillments-ue1-dev` answer `AccessDeniedException` on
`Scan` and on `DeleteItem`. So a Stage 2 lane's inventory rows are a named finding, and no grant closes it: what
a grant would buy is that the inventory and order rules above can actually run against
those tables, and even then the movement history stays because it is audit trail.
The sweeper therefore stays fail-closed and exits non-zero over both classes — it
has no amendment context and no way to know whose residue is acceptable. The
acceptance lives in the lane that calls it: checklist §2.8.7 as amended by card
WORK-162 (Amendment B, 2026-11-19) accepts `HISTORY` and `BLOCKED` as residue that
is enumerated, attributed and left standing, and refuses to accept any of them that
the record cannot name. `tests/e2e/test_smoke_show_sell_stage2.py` implements that
reading: it counts its own rows in the three unreadable tables with the
application's reads — `inventoryPositions`, `scoutCustodyBalances`,
`inventoryMovements`, `unitScoutCampaignOrders`, `orderFulfillments` — *before* the
teardown, because the sweep deletes the Unit and Unit Campaign rows those queries
are keyed on and a `NOT_FOUND` afterwards proves the Campaign is gone and says
nothing about the rows under its key. It then calls this command and records what it
reported — rows deleted by table and by shape, rows reviewed as another tenant's,
unresolved residue, retained history, and tables it could not read together with the
action each one is missing and the product read that stands in for that scan — so a
lane cannot claim a clean sweep it did not get, and an unreadable table no read
answers stays a gate that is not met.

### AWS identity

Credentials come from the host's **ambient AWS profile** (`~/.aws/config`,
`~/.aws/credentials`, or the standard session variables). The dev pool is
administered by the scoped user
`arn:aws:iam::750620721302:user/kernelworx-qa-ue1-dev`. The script takes no
credential, pool id, or password on the command line and never reads the
repository's `.env`.

Measured boundaries of that user on 2026-11-16 (`status` needs only the first
group):

| Allowed | Denied |
| --- | --- |
| `ListUsers`, `ListGroups`, `ListUsersInGroup`, `ListUserPoolClients`, `DescribeUserPool`, `AdminCreateUser`, `AdminSetUserPassword`, `AdminUpdateUserAttributes`, `AdminAddUserToGroup`, `AdminRemoveUserFromGroup`, `AdminUserGlobalSignOut`, `AdminDeleteUser` | `DescribeUserPoolClient`, `ListTagsForResource` |

The denials matter: without `DescribeUserPoolClient` no tool can list which app
client has which `ExplicitAuthFlows`, and without `ListTagsForResource` nothing
can tell a tofu-managed client from an orphan. Anything that needs those reads
must be run by an identity that holds them.

### Passwords

Passwords are generated by the script and written **only** to a `0600` file:
`$QA_FIXTURE_SECRETS_FILE`, defaulting to `~/.kernelworx/qa-fixture-secrets.json`.
They never appear in argv, stdout, a log, an artifact, or an issue comment —
`tests/unit/test_qa_fixture.py::test_no_password_ever_reaches_stdout` fails the
build if one does. `down` deletes the file.

The keys in that file are the ones a QA run consumes:

```text
TEST_QA_SHOW_SELL_BASE_URL            https://dev.kernelworx.app
TEST_QA_SHOW_SELL_ADMIN_EMAIL / _PASSWORD
TEST_QA_SHOW_SELL_ADMIN2_EMAIL / _PASSWORD
TEST_QA_SHOW_SELL_SCOUT_EMAIL / _PASSWORD
TEST_QA_SHOW_SELL_OUTSIDE_EMAIL / _PASSWORD
TEST_QA_SHOW_SELL_API_EMAIL / _PASSWORD
```

Load them into the environment of the run by parsing the file as JSON — the
file is `json.dump` output, not a shell script, so `source`-ing it hands each
`"KEY": "value"` line to bash as a command and fails. The working loader (JSON
parser plus `shlex.quote`) is in `tests/e2e/README.md`; use it rather than
copying the values into a file in the tree.

## Which Cognito field joins to which application row

The pool declares **`username_attributes = ["email"]`**
(`tofu/application/modules/cognito/main.tf:191`), so an e-mail address is a
sign-in and lookup handle. What the pool *stores* in `Username` is a different
thing, and getting these three fields straight is the difference between a join
that works and one that quietly returns nothing:

| Field | What it holds in `us-east-1_sDiuCOarb` |
| --- | --- |
| stored `Username` | a UUID equal to the user's `sub`, for every pool-local user |
| `sub` attribute | the same UUID; application rows are keyed `ACCOUNT#<sub>` |
| trigger event `userName` | the address on a native `PreSignUp_SignUp`; `Google_<id>` on a federated sign-up |

Measured 2026-11-16 with the QA identity (`aws` request ids are given so the read
can be re-run and checked):

```text
DescribeUserPool request-id=6743ec1e-0cf1-4f10-b299-76cfef5f5422
                          UsernameAttributes=['email']  AutoVerifiedAttributes=None
ListUsers request-id=8be598f5-8b94-4717-859d-6a536caa4082
                          26 users; Username == sub for 25 of them
outlier                     Username=Google_111807007628636882761  sub=24f8f4e8-7021-70a9-9cf3-cf38ce4258fe
admin_get_user(qa-show-sell-admin@dev.kernelworx.app)  Username=94187428-20e1-70d6-94cb-7f68f80c72dd  request-id=a8ff6a9a-1c0d-4f96-80df-03477e421863
admin_get_user(test-owner@dev.kernelworx.app)          Username=54f8a468-d041-700e-50f9-1a3f854bd6fc  request-id=6c3f9177-ade4-4894-854d-17626a4db74f
```

Three consequences:

- **`Username` is not a join key.** For the five fixture accounts, and for the
  users `scripts/create-test-users.sh` admin-creates with `--username "$email"`,
  the stored `Username` is the UUID, not the address: the `--username` value is
  accepted as a handle and aliased, not kept. Join on `sub` (or `email`);
  `scripts/qa_fixture.py:pool_users` keys by address for exactly this reason.
- **The address still works as a handle.** `admin_get_user`,
  `admin_set_user_password` and `admin_delete_user` all accept it — that is how
  the script can pass `Username=qa-show-sell-admin@…` and succeed while the pool
  holds a UUID. "The address resolves" and "the address is stored in `Username`"
  are different claims, and only the first is true.
- **The federated row is the trap behind the trap.** `Google_111807007628636882761`
  has neither an address nor a UUID in `Username`, so code that assumes either
  shape breaks on it; `src/handlers/pre_signup.py` splits that value on `_`
  precisely because of it. The two logging tests
  (`tests/unit/test_handlers_structured_logging.py:111`, `:144`) assert the
  *trigger event's* `userName` is the address on a native sign-up — that is the
  event field, not the stored attribute, and the two readings are consistent.

## The app-client hazard

The dev pool held **18 app clients, all named `KernelWorx-Web`**, when measured
on 2026-11-16. Only one is the tofu-managed client
(`aws_cognito_user_pool_client.web` in `tofu/application/modules/cognito/main.tf`,
published as the `cognito_client_id` environment output and the deploy job's
`client_id` output); the rest are orphans that carry different
`ExplicitAuthFlows`. So:

- Resolve the client by the tofu output id, never by name. `frontend/deploy.sh`
  and the deploy job's TOTP step already do, and fail with a named error rather
  than guessing (since `#567`).
- A name lookup with more than one match is a coin flip. `status` prints the
  count so the drift is visible instead of inferred.
- `scripts/qa_fixture.py` proves sign-in by *trying* clients and reporting the
  id that answered, because it cannot read the flows (see the permission table
  above). Knowing which client answered is the point: a proof that passes on an
  orphan client does not prove the deployed frontend's client works.
- Removing the orphans needs `cognito-idp:DeleteUserPoolClient` plus
  `DescribeUserPoolClient`, which the QA user does not hold. That deletion is a
  pool-owner action, not a lane action.

### Not closed by this card — two named items

Both are acceptance items on WORK-201. They are recorded here as owned work, not
as done work:

1. **`app clients named KernelWorx-Web: 1` — pool-owner action, owned by Dave
   (pool `us-east-1_sDiuCOarb`).** Measured 18 of 18 clients named
   `KernelWorx-Web`. The QA identity cannot read a client, so it cannot tell the
   tofu-managed one from an orphan, and deleting a live app client blind breaks
   the deployed frontend — the failure class `#567` already records. Verbatim, as
   the calls fail:

   ```text
   AccessDeniedException: User: arn:aws:iam::750620721302:user/kernelworx-qa-ue1-dev
     is not authorized to perform: cognito-idp:DescribeUserPoolClient because
     no identity-based policy allows the cognito-idp:DescribeUserPoolClient action
   AccessDeniedException: ... is not authorized to perform:
     cognito-idp:ListTagsForResource on aws_cognito_user_pool_client/<id>
   ```

   The safe teardown is: read `module.cognito.client_id` from the dev stack
   outputs, delete every other client named `KernelWorx-Web`, and stop creating
   clients outside `aws_cognito_user_pool_client.web`. No IAM change was made
   here, and no client was deleted here.
2. **`leaked users across two consecutive e2e runs: 0` — measured by QA as its
   own criterion.** This lane did not run the two e2e runs: the committed smoke
   suite needs the `TEST_OWNER_EMAIL`/`TEST_OWNER_PASSWORD` GitHub secrets, which
   no dev lane holds, and the Show & Sell journey is a `slow` Playwright run whose
   rows land in tables `down` does not sweep yet (see the known gap above). What
   is measured instead, at the pool rather than inferred from `git log`:

   - Zero users in a named leak class exist after cleanup (`leaked strays=0`).
   - No `e2e-signup-*` user has ever been created after 2026-07-30, while
     `Post-deploy smoke tests (dev)` ran green on every `Deploy Dev` of 2026-11-09,
     11-13 (three times), 11-14 and 11-15 — the committed suite is not the leak
     source, and the 35 rows came from one July session.
   - The committed native-signup path (`tests/e2e/test_smoke_signup.py`) is gated
     off by `RUN_NATIVE_SIGNUP` and deletes its user in a `finally`; the pool holds
     none of its addresses.

   QA should read `status` before and after two consecutive runs of the suite it
   executes and record both counts. `status` prints the number, so the evidence is
   one line per run.

## Pool hygiene, as measured

`status` counts leak classes so a recurrence is visible. Measured 2026-11-16,
before cleanup: 66 users, 42 `UNCONFIRMED`.

| Class | Count | Created | Finding |
| --- | --- | --- | --- |
| `e2e-signup-*@example.com` | 35, all `UNCONFIRMED` | 2026-07-29 13:45 → 2026-07-30 14:40 | one testing session, not per run: the string `e2e-signup` appears nowhere in the repository's tracked history (`git log --all -S e2e-signup` is empty), and no `e2e-signup-*` user had been created since 2026-07-30 while dozens of e2e runs landed since |
| `qa-wave2-*` / `qa-probe-delivery` | 5, all `UNCONFIRMED` | 2026-11-15 15:43 → 17:30 | strays from the blocked attempt this runbook replaces |
| `smoke+*@example-test.invalid` | 0 | — | the committed native-signup path (`tests/e2e/test_smoke_signup.py`, gated by `RUN_NATIVE_SIGNUP`) creates one per run and deletes it in a `finally`; the pool holding none is the evidence it cleans up after itself |

Executed on 2026-11-16: the 35 `e2e-signup-*@example.com` rows were listed,
printed as a plan, and deleted with `AdminDeleteUser`; the recount showed
`leaked-in-named-classes=0` and the pool down from 57 to 22 users. The five
`qa-wave2-*` / `qa-probe-delivery` strays were present in the first read of that
session and already gone in the next — deleted by whoever ran the fixture
teardown in between — so they are recorded rather than claimed. Two unconfirmed
addresses were deliberately **left alone** because they are not a named leak
class: `kwpod3c6c830@maxxspace.com`, `test123@example.com`.

Re-read at 06:20Z the same day, the pool is 26 users with `leaked strays=0`. The
users in it are accounted for rather than unexplained: the four fixture
identities, the `create-test-users.sh` roles (`test-owner@dev.kernelworx.app`,
and `smoke@example.com`, CONFIRMED, whose 2026-11-06 creation matches the
`TEST_SMOKE_EMAIL` role), one `Google_…` federated sign-in, five
`kw-lifecycle-verify-*@example.com`, and the two unconfirmed addresses above.
None of them is a per-run leak class, so none of them is deleted by a lane that
cannot ask their owner.

`up` then created the four identities and proved sign-in:

```text
sign-in ok via client 19fblmi4vkfu5r6uq9mmi1ltab: groups=['show-sell-preview'] mfa=False
qa-show-sell-admin@dev.kernelworx.app    CONFIRMED verified=true preview=yes want=True
qa-show-sell-admin2@dev.kernelworx.app   CONFIRMED verified=true preview=yes want=True
qa-show-sell-scout@dev.kernelworx.app    CONFIRMED verified=true preview=no  want=False
qa-show-sell-outside@dev.kernelworx.app  CONFIRMED verified=true preview=no  want=False
users total=26  leaked strays=0
```

That transcript is the state as created on 2026-11-16, and the scout's row reads
`preview=no want=False` because the script's table said so at that moment. The scout
holds the group in the pool now — re-read later the same day, and the add was not
made by this script:

```text
pool us-east-1_sDiuCOarb  group show-sell-preview  members: ['qa-show-sell-admin2@dev.kernelworx.app', 'qa-show-sell-admin@dev.kernelworx.app', 'qa-show-sell-scout@dev.kernelworx.app']
qa-show-sell-scout@dev.kernelworx.app        CONFIRMED  verified=true  preview=yes  want=True
qa-show-sell-outside@dev.kernelworx.app      CONFIRMED  verified=true  preview=no   want=False
app clients named KernelWorx-Web: 18 of 18 (a name lookup is only safe when this is 1)
users total=26  leaked strays=0
```

That out-of-band add was exactly the drift the old table would have undone: an `up`
run against it would have removed the scout from the group and broken the journey's
step-2 precondition. The table above was the contract then, so `up` asserted the
scout as a member and the drift could not come back on a run.

That contract ended with the wave-7 reveal (WORK-183). `frontend/src/ShowSellRoutes.tsx`
no longer gates `/show-sell/*`, so no journey step depends on the group and the script's identity table
asks for no membership at all; `up` now removes every fixture identity from
`show-sell-preview`, which clears the three members recorded above.

Because `up` generates a **new password every run**, rotating on purpose is
fine but rotating by accident is not: if the passwords are already distributed
to a QA environment, a drifted `show-sell-preview` membership needs no repair —
the group is retired and nothing reads it — so leave the pool alone rather than
re-running `up`.
