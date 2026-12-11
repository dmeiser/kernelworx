# Stage 6 scripted product review (§6.4.2)

## golden paths - answered
- lane row (journey): ladder - passing
- lane row (idemp): finalizeShowAndSell first answer - passing
- lane row (limits): id:w190-maximal-credit - passing
- lane row (preflight): the event with the maximal landable allocation set finalizes: FINALIZED, every allocation row still answered, physical stock unmoved - passing
- external record: the WORK-189 journey walk (PR #991, merged dfd5e6d2): Unit/invite/campaign/joins/receipt/allocation/signup/work/sale/finalization/reopen/correction/re-finalization, green through the full walk at the Stage 6.1 Deploy Dev run (WORK-189 card record, in_review)

## accessibility warnings - answered
- lane row (journey): finalization.guidance - passing
- external record: the journey drives only accessible handles (visible labels, role=combobox, test ids) — see tests/e2e/pages/show_sell_page.py; the product's accessible stale/missing/oversize guidance is additionally asserted at the Stage 4/5 frontend gates (Stage 2-5 checklist UI orders, green in this PR's frontend job)

## sales/We Owe - answered
- lane row (journey): sale - passing
- lane row (limits): sale total equals the line-by-line cent computation - passing
- lane row (limits): one We Owe obligation with the 400 owed items - passing
- lane row (idemp): createOrder identical replay - passing
- lane row (idemp): createOrder changed content (qty 1), same key - passing
- external record: the journey sales/finalization rows (WORK-189 record)

## exact credit - answered
- lane row (journey): oracles - passing
- lane row (limits): id:w190-maximal-credit - passing
- lane row (idemp): finalizeShowAndSell identical replay - passing
- external record: the $60 time-worked, $400 whole-event and $100/3 cent oracles walked by the journey (WORK-189 card record) and pinned at the Stage 5 unit gates (test_stage5_split_oracles.py)

## reopen - answered
- lane row (journey): finalization - passing
- lane row (idemp): finalizeShowAndSell changed content (cash 1), same key - passing
- lane row (idemp): reopenShowAndSell after the replays - passing
- external record: the journey's reopen, correction and re-finalization, retaining both finalization ids (WORK-189 card record); the limits and race lanes also reopen FINALIZED fixtures through the authorized reopenShowAndSell (race.json carries its REOPENED row), recorded rather than claimed twice

## Council Needs - answered (coverage note, not gated)
- lane row (journey): needs - passing
- external record: the journey's two RPT-06 figures at 4/8, 4/8 after one Kernel fulfillment and 3/7 after one external-Council fulfillment, with on-order and custody never subtracted (journey Council Needs oracle rows, WORK-189 card record)

## limits - answered
- lane row (limits): 20th slot accepted - passing
- lane row (limits): the 21st slot refused; the twenty already on the board unchanged - passing
- lane row (limits): capacity 101 refused; the slot keeps capacity 100 - passing
- lane row (limits): the 16-product assignment answers all sixteen or none; never a partial batch - passing
- lane row (limits): one product over its unassigned stock refuses the whole batch; no partial write of the valid 15 - passing
- lane row (limits): overlapping assignment above sellable stock returns CONFLICT; physical unchanged; no allocation row - passing
- lane row (limits): id:w190-reduction-priority-cut - passing
- lane row (limits): id:w190-width-finalize - passing
- lane row (limits): id:w190-grow-budget - passing
- lane row (preflight): an over-90-action plan answers CONFLICT with zero allocation rows written - passing
- lane row (preflight): the same key re-answers the same refusal; no marker of a committed write exists — the event version and the allocation rows are unmoved on both sides of the refusal and its replay - passing
- lane row (preflight): 13-product assignments answer accepted while the event stays finalizable, then the first over-ceiling chunk is refused with rows unchanged; the retry is refused the same way - passing

## Ruled gaps consumed from the records (each with its attribution)
- AUTH-U-03 Global-ADMIN shape (no fixture identity holds a global application ADMIN)
  - ruled on the card 2026-12-08 (Amendment A): no lane may mint a grant inside the dev pool; owner Dave supplies an approved account, and one comment restores the row; the matrix is NOT complete while it stands
- idempotency retry matrix (leaf 6.3.4, next order on this card)
  - answered by idemp.json on this card: the retry matrix runs as its own lane (each key replayed against the mutation the ladder actually consumed); the race lane carries the concurrency half and owes no idempotency rows
- the AUTH-P lane runs separately (--lane authp)
  - answered by authp.json on this card
- the AUTH-P wave-4/5 authorized answers (sale, approval, QR trio granted to a Unit Admin) - exercised under AUTH-U-01 in the auth lane record; the AUTH-P lane proves the denial half
  - ruled by the code-review send-back round: the AUTH-P surface names no Profile grant that could authorize these Unit-Admin mutations, so the granted-caller evidence lives once, under AUTH-U-01 in auth.json; authp.json carries the denial half for every persona
- the operating-limit boundaries (leaf 6.4.1) and the scripted product review (leaf 6.4.2), later orders on this card
  - answered on this card: 6.4.1 by limits.json (38 boundary rows) and preflight.json (the preflight budget rows), and 6.4.2 is this review record itself
- the scripted product review (leaf 6.4.2, the next order on this card)
  - 6.4.2 is this review record itself - the lanes name it as the only remaining order, and this verdict closes it

## Mismatch ledger (the order's two classes only)
- [explicit requirements decision] createShowAndSellSale refuses a line subtotal or a sale total above 1,000,000 cents ('subtotalCents must be at most 1000000', 'totalCents must be at most 1000000') before any write.
  - why: the cent ceilings are pinned input validation (the SDL's money contract); the largest-computed fixture was sized to sit under all of them (617,000 + 382,900 = 999,900 cents) rather than the oracle being dropped. Limits-lane rows record both the accepted boundary and the refusal, and the widest 16-product sale shapes that compute to exactly 500,000 cents each and stand ACTIVE into an approval whose pool is exactly the 1,000,000-cent bound.
- [implementation defect] finalizeShowAndSell refuses a board whose ACTIVE sale pool exceeds 1,000,000 cents ('wholePoolCents must be at most 1000000') even when every individual sale is legal; the bound is the quantity-normalizer ceiling (inventory_models.MAX_QUANTITY), not a money-specific one - the SDL's own MoneyCents contract caps cent fields at 100,000,000.
  - why: recorded as a defect against the current contract, per the Maintainer's ruling on the previous round: no owner or specification decision supports a 1,000,000-cent pool bound (the specification's §limits list does not enumerate it and the SDL's money type allows 100x that), and it is reached through the quantity normalizer rather than a deliberate money bound. The lane's oracle was not widened: the maximal fixture approves inside it (999,900-cent ACTIVE pool), the width board takes the bound exactly (1,000,000, both shape sales ACTIVE) and is accepted, and the refusal past it is asserted pre-write with the event status and version read back unmoved; recovery is the product's own voidShowAndSellSale. Reported to the card that owns the finalization money contract.
- [implementation defect] the over-allocation CONFLICT reads '1 Kernels are committed to overlapping events at <instant>, against 0 sellable' when the overage came from the SAME event's own batch against a product with zero physical stock; no other event existed.
  - why: message accuracy only: the refusal itself is correct per spec (assignments above unassigned stock are blocked), but the wording implies another event and sent a lane debug down the wrong path. Behaviour untouched; reported to the card that owns the rule.
- [implementation defect] twice on 2026-12-07 createUnitCampaign answered 'Catalog not found' (NOT_FOUND) for a USER_CREATED isPublic=false catalog by its own creator; an A/B on 2026-12-08 (same creator, same 16-product private catalog shape, same mutation) answered accepted both times.
  - why: the owner leg of the catalog visibility rule is documented in _require_usable_catalog, so the observed NOT_FOUND is a defect against the documented rule; it is classified as a defect with its reproduction state stated (twice observed, not reproduced under A/B, not further resolvable while the denied table scans stand) rather than parked. The lane fixture catalog uses isPublic=true; the visibility oracle itself was not moved.
- [implementation defect] cancelShowAndSellSignup against a stale row read from myScoutCommitments answers 'The signup changed since you read it. Re-read it and retry' (CONFLICT); for an already-cancelled place the honest answer is the history refusal ('a cancelled place stays history') the same surface gives on a fresh read.
  - why: message accuracy only: the refusal is safe — no stale-token write happens — but the version-conflict wording hides the real state. The crash-path release against ACTIVE rows read the same way cancels cleanly.
- [explicit requirements decision] assignShowAndSellInventory refuses an assignment that would make the event un-finalizable: 'N allocated product(s) and this event's participant set would need X actions to finalize, over the 90 allowed' (measured: 20 products answer inside the ceiling with no participants, 30 answer 124 actions and are refused).
  - why: the finalization-feasibility preflight (checklist §5.5.6, EVT-M-04-03) enforced where it can still be prevented. The review's first oracle misread 'excess split into independently atomic assignments' as 'any excess can be split in'; the corrected oracle — splits land exactly as far as the event stays finalizable, and the over-ceiling chunk is refused pre-write, marker-free — is what the preflight lane now asserts (4/4 green).
- [explicit requirements decision] redeemUnitInvite's idempotency fingerprint covers the redemption payload (the inviteCode envelope), not the grant fields: the same key with a different grant identity replays the original grant instead of answering INVALID_INPUT.
  - why: the key is scoped to the invite itself, so one key cannot grant twice — the shipped rule measured and pinned by the 6.3.4 lane (idemp.json); the distinction is recorded there rather than buried.

## Operational notes (recorded, not classified)
- RETRACTION (round nine): an earlier ledger entry claimed a money-refused sale CONSUMES its idempotency key. The limits lane's trio (same content under the refused key answers a refusal again; changed valid content under that key writes; a byte-identical fresh-key control writes identically) shows the refusal does not block a different request. No mechanism is claimed: recorded replay versus re-validation of the pre-write guard is not separable from these probes (the sale resolver scopes its marker by event and checks the fingerprint separately, unit_operations.py:11532), and the owner's content-as-scope ruling belongs to invite redemption. The claim sat on two probes that conflated replay with key consumption; nothing here is left classified as a defect.
- the QA sweep identity is denied dynamodb:Scan on kernelworx-{inventory,orders,order-fulfillments,show-and-sells}-ue1-dev; sweep alone leaves those tables' lane rows 'neither removed nor proven absent'. Since the review-gate rework every teardown answers them with the stage-three residue census (one product read per table, taken before teardown), so the sweep's BLOCKED lines are accepted against a named read, not assumed clean; the named permission remains the ask on the card.
- lane attempts before the outsider-event token fix left orphaned Show & Sell events (riley's outsider board per non-auth lane run) and three ACTIVE Scout commitments on the un-scannable show-and-sells table; those partitions are not enumerable without the denied Scan. The fix (a show-and-sell= sweep token for the outsider event in extra_sweep_tokens, and fixture windows scheduled past the orphans' hours) stops new residue; the earlier rows are named here as known residue.
- fixture attempts that STOPPED on shipped-contract refusals during the limits-lane rework left two named boards on the un-scannable show-and-sells table: an ACTIVE w3-shaped board from the stopped finalize-side attempt (event id starting 6dd95a6c, dataId w190sec-1209034743-1dd3 era) and the preflight board of w190sec-1209155316-9e48 (its teardown drew the under-way-cannot-cancel refusal before the close-step fix). Neither id is enumerable without the denied Scan, so they stay named residue; every later attempt runs inside the lane's own window and closes through the state-aware close step.
- accessibility warnings are gated on the journey's finalization.guidance records: each approval in the walk counts the rendered role=alert/status warnings, requires an announced live region whenever any rendered, and pins the guidance panel's aria-live=polite promise; the Stage 4/5 frontend gates keep asserting the stale/missing/oversize guidance at the component level (this PR's frontend job). No API lane records browser console warnings.

verdict: PASS