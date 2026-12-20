import uuid
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.payment_page import PaymentPage


def _unique_method_name(base: str) -> str:
    return f"{base} {uuid.uuid4().hex[:8]}"


_QR_FIXTURE_PATH: Path = Path(__file__).resolve().parent / "fixtures" / "qr.png"


@pytest.mark.smoke
def test_payment_methods_page_loads(owner_page: Page) -> None:
    payment_page = PaymentPage(owner_page)
    payment_page.goto()

    assert payment_page.has_payment_method("Cash"), "Cash must be visible as a built-in payment method"
    assert payment_page.has_payment_method("Check"), "Check must be visible as a built-in payment method"


@pytest.mark.smoke
def test_add_payment_method(owner_page: Page) -> None:
    method_name = _unique_method_name("Venmo")
    payment_page = PaymentPage(owner_page)
    payment_page.goto()
    try:
        payment_page.add_payment_method(method_name)
        assert payment_page.has_payment_method(method_name), (
            f"Custom payment method '{method_name}' must appear after creation"
        )
    finally:
        if payment_page.has_payment_method(method_name):
            payment_page.delete_payment_method(method_name)


@pytest.mark.smoke
def test_delete_payment_method(owner_page: Page) -> None:
    method_name = _unique_method_name("Zelle")
    payment_page = PaymentPage(owner_page)
    payment_page.goto()
    payment_page.add_payment_method(method_name)
    try:
        assert payment_page.has_payment_method(method_name), (
            f"Custom payment method '{method_name}' must be present before deletion"
        )

        payment_page.delete_payment_method(method_name)
        assert not payment_page.has_payment_method(method_name), (
            f"Custom payment method '{method_name}' must not appear after deletion"
        )
    except Exception:
        if payment_page.has_payment_method(method_name):
            payment_page.delete_payment_method(method_name)
        raise


@pytest.mark.smoke
def test_rename_payment_method(owner_page: Page) -> None:
    method_name = _unique_method_name("Venmo")
    new_name = f"{method_name} Renamed"
    payment_page = PaymentPage(owner_page)
    payment_page.goto()
    payment_page.add_payment_method(method_name)
    try:
        assert payment_page.has_payment_method(method_name), (
            f"Custom payment method '{method_name}' must be present before rename"
        )

        payment_page.rename_payment_method(method_name, new_name)
        assert not payment_page.has_payment_method(method_name), (
            f"Old payment method name '{method_name}' must not appear after rename"
        )
        assert payment_page.has_payment_method(new_name), (
            f"New payment method name '{new_name}' must appear after rename"
        )
    finally:
        for name in (new_name, method_name):
            if payment_page.has_payment_method(name):
                payment_page.delete_payment_method(name)


@pytest.mark.smoke
def test_upload_and_delete_qr_code(owner_page: Page) -> None:
    if not _QR_FIXTURE_PATH.exists():
        pytest.skip(f"QR fixture not found: {_QR_FIXTURE_PATH}")

    method_name = _unique_method_name("Zelle")
    payment_page = PaymentPage(owner_page)
    payment_page.goto()
    payment_page.add_payment_method(method_name)
    try:
        assert payment_page.has_payment_method(method_name), (
            f"Custom payment method '{method_name}' must be present before QR upload"
        )

        payment_page.upload_qr_code(method_name, str(_QR_FIXTURE_PATH))
        assert payment_page.has_qr_code(method_name), f"QR code must be visible for '{method_name}' after upload"

        dialog = payment_page.view_qr_code(method_name)
        dialog.get_by_role("button", name="Close").click()
        expect(dialog).to_be_hidden(timeout=10_000)

        payment_page.delete_qr_code(method_name)
        assert not payment_page.has_qr_code(method_name), (
            f"QR code must not be visible for '{method_name}' after deletion"
        )
        assert payment_page.has_payment_method(method_name), (
            f"Payment method '{method_name}' must still exist after QR deletion"
        )
    finally:
        if payment_page.has_payment_method(method_name):
            payment_page.delete_payment_method(method_name)


@pytest.mark.smoke
def test_built_in_methods_read_only(owner_page: Page) -> None:
    payment_page = PaymentPage(owner_page)
    payment_page.goto()

    for method_name in ("Cash", "Check"):
        assert payment_page.has_payment_method(method_name), f"Built-in method '{method_name}' must be visible"
        card = payment_page._card_for(method_name)
        assert card.get_by_role("button", name=f"Edit {method_name}", exact=True).count() == 0, (
            f"Built-in method '{method_name}' must not have an Edit button"
        )
        assert card.get_by_role("button", name=f"Delete {method_name}", exact=True).count() == 0, (
            f"Built-in method '{method_name}' must not have a Delete button"
        )
