from typing import TYPE_CHECKING, Any, Dict, List, Optional

from botocore.exceptions import ClientError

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
image_magic_matches_key = import_from_utils("qr_objects", "image_magic_matches_key")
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

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    with_error_handling = import_from_utils("handlers", "lambda_handler")


def _extract_and_validate_caller(event: Dict[str, Any]) -> str:
    caller_id = get_caller_id(event)
    if not caller_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Authentication required")
    return str(caller_id)


def _validate_payment_method_name(payment_method_name: str) -> None:
    if not payment_method_name:
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method name is required")
    if is_reserved_name(payment_method_name):
        raise AppError(ErrorCode.INVALID_INPUT, f"Cannot use reserved method name '{payment_method_name}'")


def _verify_payment_method_exists(caller_id: str, payment_method_name: str) -> Dict[str, Any]:
    methods = get_payment_methods(caller_id)
    target = next((m for m in methods if m.get("name") == payment_method_name), None)
    if not target:
        raise AppError(ErrorCode.NOT_FOUND, f"Payment method '{payment_method_name}' not found")
    return dict(target)


@with_error_handling(error_message="Failed to generate upload URL")
def request_qr_upload(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    logger = get_logger(__name__)

    caller_id = _extract_and_validate_caller(event)

    arguments = event.get("arguments", {})
    payment_method_name = arguments.get("paymentMethodName", "").strip()
    _validate_payment_method_name(payment_method_name)
    _verify_payment_method_exists(caller_id, payment_method_name)

    s3_key = generate_qr_code_s3_key(caller_id, "png")

    bucket_name = get_required_env("EXPORTS_BUCKET")
    s3_client = get_s3_client()

    presigned_post = s3_client.generate_presigned_post(
        Bucket=bucket_name,
        Key=s3_key,
        Fields={"Content-Type": "image/png"},
        Conditions=[
            {"Content-Type": "image/png"},
            ["content-length-range", 1, 5 * 1024 * 1024],
        ],
        ExpiresIn=900,
    )

    logger.info(
        "Generated pre-signed POST URL",
        account_id=caller_id,
        payment_method=payment_method_name,
        s3_key=s3_key,
    )

    return {"uploadUrl": presigned_post["url"], "fields": presigned_post["fields"], "s3Key": s3_key}


def _validate_s3_object_exists(bucket_name: str, s3_key: str) -> None:
    s3_client = get_s3_client()
    try:
        head = s3_client.head_object(Bucket=bucket_name, Key=s3_key)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "404":
            raise AppError(ErrorCode.NOT_FOUND, "Upload not found. Please upload the file first.")
        raise

    if not _object_is_permitted_image(s3_client, bucket_name, s3_key, int(head.get("ContentLength", 0))):
        s3_client.delete_object(Bucket=bucket_name, Key=s3_key)
        raise AppError(ErrorCode.INVALID_INPUT, "Uploaded file is not a valid image")


def _object_is_permitted_image(s3_client: Any, bucket_name: str, s3_key: str, content_length: int) -> bool:
    if content_length == 0:
        return False
    response = s3_client.get_object(Bucket=bucket_name, Key=s3_key, Range="bytes=0-11")
    return bool(image_magic_matches_key(response["Body"].read(), s3_key))


def _validate_qr_upload_inputs(payment_method_name: str, s3_key: str, caller_id: str) -> None:
    if not payment_method_name or not s3_key:
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method name and s3Key are required")

    if not validate_qr_s3_key(s3_key, caller_id):
        raise AppError(ErrorCode.FORBIDDEN, "Invalid S3 key - access denied")


def _get_payment_method_qr_key(caller_id: str, payment_method_name: str) -> Optional[str]:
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
    logger = get_logger(__name__)

    caller_id = _extract_and_validate_caller(event)

    arguments = event.get("arguments", {})
    payment_method_name = arguments.get("paymentMethodName", "").strip()
    s3_key = arguments.get("s3Key", "").strip()

    _validate_qr_upload_inputs(payment_method_name, s3_key, caller_id)

    bucket_name = get_required_env("EXPORTS_BUCKET")
    _validate_s3_object_exists(bucket_name, s3_key)

    previous_qr_key = _get_payment_method_qr_key(caller_id, payment_method_name)
    if previous_qr_key and previous_qr_key != s3_key:
        _delete_qr_if_exists(
            logger, caller_id, payment_method_name, {"qrCodeUrl": previous_qr_key}, raise_on_error=True
        )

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

    def _apply(methods: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for method in methods:
            if method.get("name") == payment_method_name:
                method["qrCodeUrl"] = None
                return methods
        raise AppError(ErrorCode.NOT_FOUND, f"Payment method '{payment_method_name}' not found")

    _mutate_payment_methods(caller_id, _apply)


@with_error_handling(error_message="Failed to delete QR code")
def delete_qr_code(event: Dict[str, Any], context: Any) -> bool:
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

    _delete_qr_if_exists(logger, caller_id, payment_method_name, target, raise_on_error=True)
    if not purge_s3_only:
        _clear_qr_url_in_payment_method(caller_id, payment_method_name)

    logger.info("Deleted QR code", account_id=caller_id, payment_method=payment_method_name)
    return True
