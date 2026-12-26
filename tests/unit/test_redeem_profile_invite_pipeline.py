"""Pipeline contract for redeemProfileInvite: the share write and the invite
consumption must run as ONE atomic step.

The old pipeline stamped the share (`create_share`) and deleted the invite
(`mark_invite_used`) as two separate operations. That left a TOCTOU window: a
failure between the two could consume the invite without stamping the share,
and two concurrent redemptions could both pass the single-use checks before
either write landed - one invite, two shares. `redeem_invite_atomic_fn.js` now
runs the DeleteItem and the PutItem inside a single TransactWriteItems (commit
or cancel together), so the pipeline must not reference `create_share` or
`mark_invite_used` at all: #436's "create before consume" contract is
subsumed by atomicity.

These tests parse the OpenTofu configuration into a semantic model (via
python-hcl2) and assert the contract directly against
resolvers_mutations.tf.
"""

from __future__ import annotations

from pathlib import Path

import hcl2

REPO_ROOT = Path(__file__).resolve().parents[2]
RESOLVERS_MUTATIONS = REPO_ROOT / "tofu" / "application" / "modules" / "appsync" / "resolvers_mutations.tf"

EXPECTED_PIPELINE = [
    "aws_appsync_function.lookup_invite.function_id",
    "aws_appsync_function.verify_invite_owner_current.function_id",
    "aws_appsync_function.check_existing_share.function_id",
    "aws_appsync_function.redeem_invite_atomic.function_id",
]


def _norm(value):
    """Decode a python-hcl2 scalar: strip its quote wrapper and ${...} interpolation."""
    if isinstance(value, str):
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        if value.startswith("${") and value.endswith("}"):
            value = value[2:-1]
    return value


def _redeem_profile_invite_resolver():
    with RESOLVERS_MUTATIONS.open() as handle:
        parsed = hcl2.load(handle)
    for block in parsed["resource"]:
        for type_name, named in block.items():
            if _norm(type_name) != "aws_appsync_resolver":
                continue
            for resolver_name, attrs in named.items():
                if _norm(resolver_name) == "redeem_profile_invite":
                    return attrs
    raise AssertionError("redeem_profile_invite resolver missing from resolvers_mutations.tf")


def _pipeline_functions():
    resolver = _redeem_profile_invite_resolver()
    assert _norm(resolver.get("kind", "")) == "PIPELINE", "redeemProfileInvite must stay a PIPELINE resolver"
    return [_norm(str(fn)) for fn in resolver.get("pipeline_config", [{}])[0].get("functions", [])]


def test_redeem_profile_invite_runs_the_atomic_redemption_step():
    """The share write and invite consume happen in redeem_invite_atomic, after
    the lookup/ownership/existing-share checks that reject before it runs."""
    assert _pipeline_functions() == EXPECTED_PIPELINE, (
        f"unexpected redeemProfileInvite pipeline: {_pipeline_functions()}"
    )


def test_redeem_profile_invite_pipeline_drops_the_non_atomic_pair():
    """create_share and mark_invite_used must not appear: running them as
    separate operations re-opens the TOCTOU window the atomic step closes
    (an invite consumed without its share, or one invite stamping two shares
    under concurrent redemptions)."""
    pipeline = _pipeline_functions()
    assert not any("create_share" in fn for fn in pipeline), (
        f"create_share must not run alongside redeem_invite_atomic (the atomic step stamps the share): {pipeline}"
    )
    assert not any("mark_invite_used" in fn for fn in pipeline), (
        f"mark_invite_used must not run alongside redeem_invite_atomic (the atomic step consumes the invite): {pipeline}"
    )
