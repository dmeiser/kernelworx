from __future__ import annotations

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage

UNIT_ROUTE = "/show-sell/units"
JOIN_ROUTE = "/show-sell/join"

ID_CREATE_UNIT = "create-unit"
ID_UNIT_LIST = "unit-list"
ID_UNIT_LIST_EMPTY = "unit-list-empty"
ID_INVITE_CODE_INPUT = "invite-code"
ID_REDEEM_INVITE = "redeem-invite"
ID_REDEEM_SUCCESS = "redeem-success"
PREFIX_OPEN_UNIT = "open-unit-"

DUPLICATE_UNIT_HEADING = "A Unit with these details already exists"

ID_TAB_SETTINGS = "tab-settings"
ID_TAB_ACCESS = "tab-access"
ID_TAB_CAMPAIGNS = "tab-campaigns"
ID_TAB_ROSTER = "tab-roster"
ID_UNIT_TYPE = "unit-type"
ID_UNIT_NUMBER = "unit-number"
ID_UNIT_CITY = "unit-city"
ID_UNIT_STATE = "unit-state"
ID_UNIT_DISPLAY_NAME = "unit-display-name"
ID_FORM_DIALOG_CONFIRM = "form-dialog-confirm"

ID_CREATE_INVITE = "create-invite"
ID_ACTIVE_INVITE_COUNT = "active-invite-count"
ID_INVITE_CODE_VALUE = "invite-code-value"
PREFIX_INVITE_ROW = "invite-row-"
PREFIX_ADMIN_ROW = "admin-row-"
PREFIX_GRANT_REVOKE = "revoke-"

ID_CREATE_CAMPAIGN = "create-campaign"
ID_CAMPAIGN_NAME = "campaign-name"
ID_CREATED_CAMPAIGN_NOTE = "created-campaign-note"
ID_CREATED_JOIN_CODE = "created-join-code"
ID_ROSTER_COUNT = "roster-count"

ID_TAB_INVENTORY = "tab-inventory"
ID_TAB_CUSTODY = "tab-custody"
ID_TAB_ORDERS = "tab-orders"
ID_INVENTORY_COUNT = "position-count"
ID_CUSTODY_TOTAL = "custody-total"
ID_RECORD_CUSTODY_SALE = "record-custody-sale"
ID_FULFILLMENT_CAMPAIGN = "fulfillment-campaign"
ID_NO_ORDER_SELECTED = "no-order-selected-note"
PREFIX_INVENTORY_ROW = "position-row-"
PREFIX_CUSTODY_SCOUT_HELD = "custody-scout-held-"
PREFIX_ORDER_BLOCK = "order-block-"
PREFIX_LINE_ROW = "line-row-"
PREFIX_LINE_FULFILLED = "line-fulfilled-"
PREFIX_LINE_OWED = "line-owed-"

STAGE_TWO_TAB_CONTROLS: dict[str, str] = {
    ID_TAB_INVENTORY: ID_INVENTORY_COUNT,
    ID_TAB_CUSTODY: ID_CUSTODY_TOTAL,
    ID_TAB_ORDERS: ID_RECORD_CUSTODY_SALE,
}

INVENTORY_COLUMNS: dict[str, str] = {
    "kernelPhysicalQty": "position-kernel-",
    "soldInPossessionQty": "position-sold-",
    "sellableKernelQty": "position-sellable-",
    "assignedOpenQty": "position-assigned-",
    "unassignedKernelQty": "position-unassigned-",
    "assignmentOverageQty": "position-overage-",
    "withScoutQty": "position-with-scout-",
    "totalUnitOwnedUndeliveredQty": "position-owned-",
    "councilOnOrderQty": "position-on-order-",
}
ID_JOIN_PROFILE_EMPTY = "join-profile-empty"
PREFIX_CAMPAIGN_ROW = "campaign-row-"
PREFIX_CAMPAIGN_STATUS = "campaign-status-"
PREFIX_ROSTER_LINK = "roster-"
PREFIX_CAMPAIGN_TOGGLE = "toggle-"
PREFIX_JOIN_CODE = "join-code-"
PREFIX_REVEAL_JOIN_CODE = "reveal-"
PREFIX_ROSTER_ROW = "roster-row-"
PREFIX_ROSTER_STATUS = "roster-status-"
PREFIX_REMOVE_MEMBER = "remove-member-"

ID_JOIN_CODE_INPUT = "join-code-input"
ID_JOIN_PROFILE = "join-profile"
ID_LOOKUP_JOIN_CODE = "lookup-join-code"
ID_JOIN_PREVIEW = "join-preview"
ID_SUBMIT_JOIN = "submit-join"
ID_JOIN_SUCCESS = "join-success"
PREFIX_JOIN_PROFILE_OPTION = "join-profile-option-"

CODE_MASK_SELECTORS: tuple[str, ...] = (
    "[data-testid='invite-code-value']",
    "[data-testid^='invite-row-']",
    "[data-testid^='join-code']",
    "[data-testid='created-join-code']",
)


def code_mask_locators(page: Page) -> list[Locator]:
    return [page.locator(selector) for selector in CODE_MASK_SELECTORS]


def profile_key(profile_id: str) -> str:
    return profile_id.removeprefix("PROFILE#")


class ShowSellPage(BasePage):
    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def _id_suffixes(self, prefix: str) -> list[str]:
        return list(
            self.page.evaluate(
                """
                (prefix) => Array.from(document.querySelectorAll('[data-testid]'))
                    .map((element) => element.getAttribute('data-testid') || '')
                    .filter((value) => value.startsWith(prefix))
                    .map((value) => value.slice(prefix.length))
                """,
                prefix,
            )
        )

    def _fill_field(self, scope: Locator, test_id: str, value: str) -> None:
        scope.get_by_test_id(test_id).locator("input").fill(value)

    def _combobox(self, scope: Locator, test_id: str) -> Locator:
        return scope.get_by_test_id(test_id).locator('[role="combobox"]')

    def _combobox_by_label(self, scope: Locator, label_text: str) -> Locator:
        return scope.locator(f'.MuiFormControl-root:has(label:has-text("{label_text}")) [role="combobox"]')

    def _confirm_open_dialog(self) -> None:
        dialog = self.page.get_by_role("dialog").last
        expect(dialog).to_be_visible(timeout=10_000)
        dialog.locator("div.MuiDialogActions-root button").last.click()
        self.wait_for_loading()

    def open_tab(self, test_id: str) -> None:
        self.page.get_by_test_id(test_id).click()
        self.wait_for_loading()

    def route_opens(self, path: str, control_test_id: str) -> bool:
        self.navigate(path)
        self.wait_for_loading()
        if "/show-sell" not in self.page.url:
            return False
        return self.page.get_by_test_id(control_test_id).count() > 0

    def units_show_empty_state(self) -> bool:
        self.wait_for_loading()
        empty = self.page.get_by_test_id(ID_UNIT_LIST_EMPTY).count() > 0
        listed = self.page.get_by_test_id(ID_UNIT_LIST).count() > 0
        return empty or listed

    def goto_units(self) -> None:
        self.navigate(UNIT_ROUTE)
        self.wait_for_loading()
        expect(self.page.get_by_test_id(ID_CREATE_UNIT)).to_be_visible(timeout=15_000)

    def goto_unit(self, unit_id: str) -> None:
        self.navigate(f"{UNIT_ROUTE}/{unit_id}")
        self.wait_for_loading()
        expect(self.page.get_by_test_id(ID_TAB_SETTINGS)).to_be_visible(timeout=15_000)

    def open_unit(self, unit_id: str) -> None:
        self.page.get_by_test_id(f"open-unit-{unit_id}").click()
        self.wait_for_loading()

    def create_unit(
        self, *, unit_type: str, unit_number: str, city: str, state: str, display_name: str
    ) -> tuple[str, bool]:
        known = set(self._id_suffixes(PREFIX_OPEN_UNIT))
        rows = self.page.locator(f"[data-testid^='{PREFIX_OPEN_UNIT}']")
        target = len(known) + 1
        self.page.get_by_test_id(ID_CREATE_UNIT).click()
        dialog = self.wait_for_dialog("Create a Unit")
        self._combobox(dialog, ID_UNIT_TYPE).click()
        self.page.get_by_role("option", name=unit_type, exact=True).click()
        self._fill_field(dialog, ID_UNIT_NUMBER, unit_number)
        self._fill_field(dialog, ID_UNIT_CITY, city)
        self._fill_field(dialog, ID_UNIT_STATE, state)
        self._fill_field(dialog, ID_UNIT_DISPLAY_NAME, display_name)
        dialog.get_by_test_id(ID_FORM_DIALOG_CONFIRM).click()

        duplicate = self.page.get_by_text(DUPLICATE_UNIT_HEADING)
        duplicate_taken = False
        for attempt in range(1, 4):
            try:
                expect(rows).to_have_count(target, timeout=15_000)
                break
            except AssertionError as exc:
                if not duplicate_taken and duplicate.count() > 0:
                    self._confirm_open_dialog()
                    duplicate_taken = True
                    continue
                if attempt == 3:
                    said = self.page.locator("[role='alert']").all_inner_texts()
                    raise AssertionError(
                        f"no new Unit row appeared: expected {target} rows, the page said {said or 'nothing'}"
                    ) from exc

        new_ids = [candidate for candidate in self._id_suffixes(PREFIX_OPEN_UNIT) if candidate not in known]
        assert len(new_ids) == 1, f"expected exactly one new Unit row, saw {new_ids}"
        return new_ids[0], duplicate_taken

    def create_invite(self) -> str:
        self.page.get_by_test_id(ID_CREATE_INVITE).click()
        note = self.page.get_by_test_id(ID_INVITE_CODE_VALUE)
        expect(note).to_be_visible(timeout=20_000)
        code = note.inner_text().rsplit(":", 1)[-1].strip()
        assert len(code) == 16, f"expected a 16-character invite code, got {code!r}"
        expect(self.page.get_by_test_id(f"{PREFIX_INVITE_ROW}{code}")).to_be_visible(timeout=20_000)
        return code

    def redeem_invite(self, code: str) -> None:
        self.page.get_by_test_id(ID_INVITE_CODE_INPUT).fill(code)
        self.page.get_by_test_id(ID_REDEEM_INVITE).click()
        expect(self.page.get_by_test_id(ID_REDEEM_SUCCESS)).to_be_visible(timeout=20_000)

    def admin_account_ids(self) -> list[str]:
        return self._id_suffixes(PREFIX_ADMIN_ROW)

    def revoke_admin_grant(self, account_id: str) -> None:
        self.page.get_by_test_id(f"{PREFIX_GRANT_REVOKE}{account_id}").click()
        self._confirm_open_dialog()

    def wait_for_admin_grant_gone(self, account_id: str, *, attempts: int = 8) -> list[str]:
        rows: list[str] = []
        for attempt in range(attempts):
            rows = self.admin_account_ids()
            if account_id not in rows:
                return rows
            if attempt + 1 < attempts:
                self.page.reload(wait_until="networkidle")
                self.wait_for_loading()
                self.open_tab("tab-access")
        raise AssertionError(f"the grant table never dropped {account_id!r} in {attempts} reads; it shows {rows}")

    def create_campaign(self, name: str, year: str, catalog_name: str) -> tuple[str, str]:
        before = set(self._id_suffixes(PREFIX_CAMPAIGN_ROW))
        self.page.get_by_test_id(ID_CREATE_CAMPAIGN).click()
        dialog = self.wait_for_dialog("Create a campaign")
        self._fill_field(dialog, ID_CAMPAIGN_NAME, name)
        dialog.get_by_label("Campaign year").fill(year)
        self._combobox_by_label(dialog, "Catalog").click()
        listbox = self.page.get_by_role("listbox")
        option = listbox.get_by_role("option", name=catalog_name)
        try:
            expect(option).to_have_count(1, timeout=15_000)
        except AssertionError as exc:
            offered = [text for text in listbox.get_by_role("option").all_inner_texts()]
            raise AssertionError(f"catalog {catalog_name!r} was not offered; the menu showed {offered}") from exc
        option.click()
        dialog.get_by_test_id(ID_FORM_DIALOG_CONFIRM).click()
        expect(self.page.get_by_test_id(ID_CREATED_CAMPAIGN_NOTE)).to_be_visible(timeout=20_000)

        rows = self.page.locator(f"[data-testid^='{PREFIX_CAMPAIGN_ROW}']")
        try:
            expect(rows).to_have_count(len(before) + 1, timeout=20_000)
        except AssertionError as exc:
            raise AssertionError(
                f"expected exactly one new campaign row: the panel shows {self._id_suffixes(PREFIX_CAMPAIGN_ROW)}"
            ) from exc
        new_ids = [campaign_id for campaign_id in self._id_suffixes(PREFIX_CAMPAIGN_ROW) if campaign_id not in before]
        assert len(new_ids) == 1, f"expected exactly one new campaign row, saw {new_ids}"
        join_code = self.page.get_by_test_id(ID_CREATED_JOIN_CODE).inner_text().strip()
        assert len(join_code) == 16, f"expected a 16-character join code, got {join_code!r}"
        return new_ids[0], join_code

    def campaign_status(self, campaign_id: str) -> str:
        chip = self.page.get_by_test_id(f"{PREFIX_CAMPAIGN_STATUS}{campaign_id}")
        expect(chip).to_be_visible(timeout=15_000)
        expect(chip).not_to_have_text("", timeout=30_000)
        return chip.inner_text().strip()

    def wait_for_campaign_status(self, campaign_id: str, expected: str, *, timeout: int = 30_000) -> str:
        chip = self.page.get_by_test_id(f"{PREFIX_CAMPAIGN_STATUS}{campaign_id}")
        expect(chip).to_be_visible(timeout=15_000)
        try:
            expect(chip).to_have_text(expected, timeout=timeout)
        except AssertionError as exc:
            raise AssertionError(
                f"the Unit Campaign status chip never read {expected!r}; it reads {chip.inner_text().strip()!r}"
            ) from exc
        return chip.inner_text().strip()

    def close_campaign(self, campaign_id: str) -> None:
        self.page.get_by_test_id(f"{PREFIX_CAMPAIGN_TOGGLE}{campaign_id}").click()
        self._confirm_open_dialog()

    def open_campaign_roster(self, campaign_id: str) -> None:
        self.page.get_by_test_id(f"{PREFIX_ROSTER_LINK}{campaign_id}").click()
        self.wait_for_loading()
        expect(self.page.get_by_test_id(ID_ROSTER_COUNT)).to_be_visible(timeout=15_000)

    def roster_profile_ids(self) -> list[str]:
        return self._id_suffixes(PREFIX_ROSTER_ROW)

    def roster_row_key(self, profile_id: str) -> str:
        wanted = profile_key(profile_id)
        rows = self.roster_profile_ids()
        for row in rows:
            if profile_key(row) == wanted:
                return row
        raise AssertionError(f"the roster does not list profile {profile_id!r}; it shows {rows}")

    def wait_for_roster_row(self, profile_id: str, *, attempts: int = 8) -> list[str]:
        wanted = profile_key(profile_id)
        rows: list[str] = []
        for _ in range(attempts):
            rows = self.roster_profile_ids()
            if any(profile_key(row) == wanted for row in rows):
                return rows
            self.page.reload(wait_until="networkidle")
            self.wait_for_loading()
        raise AssertionError(f"the roster never listed {profile_id!r} in {attempts} reads; it shows {rows}")

    def roster_can_remove(self, profile_id: str) -> bool:
        try:
            row = self.roster_row_key(profile_id)
        except AssertionError:
            return False
        return self.page.get_by_test_id(f"{PREFIX_REMOVE_MEMBER}{row}").count() > 0

    def remove_roster_member(self, profile_id: str) -> str:
        row = self.roster_row_key(profile_id)
        self.page.get_by_test_id(f"{PREFIX_REMOVE_MEMBER}{row}").click()
        self._confirm_open_dialog()
        return row

    def roster_statuses(self, profile_id: str) -> list[str]:
        wanted = profile_key(profile_id)
        return [
            self.page.get_by_test_id(f"{PREFIX_ROSTER_STATUS}{row}").inner_text().strip()
            for row in self.roster_profile_ids()
            if profile_key(row) == wanted
        ]

    def wait_for_roster_removal(self, profile_id: str, *, attempts: int = 8) -> list[str]:
        statuses: list[str] = []
        for _ in range(attempts):
            statuses = self.roster_statuses(profile_id)
            if statuses and all(status == "Removed" for status in statuses) and not self.roster_can_remove(profile_id):
                return statuses
            self.page.reload(wait_until="networkidle")
            self.wait_for_loading()
        raise AssertionError(
            f"the roster never read {profile_id!r} as Removed in {attempts} reads; "
            f"it reads {statuses} and still offers removal: {self.roster_can_remove(profile_id)}"
        )

    def goto_join(self) -> None:
        self.navigate(JOIN_ROUTE)
        self.wait_for_loading()
        expect(self.page.get_by_test_id(ID_LOOKUP_JOIN_CODE)).to_be_visible(timeout=15_000)

    def join_unit_campaign(self, join_code: str, profile_id: str) -> str:
        self.page.get_by_test_id(ID_JOIN_CODE_INPUT).fill(join_code)
        self.page.get_by_test_id(ID_LOOKUP_JOIN_CODE).click()
        expect(self.page.get_by_test_id(ID_JOIN_PREVIEW)).to_be_visible(timeout=20_000)
        picker = self.page.get_by_test_id(ID_JOIN_PROFILE)
        expect(picker).to_be_visible(timeout=15_000)
        self._combobox(self.page, ID_JOIN_PROFILE).click()
        if self.page.get_by_test_id(ID_JOIN_PROFILE_EMPTY).count() > 0:
            raise AssertionError("the join picker is empty: the Scout profile has no campaign to attach")
        wanted = profile_key(profile_id)
        offered = self._id_suffixes(PREFIX_JOIN_PROFILE_OPTION)
        matches = [suffix for suffix in offered if profile_key(suffix) == wanted]
        assert matches, f"the join picker does not offer {profile_id!r}; it offers {offered}"
        option = self.page.get_by_test_id(f"{PREFIX_JOIN_PROFILE_OPTION}{matches[0]}")
        expect(option).to_be_visible(timeout=10_000)
        assert option.get_attribute("aria-disabled") != "true", (
            f"the picker offers {profile_id!r} but disables it: that profile has no current Scout Campaign to attach"
        )
        option.click()
        self.page.get_by_test_id(ID_SUBMIT_JOIN).click()
        expect(self.page.get_by_test_id(ID_JOIN_SUCCESS)).to_be_visible(timeout=25_000)
        return matches[0]

    def goto_unit_campaign(self, unit_id: str, campaign_id: str) -> None:
        self.navigate(f"{UNIT_ROUTE}/{unit_id}/campaigns/{campaign_id}")
        self.wait_for_loading()
        expect(self.page.get_by_test_id(ID_TAB_INVENTORY)).to_be_visible(timeout=15_000)

    def open_stage_two_tab(self, tab_test_id: str) -> None:
        control = STAGE_TWO_TAB_CONTROLS.get(tab_test_id)
        assert control is not None, (
            f"{tab_test_id!r} is not a Stage 2 tab; known tabs: {sorted(STAGE_TWO_TAB_CONTROLS)}"
        )
        self.open_tab(tab_test_id)
        expect(self.page.get_by_test_id(control)).to_be_visible(timeout=20_000)

    def _cell_text(self, stem: str, key: str) -> str:
        cell = self.page.get_by_test_id(f"{stem}{key}")
        return "" if cell.count() == 0 else (cell.first.inner_text() or "").strip()

    def _reopen_tab(self, tab_test_id: str, campaign_name: str | None = None) -> None:
        self.page.reload(wait_until="networkidle")
        self.wait_for_loading()
        self.open_stage_two_tab(tab_test_id)
        if campaign_name is not None:
            self.select_fulfillment_campaign(campaign_name)

    def _test_id_suffixes(self, prefix: str) -> list[str]:
        suffixes: list[str] = []
        for element in self.page.query_selector_all(f"[data-testid^='{prefix}']"):
            test_id = element.get_attribute("data-testid") or ""
            if test_id:
                suffixes.append(test_id[len(prefix) :])
        return suffixes

    def inventory_product_ids(self) -> list[str]:
        return self._test_id_suffixes(PREFIX_INVENTORY_ROW)

    def wait_for_inventory_position(self, product_id: str, *, attempts: int = 8) -> dict[str, int]:
        seen: list[str] = []
        for attempt in range(attempts):
            seen = self.inventory_product_ids()
            if product_id in seen or any(row.endswith(product_id) for row in seen):
                row_key = next(row for row in seen if row == product_id or row.endswith(product_id))
                cells: dict[str, int] = {}
                for quantity, stem in INVENTORY_COLUMNS.items():
                    text = self._cell_text(stem, row_key)
                    if text:
                        cells[quantity] = int(text)
                return cells
            if attempt + 1 < attempts:
                self._reopen_tab(ID_TAB_INVENTORY)
        raise AssertionError(
            f"the Stock tab never showed a position row for {product_id!r} in {attempts} reads; "
            f"it shows {seen or 'no rows at all'}"
        )

    def select_fulfillment_campaign(self, campaign_name: str) -> None:
        self.page.get_by_test_id(ID_FULFILLMENT_CAMPAIGN).click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=10_000)
        options = listbox.locator('[role="option"]:not([aria-disabled="true"])')
        expect(options.first).to_be_visible(timeout=10_000)
        wanted = options.filter(has_text=campaign_name)
        if wanted.count() == 0:
            offered = [option.inner_text() for option in options.all()]
            raise AssertionError(
                f"the Order fulfillment tab's Scout picker does not offer {campaign_name!r}; it offers {offered}"
            )
        wanted.first.click()
        self.wait_for_loading()

    def fulfillment_notes(self) -> list[str]:
        notes = []
        for test_id in (ID_NO_ORDER_SELECTED, "no-campaign-note", "no-orders-note"):
            note = self.page.get_by_test_id(test_id)
            if note.count() > 0:
                notes.append(f"{test_id}: {(note.first.inner_text() or '').strip()}")
        return notes

    def custody_scout_totals(self) -> dict[str, int]:
        totals: dict[str, int] = {}
        for element in self.page.query_selector_all(f"[data-testid^='{PREFIX_CUSTODY_SCOUT_HELD}']"):
            test_id = element.get_attribute("data-testid") or ""
            text = (element.inner_text() or "").strip()
            if text:
                totals[test_id.removeprefix(PREFIX_CUSTODY_SCOUT_HELD)] = int(text)
        return totals

    def custody_line_test_ids(self) -> list[str]:
        return [f"custody-line{suffix}" for suffix in self._test_id_suffixes("custody-line-")]

    def wait_for_custody_held(self, profile_id: str, *, attempts: int = 8) -> int:
        wanted = profile_key(profile_id)
        seen: list[str] = []
        for attempt in range(attempts):
            totals = self.custody_scout_totals()
            seen = sorted(totals)
            for key, held in totals.items():
                if wanted and wanted in key:
                    return held
            if attempt + 1 < attempts:
                self._reopen_tab(ID_TAB_CUSTODY)
        raise AssertionError(f"the Scout custody tab never showed {profile_id!r} in {attempts} reads; it shows {seen}")

    def custody_line_qty(self, profile_id: str, product_id: str) -> int | None:
        for suffix in self._test_id_suffixes("custody-line-qty-"):
            if profile_key(profile_id) in suffix and product_id in suffix:
                return int((self._cell_text("custody-line-qty-", suffix) or "0"))
        return None

    def wait_for_order_line(
        self,
        line_item_id: str,
        *,
        campaign_name: str | None = None,
        attempts: int = 8,
    ) -> tuple[int, int]:
        seen: list[str] = []
        for attempt in range(attempts):
            seen = self._test_id_suffixes(PREFIX_LINE_ROW)
            if line_item_id in seen or any(row.endswith(line_item_id) for row in seen):
                return self.order_line_quantities(line_item_id)
            if attempt + 1 < attempts:
                self._reopen_tab(ID_TAB_ORDERS, campaign_name)
        raise AssertionError(
            f"the Order fulfillment tab never showed line {line_item_id!r} in {attempts} reads; "
            f"it shows lines {seen or 'none'} and says {self.fulfillment_notes() or 'nothing about being empty'}"
        )

    def order_line_quantities(self, line_item_id: str) -> tuple[int, int]:
        fulfilled = self._cell_text(PREFIX_LINE_FULFILLED, line_item_id)
        owed = self._cell_text(PREFIX_LINE_OWED, line_item_id)
        assert fulfilled and owed, (
            f"the fulfillment tab shows no quantities for line {line_item_id!r}; "
            f"line cells on screen: {self._test_id_suffixes(PREFIX_LINE_FULFILLED)}"
        )
        return int(fulfilled), int(owed)

    def order_block_ids(self) -> list[str]:
        return self._test_id_suffixes(PREFIX_ORDER_BLOCK)

    def stage_two_notes(self) -> list[str]:
        notes = []
        for test_id in ("catalog-mismatch-note", "no-campaign-note", "no-eligible-note", "no-orders-note"):
            note = self.page.get_by_test_id(test_id)
            if note.count() > 0:
                notes.append(f"{test_id}: {(note.first.inner_text() or '').strip()}")
        return notes

    def code_mask_locators(self) -> list[Locator]:
        return code_mask_locators(self.page)
