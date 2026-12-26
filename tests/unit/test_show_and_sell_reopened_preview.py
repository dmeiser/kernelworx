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
    world["show_and_sells"].update_item(
        Key=ssm.event_metadata_key(ENDED_EVENT),
        UpdateExpression=f"SET #{ssm.PRODUCT_IDS_ATTRIBUTE} = :products",
        ExpressionAttributeNames={f"#{ssm.PRODUCT_IDS_ATTRIBUTE}": ssm.PRODUCT_IDS_ATTRIBUTE},
        ExpressionAttributeValues={":products": products},
    )


def _save_allocation_draft(world: Dict[str, Any], draft: Dict[str, int]) -> None:
    world["show_and_sells"].update_item(
        Key=ssm.event_metadata_key(ENDED_EVENT),
        UpdateExpression=f"SET #{ssm.ALLOCATION_DRAFT_ATTRIBUTE} = :draft",
        ExpressionAttributeNames={f"#{ssm.ALLOCATION_DRAFT_ATTRIBUTE}": ssm.ALLOCATION_DRAFT_ATTRIBUTE},
        ExpressionAttributeValues={":draft": draft},
    )


def _shapes(lines: List[Dict[str, Any]]) -> List[Tuple[str, int, int, int]]:
    return [(line["productId"], line["allocatedQty"], line["soldQty"], line["expectedQty"]) for line in lines]


def test_a_reopened_preview_names_every_product_the_re_approval_must_count(world: Dict[str, Any]) -> None:
    _approved(world)
    _ok(_reopen(world, key="reopen-lines"))
    _widen_products(world, [PRODUCT, OTHER_PRODUCT])

    assert _shapes(_ok(_preview())["returnLines"]) == [
        (PRODUCT, 12, 12, 0),
        (OTHER_PRODUCT, 0, 0, 0),
    ]


def test_the_preview_reports_the_target_the_kernel_raised_while_reopened(world: Dict[str, Any]) -> None:
    _approved(world)
    _ok(_reopen(world, key="reopen-target"))
    _save_allocation_draft(world, {PRODUCT: 14})

    assert _shapes(_ok(_preview())["returnLines"]) == [(PRODUCT, 14, 12, 2)]


def test_a_reopened_preview_is_a_whole_picture_not_only_return_lines(world: Dict[str, Any]) -> None:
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
