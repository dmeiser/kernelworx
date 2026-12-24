import pathlib

from playwright.sync_api import Error, Locator, Page, expect

from .base_page import BasePage


class PaymentPage(BasePage):
    PATH: str = "/payment-methods"

    _ADD_BTN: str = "Add Payment Method"
    _DIALOG_FIELD_LABEL: str = "Payment Method Name"
    _DIALOG_SUBMIT_BTN: str = "Create"
    _DELETE_DIALOG_TITLE: str = "Delete Payment Method"
    _DELETE_BTN: str = "Delete"

    _EDIT_BTN_TEMPLATE: str = "Edit {name}"
    _UPLOAD_QR_BTN_TEMPLATE: str = "Upload QR code for {name}"
    _DELETE_QR_BTN_TEMPLATE: str = "Delete QR code for {name}"
    _VIEW_QR_BTN_TEMPLATE: str = "View QR code for {name}"

    _EDIT_DIALOG_TITLE: str = "Edit Payment Method"
    _EDIT_DIALOG_SUBMIT_BTN: str = "Update"

    _UPLOAD_QR_DIALOG_TITLE_TEMPLATE: str = "Upload QR Code for {name}"
    _UPLOAD_QR_FILE_INPUT_LABEL: str = "Select QR code image"
    _UPLOAD_QR_UPLOAD_BTN: str = "Upload"
    _QR_PREVIEW_ALT: str = "QR code preview"
    _QR_VIEW_ALT_TEMPLATE: str = "QR code for {name}"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self) -> None:
        self.navigate(self.PATH)
        self.wait_for_loading()

    def _add_button(self) -> Locator:
        return self.get_by_role_button(self._ADD_BTN)

    def _dialog_name_input(self) -> Locator:
        return self.page.get_by_label(self._DIALOG_FIELD_LABEL)

    def _dialog_submit_button(self) -> Locator:
        return self.page.get_by_role("dialog").get_by_role("button", name=self._DIALOG_SUBMIT_BTN)

    def _delete_button(self, method_type: str) -> Locator:
        return self._card_for(method_type).get_by_role("button", name=f"Delete {method_type}", exact=True)

    def _delete_dialog_confirm_button(self) -> Locator:
        return self.page.get_by_role("dialog").get_by_role("button", name=self._DELETE_BTN)

    def _card_for(self, method_type: str) -> Locator:
        return self.page.locator("div.MuiCard-root").filter(has=self.page.get_by_text(method_type, exact=True))

    def _edit_button(self, method_type: str) -> Locator:
        return self._card_for(method_type).get_by_role(
            "button", name=self._EDIT_BTN_TEMPLATE.format(name=method_type), exact=True
        )

    def _upload_qr_button(self, method_type: str) -> Locator:
        return self._card_for(method_type).get_by_role(
            "button", name=self._UPLOAD_QR_BTN_TEMPLATE.format(name=method_type), exact=True
        )

    def _delete_qr_button(self, method_type: str) -> Locator:
        return self._card_for(method_type).get_by_role(
            "button", name=self._DELETE_QR_BTN_TEMPLATE.format(name=method_type), exact=True
        )

    def _view_qr_button(self, method_type: str) -> Locator:
        return self._card_for(method_type).get_by_role(
            "button", name=self._VIEW_QR_BTN_TEMPLATE.format(name=method_type), exact=True
        )

    def add_payment_method(self, method_type: str) -> None:
        self._add_button().click()
        dialog = self.wait_for_dialog("Create Payment Method")
        self._dialog_name_input().fill(method_type)
        self._dialog_submit_button().click()
        expect(dialog).to_be_hidden(timeout=10_000)
        self.wait_for_loading()
        expect(self._card_for(method_type).first).to_be_visible(timeout=10_000)

    def delete_payment_method(self, method_type: str) -> None:
        self._delete_button(method_type).click()
        dialog = self.wait_for_dialog(self._DELETE_DIALOG_TITLE)
        self._delete_dialog_confirm_button().click()
        expect(dialog).to_be_hidden(timeout=10_000)
        self.wait_for_loading()

    def rename_payment_method(self, old_name: str, new_name: str) -> None:
        self._edit_button(old_name).click()
        dialog = self.wait_for_dialog(self._EDIT_DIALOG_TITLE)
        self.page.get_by_label(self._DIALOG_FIELD_LABEL).fill(new_name)
        dialog.get_by_role("button", name=self._EDIT_DIALOG_SUBMIT_BTN, exact=True).click()
        expect(dialog).to_be_hidden(timeout=10_000)
        self.wait_for_loading()
        expect(self._card_for(new_name).first).to_be_visible(timeout=10_000)
        expect(self._card_for(old_name).first).to_be_hidden(timeout=10_000)

    def upload_qr_code(self, method_type: str, file_path: str | pathlib.Path) -> None:
        self._upload_qr_button(method_type).click()
        dialog = self.wait_for_dialog(self._UPLOAD_QR_DIALOG_TITLE_TEMPLATE.format(name=method_type))
        file_input = dialog.get_by_label(self._UPLOAD_QR_FILE_INPUT_LABEL)
        file_input.set_input_files(file_path)
        preview = dialog.get_by_alt_text(self._QR_PREVIEW_ALT)
        expect(preview).to_be_visible(timeout=10_000)
        dialog.get_by_role("button", name=self._UPLOAD_QR_UPLOAD_BTN, exact=True).click()
        expect(dialog).to_be_hidden(timeout=20_000)
        self.wait_for_loading()

    def delete_qr_code(self, method_type: str) -> None:
        self._delete_qr_button(method_type).click()
        self.wait_for_loading()

    def view_qr_code(self, method_type: str) -> Locator:
        self._view_qr_button(method_type).click()
        dialog = self.wait_for_dialog(f"QR Code for {method_type}")
        image = dialog.get_by_alt_text(self._QR_VIEW_ALT_TEMPLATE.format(name=method_type))
        expect(image).to_be_visible(timeout=10_000)
        return dialog

    def has_payment_method(self, method_type: str) -> bool:
        card = self._card_for(method_type)
        return card.first.is_visible()

    def get_payment_method_names(self) -> list[str]:
        spans = self.page.locator("div.MuiCard-root h6")
        return spans.all_inner_texts()

    def has_qr_code(self, method_type: str) -> bool:
        try:
            expect(self._view_qr_button(method_type).first).to_be_visible(timeout=10_000)
            return True
        except AssertionError, Error:
            return False
