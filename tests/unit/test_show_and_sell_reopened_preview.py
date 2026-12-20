"""Wave 6.4 — the preview a reopened event is approved against (§5.1.2 with §8.7).

``finalizeShowAndSell`` on a reopened event demands a return count for *every* product
the new version lists, because the quantity that sold lives in the sale rows this version
is correcting and the allocation rows the first version settled are already ``RELEASED``.
The preview is the form that screen fills in, so a preview that reports return lines only
for ``OPEN`` allocations draws a form that cannot be completed: the Kernel counts the
boxes in front of it, sends exactly what the preview named, and the approval answers
``RETURN_INPUT_INCOMPLETE`` for products nobody was asked about.

These cases are the same writes the reopen card drives — a real first approval, a real
reopen — with the preview read on the other side of them.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

import pytest

from src.handlers.show_and_sell_operations import (
    SHOW_AND_SELL_FINALIZATION_PREVIEW_FIELD,
)
from src.utils import show_and_sell_models as ssm
from tests.unit.show_sell_fixtures import (
    dispatch_unit_event,
    seed_show_sell_fixtures,
    unit_operation_event,
)
from tests.unit.test_show_and_sell_finalization import _ok
from tests.unit.test_show_and_sell_finalization_preview import A_SCOUT, B_SCOUT, ENDED_EVENT
from tests.unit.test_show_and_sell_reopening import _approved, _reopen
from tests.unit.test_show_and_sell_sales import OTHER_PRODUCT, PRODUCT, _offer_products


@pytest.fixture
def world(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    inventory_table: Any,
    show_and_sells_table: Any,
) -> Dict[str, Any]:
    """The approved-version world the reopen and first-finalization cases use."""
    seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    _offer_products(catalogs_table, 4)
    return {
        "show_and_sells": show_and_sells_table,
        "inventory": inventory_table,
        "catalogs": catalogs_table,
        "units": units_table,
        "unit_campaigns": unit_campaigns_table,
    }


def _preview() -> Any:
    return dispatch_unit_event(
        unit_operation_event(
            SHOW_AND_SELL_FINALIZATION_PREVIEW_FIELD, "Avery", arguments={"showAndSellId": ENDED_EVENT}
        ),
        None,
    )


def _widen_products(world: Dict[str, Any], products: List[str]) -> None:
    """List another product on the reopened event, as §8.6 does when the catalog grows."""
    world["show_and_sells"].update_item(
        Key=ssm.event_metadata_key(ENDED_EVENT),
        UpdateExpression=f"SET #{ssm.PRODUCT_IDS_ATTRIBUTE} = :products",
        ExpressionAttributeNames={f"#{ssm.PRODUCT_IDS_ATTRIBUTE}": ssm.PRODUCT_IDS_ATTRIBUTE},
        ExpressionAttributeValues={":products": products},
    )


def _save_allocation_draft(world: Dict[str, Any], draft: Dict[str, int]) -> None:
    """Raise a reopened event's target for one product, as the allocation draft mutation does."""
    world["show_and_sells"].update_item(
        Key=ssm.event_metadata_key(ENDED_EVENT),
        UpdateExpression=f"SET #{ssm.ALLOCATION_DRAFT_ATTRIBUTE} = :draft",
        ExpressionAttributeNames={f"#{ssm.ALLOCATION_DRAFT_ATTRIBUTE}": ssm.ALLOCATION_DRAFT_ATTRIBUTE},
        ExpressionAttributeValues={":draft": draft},
    )


def _shapes(lines: List[Dict[str, Any]]) -> List[Tuple[str, int, int, int]]:
    return [(line["productId"], line["allocatedQty"], line["soldQty"], line["expectedQty"]) for line in lines]


def test_a_reopened_preview_names_every_product_the_re_approval_must_count(world: Dict[str, Any]) -> None:
    """Every listed product gets a line, on the target the re-approval publishes.

    The released row's own target is the target when no draft raised it, so the twelve
    boxes that sold are allocated twelve and expect nothing back; a product that joined
    while the event was open again has no allocation row at all and answers zero rather
    than disappearing from the list.
    """
    _approved(world)
    _ok(_reopen(world, key="reopen-lines"))
    _widen_products(world, [PRODUCT, OTHER_PRODUCT])

    assert _shapes(_ok(_preview())["returnLines"]) == [
        (PRODUCT, 12, 12, 0),
        (OTHER_PRODUCT, 0, 0, 0),
    ]


def test_the_preview_reports_the_target_the_kernel_raised_while_reopened(world: Dict[str, Any]) -> None:
    """A saved allocation draft moves the preview's numbers, exactly as it moves the plan.

    Fourteen allocated against twelve sold is an expected return of two, which is the
    count the approval then requires — so the box count the Kernel types is the one the
    approval accepts, on the first try.
    """
    _approved(world)
    _ok(_reopen(world, key="reopen-target"))
    _save_allocation_draft(world, {PRODUCT: 14})

    assert _shapes(_ok(_preview())["returnLines"]) == [(PRODUCT, 14, 12, 2)]


def test_a_reopened_preview_is_a_whole_picture_not_only_return_lines(world: Dict[str, Any]) -> None:
    """The reopened answer keeps the pool, the shares and the cash it would publish.

    Reopening to correct a box count must not leave the screen with half a picture: the
    pool and the Scout shares are computed from the same sales the retired version
    approved, and the event version the answer names is the reopened event's own, which
    is what the approval has to be sent as ``expectedVersion``.
    """
    _approved(world)
    _ok(_reopen(world, key="reopen-pool"))

    answer = _ok(_preview())
    assert answer["wholePoolCents"] == 6000
    assert sorted((row["profileId"], row["baseAmountCents"]) for row in answer["baseAllocations"]) == sorted(
        [(A_SCOUT, 4000), (B_SCOUT, 2000)]
    )
    assert answer["cashPreview"]["calculatedExpectedCents"] == 6000
    assert answer["unassignedCents"] == 0
    assert answer["eventVersion"] == int(
        world["show_and_sells"].get_item(Key=ssm.event_metadata_key(ENDED_EVENT))["Item"][ssm.VERSION_ATTRIBUTE]
    )
    assert _shapes(answer["returnLines"]) == [(PRODUCT, 12, 12, 0)]
