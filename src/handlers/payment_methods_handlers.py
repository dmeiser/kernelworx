"""
Payment methods Lambda handlers for AppSync resolvers.

These handlers provide S3 pre-signed URL generation for QR code uploads
and confirmations. They integrate with AppSync pipeline resolvers.
"""

from typing import TYPE_CHECKING, Any, Dict, List, Optional

from botocore.exceptions import ClientError

# Handle both Lambda (absolute) and unit test (relative) imports via the
# centralized helper (#774).
try:  # pragma: no cover
    from utils.import_fallback import import_from_utils
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.import_fallback import import_from_utils

get_caller_id = import_from_utils("appsync_types", "get_caller_id")
get_s3_client = import_from_utils("boto", "get_s3_client")
get_required_env, tables = import_from_utils("dynamodb", "get_required_env", "tables")
AppError, ErrorCode = import_from_utils("errors", "AppError", "ErrorCode")
ensure_account_id = import_from_utils("ids", "ensure_account_id")
get_logger = import_from_utils("logging", "get_logger")
(
    _delete_qr_if_exists,
    _mutate_payment_methods,
    generate_qr_code_s3_key,
    get_payment_methods,
    is_reserved_name,
    validate_qr_s3_key,
) = import_from_utils(
    "payment_methods",
    "_delete_qr_if_exists",
    "_mutate_payment_methods",
    "generate_qr_code_s3_key",
    "get_payment_methods",
    "is_reserved_name",
    "validate_qr_s3_key",
)

# The decorator stays typed for mypy via the relative import below; at runtime
# the helper resolves it in the Lambda zip (package `utils`) and in unit tests
# (package `src.utils`).
if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    with_error_handling = import_from_utils("handlers", "lambda_handler")


def _extract_and_validate_caller(event: Dict[str, Any]) -> str:
    """Extract and validate caller identity from event."""
    caller_id = get_caller_id(event)
    if not caller_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Authentication required")
    return str(caller_id)


def _validate_payment_method_name(payment_method_name: str) -> None:
    """Validate payment method name is not empty or reserved."""
    if not payment_method_name:
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method name is required")
    if is_reserved_name(payment_method_name):
        raise AppError(ErrorCode.INVALID_INPUT, f"Cannot use reserved method name '{payment_method_name}'")


def _verify_payment_method_exists(caller_id: str, payment_method_name: str) -> Dict[str, Any]:
    """Verify payment method exists and return it."""
    methods = get_payment_methods(caller_id)
    target = next((m for m in methods if m.get("name") == payment_method_name), None)
    if not target:
        raise AppError(ErrorCode.NOT_FOUND, f"Payment method '{payment_method_name}' not found")
    return dict(target)


@with_error_handling(error_message="Failed to generate upload URL")
def request_qr_upload(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Generate pre-signed POST URL for QR code upload.

    AppSync Lambda resolver for requestPaymentMethodQRCodeUpload mutation.

    Args:
        event: AppSync event with identity and arguments
        context: Lambda context

    Returns:
        S3UploadInfo with uploadUrl, fields, and s3Key

    Raises:
        AppError: If payment method is reserved or doesn't exist
    """
    logger = get_logger(__name__)

    caller_id = _extract_and_validate_caller(event)

    arguments = event.get("arguments", {})
    payment_method_name = arguments.get("paymentMethodName", "").strip()
    _validate_payment_method_name(payment_method_name)
    _verify_payment_method_exists(caller_id, payment_method_name)

    # Generate UUID-based S3 key to avoid collisions from similar payment method names
    s3_key = generate_qr_code_s3_key(caller_id, "png")

    # Generate pre-signed POST URL (must use direct S3, not CloudFront)
    bucket_name = get_required_env("EXPORTS_BUCKET")
    s3_client = get_s3_client()

    # The pre-signed POST only accepts image/png and always issues a .png key,
    # so the confirm step's magic-number check only ever admits PNG for it
    # (#559). The other extensions validate_qr_s3_key permits stay valid for
    # keys an account already stored.
    presigned_post = s3_client.generate_presigned_post(
        Bucket=bucket_name,
        Key=s3_key,
        Fields={"Content-Type": "image/png"},
        Conditions=[
            {"Content-Type": "image/png"},
            ["content-length-range", 1, 5 * 1024 * 1024],  # 1 byte to 5MB
        ],
        ExpiresIn=900,  # 15 minutes
    )

    logger.info(
        "Generated pre-signed POST URL",
        account_id=caller_id,
        payment_method=payment_method_name,
        s3_key=s3_key,
    )

    return {"uploadUrl": presigned_post["url"], "fields": presigned_post["fields"], "s3Key": s3_key}


def _validate_s3_object_exists(bucket_name: str, s3_key: str) -> None:
    """Validate that the S3 object exists and holds a permitted image format.

    S3 validates only the Content-Type form field of the pre-signed POST, not
    the object's bytes, so any body up to the size cap can be stored under the
    QR prefix (#559). The magic numbers of the format the key's extension
    permits are checked here, and a non-matching object is purged before the
    error is raised.

    Raises:
        AppError: NOT_FOUND if the object is missing, INVALID_INPUT if it does
            not hold a permitted image.
    """
    s3_client = get_s3_client()
    try:
        head = s3_client.head_object(Bucket=bucket_name, Key=s3_key)
    except ClientError as e:
        # lambda_payment_s3 omits s3:ListBucket on payment-qr-codes/*, so S3
        # answers 403/AccessDenied (not 404) for a HeadObject on a missing
        # caller-prefixed key; NoSuchKey is the spelling object-storage
        # endpoints that do list return. All four mean "no object here".
        if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "403", "AccessDenied"):
            raise AppError(ErrorCode.NOT_FOUND, "Upload not found. Please upload the file first.")
        raise

    if not _object_is_permitted_image(s3_client, bucket_name, s3_key, int(head.get("ContentLength", 0))):
        # Purge first so the bad object cannot linger in the first-party bucket.
        s3_client.delete_object(Bucket=bucket_name, Key=s3_key)
        raise AppError(ErrorCode.INVALID_INPUT, "Uploaded file is not a valid image")


def _object_is_permitted_image(s3_client: Any, bucket_name: str, s3_key: str, content_length: int) -> bool:
    """Check the object's leading bytes against the format its key permits.

    Only the first 12 bytes are read (the WEBP form type sits at offset 8), so
    the check stays a fixed-cost peek regardless of object size.
    """
    if content_length == 0:
        return False
    response = s3_client.get_object(Bucket=bucket_name, Key=s3_key, Range="bytes=0-11")
    return _has_image_magic(response["Body"].read(), s3_key)


def _is_png(body: bytes) -> bool:
    """Return True for a PNG signature."""
    return body.startswith(b"\x89PNG\r\n\x1a\n")


def _is_jpeg(body: bytes) -> bool:
    """Return True for a JPEG SOI marker."""
    return body.startswith(b"\xff\xd8\xff")


def _is_webp(body: bytes) -> bool:
    """Return True for a RIFF container whose form type is WEBP."""
    return body.startswith(b"RIFF") and body[8:12] == b"WEBP"


# The formats validate_qr_s3_key admits a key extension for. The bytes must
# match the key's own extension, so a JPEG cannot be stored - and served under
# the image/png type the pre-signed POST declares - as a .png key (#559).
_QR_IMAGE_VALIDATORS_BY_EXTENSION: Dict[str, Any] = {
    "png": _is_png,
    "jpg": _is_jpeg,
    "jpeg": _is_jpeg,
    "webp": _is_webp,
}


def _has_image_magic(body: bytes, s3_key: str) -> bool:
    """Return True when the body carries the magic numbers of the key's format."""
    extension = s3_key.rsplit("/", 1)[-1].rpartition(".")[2]
    validator = _QR_IMAGE_VALIDATORS_BY_EXTENSION.get(extension)
    return validator is not None and validator(body)


def _validate_qr_upload_inputs(payment_method_name: str, s3_key: str, caller_id: str) -> None:
    """Validate QR upload inputs (payment method name, s3_key, and s3_key ownership)."""
    if not payment_method_name or not s3_key:
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method name and s3Key are required")

    if not validate_qr_s3_key(s3_key, caller_id):
        raise AppError(ErrorCode.FORBIDDEN, "Invalid S3 key - access denied")


def _get_payment_method_qr_key(caller_id: str, payment_method_name: str) -> Optional[str]:
    """Return the QR code S3 key currently stored on the payment method.

    Raises:
        AppError: If the account or payment method does not exist.
    """
    account_id_key = ensure_account_id(caller_id)
    response = tables.accounts.get_item(Key={"accountId": account_id_key}, ConsistentRead=True)

    if "Item" not in response:
        raise AppError(ErrorCode.NOT_FOUND, f"Payment method '{payment_method_name}' not found")

    methods = response["Item"].get("preferences", {}).get("paymentMethods", [])
    for method in methods:
        if method.get("name") == payment_method_name:
            stored_key = method.get("qrCodeUrl")
            return str(stored_key) if stored_key is not None else None

    raise AppError(ErrorCode.NOT_FOUND, f"Payment method '{payment_method_name}' not found")


def _update_payment_method_qr_url(caller_id: str, payment_method_name: str, s3_key: str) -> Dict[str, Any]:
    """Update payment method with QR code S3 key and return the updated method."""
    method_updated: Dict[str, Any] = {}

    def _apply(methods: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        nonlocal method_updated
        for method in methods:
            if method.get("name") == payment_method_name:
                method["qrCodeUrl"] = s3_key
                method_updated = method
                return methods
        raise AppError(ErrorCode.NOT_FOUND, f"Payment method '{payment_method_name}' not found")

    _mutate_payment_methods(caller_id, _apply)

    return dict(method_updated)


@with_error_handling(error_message="Failed to confirm upload")
def confirm_qr_upload(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Confirm QR code upload.

    AppSync Lambda resolver for confirmPaymentMethodQRCodeUpload mutation.
    Validates S3 object exists, deletes any replaced QR object from S3, then
    updates DynamoDB, and returns payment method with S3 key. The AppSync
    confirmPaymentMethodQRCodeUpload pipeline's batch QR URL step resolves
    the key to a fresh pre-signed GET URL (#330).

    Args:
        event: AppSync event with identity and arguments
        context: Lambda context

    Returns:
        PaymentMethod with name and qrCodeUrl (S3 key)

    Raises:
        AppError: If S3 object doesn't exist, deletion of the replaced QR
            object fails, or the update fails
    """
    logger = get_logger(__name__)

    caller_id = _extract_and_validate_caller(event)

    arguments = event.get("arguments", {})
    payment_method_name = arguments.get("paymentMethodName", "").strip()
    s3_key = arguments.get("s3Key", "").strip()

    _validate_qr_upload_inputs(payment_method_name, s3_key, caller_id)

    bucket_name = get_required_env("EXPORTS_BUCKET")
    _validate_s3_object_exists(bucket_name, s3_key)

    # Delete the replaced QR object BEFORE pointing the record at the new
    # key. The previous order (update first, delete second) meant a failed
    # delete silently orphaned the old object (#303). Either failure now
    # surfaces as an AppError instead of being swallowed.
    previous_qr_key = _get_payment_method_qr_key(caller_id, payment_method_name)
    if previous_qr_key and previous_qr_key != s3_key:
        _delete_qr_if_exists(
            logger, caller_id, payment_method_name, {"qrCodeUrl": previous_qr_key}, raise_on_error=True
        )

    # Store the new key only after the old object is gone. If this put
    # fails, the payment method is left without a QR image; the error
    # tells the user to re-upload (accepted trade, #303).
    try:
        _update_payment_method_qr_url(caller_id, payment_method_name, s3_key)
    except AppError:
        raise
    except Exception as e:
        logger.error("Failed to store new QR key after deleting previous image", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to save the new QR image. Please re-upload it.") from e

    logger.info(
        "Confirmed QR code upload",
        account_id=caller_id,
        payment_method=payment_method_name,
        s3_key=s3_key,
    )

    return {"name": payment_method_name, "qrCodeUrl": s3_key}


def _clear_qr_url_in_payment_method(caller_id: str, payment_method_name: str) -> None:
    """Update DynamoDB to clear qrCodeUrl for the specified payment method."""

    def _apply(methods: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for method in methods:
            if method.get("name") == payment_method_name:
                method["qrCodeUrl"] = None
                return methods
        raise AppError(ErrorCode.NOT_FOUND, f"Payment method '{payment_method_name}' not found")

    _mutate_payment_methods(caller_id, _apply)


@with_error_handling(error_message="Failed to delete QR code")
def delete_qr_code(event: Dict[str, Any], context: Any) -> bool:
    """
    Delete QR code from S3 and clear qrCodeUrl in DynamoDB for a payment method.

    When invoked from the deletePaymentMethod pipeline (purgeS3Only), skips the
    DynamoDB write: the pipeline's delete_payment_method_from_prefs step removes
    the whole method entry immediately after and its optimistic-lock condition is
    based on a preferences snapshot taken before this Lambda ran — writing here
    would stale that snapshot and fail the deletion.
    """
    logger = get_logger(__name__)

    caller_id = _extract_and_validate_caller(event)

    arguments = event.get("arguments", {})
    payment_method_name = arguments.get("paymentMethodName", "").strip()
    purge_s3_only = event.get("purgeS3Only") is True

    if not payment_method_name:
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method name is required")

    if is_reserved_name(payment_method_name):
        raise AppError(ErrorCode.INVALID_INPUT, "Cannot delete QR for reserved methods")

    target = _verify_payment_method_exists(caller_id, payment_method_name)

    # A failed S3 delete must not clear qrCodeUrl, otherwise the only handle on the
    # still-present object is lost (#303). The deletePaymentMethod pipeline's
    # purge step reads the __isError payload and continues, so the method is still
    # removed there (#433).
    _delete_qr_if_exists(logger, caller_id, payment_method_name, target, raise_on_error=True)
    if not purge_s3_only:
        _clear_qr_url_in_payment_method(caller_id, payment_method_name)

    logger.info("Deleted QR code", account_id=caller_id, payment_method=payment_method_name)
    return True
