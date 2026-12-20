import copy
import os
import re
import uuid
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_s3.client import S3Client

try:  # pragma: no cover
    from utils.import_fallback import import_from_utils
except ModuleNotFoundError:  # pragma: no cover
    from .import_fallback import import_from_utils

get_s3_client = import_from_utils("boto", "get_s3_client")
get_required_env, tables = import_from_utils("dynamodb", "get_required_env", "tables")
AppError, ErrorCode = import_from_utils("errors", "AppError", "ErrorCode")
ensure_account_id = import_from_utils("ids", "ensure_account_id")
get_logger = import_from_utils("logging", "get_logger")
purge_s3_prefix = import_from_utils("s3", "purge_s3_prefix")


_s3_client_override: "S3Client | None" = None
_s3_client_singleton: "S3Client | None" = None


s3_client = _s3_client_override


def _get_s3_client() -> "S3Client":
    global _s3_client_singleton
    injected = s3_client
    if injected is not None and injected is not _s3_client_override:
        return injected
    if _s3_client_override is not None:
        return _s3_client_override
    if _s3_client_singleton is None:
        _s3_client_singleton = get_s3_client(None)
    return _s3_client_singleton


RESERVED_NAMES = {"cash", "check"}

MAX_NAME_LENGTH = 50

MAX_QR_FILE_SIZE = 5 * 1024 * 1024

ALLOWED_QR_MIME_TYPES = {"image/png", "image/jpeg", "image/webp"}

QR_CODE_S3_PREFIX = "payment-qr-codes"


def get_qr_code_s3_key(account_id: str, payment_method_name: str, extension: str = "png") -> str:
    slug = slugify(payment_method_name)
    return f"{QR_CODE_S3_PREFIX}/{account_id}/{slug}.{extension}"


def generate_qr_code_s3_key(account_id: str, extension: str = "png") -> str:
    file_id = uuid.uuid4().hex
    return f"{QR_CODE_S3_PREFIX}/{account_id}/{file_id}.{extension}"


def _check_s3_key_prefix(s3_key: str) -> bool:
    return s3_key.startswith(f"{QR_CODE_S3_PREFIX}/")


def _check_s3_key_owner(s3_key: str, account_id: str) -> bool:
    parts = s3_key.split("/")
    if len(parts) < 3:
        return False
    return parts[1] == account_id


def validate_qr_s3_key(s3_key: str, account_id: str) -> bool:
    if not _check_s3_key_prefix(s3_key):
        return False

    if not _check_s3_key_owner(s3_key, account_id):
        return False

    parts = s3_key.split("/")
    filename = parts[2]
    allowed_extensions = (".png", ".jpg", ".jpeg", ".webp")
    if not any(filename.endswith(ext) for ext in allowed_extensions):
        return False

    return True


def slugify(text: str) -> str:
    slug = text.lower()

    slug = re.sub(r"[\s_]+", "-", slug)

    slug = re.sub(r"[^a-z0-9-]", "", slug)

    slug = re.sub(r"-+", "-", slug).strip("-")

    return slug


def is_reserved_name(name: str) -> bool:
    return name.lower() in RESERVED_NAMES


def _get_existing_payment_methods(account_id: str) -> list[Dict[str, Any]]:
    account_id_key = ensure_account_id(account_id)
    response = tables.accounts.get_item(Key={"accountId": account_id_key})

    if "Item" not in response:
        return []

    preferences = response["Item"].get("preferences", {})
    return list(preferences.get("paymentMethods", []))


def _save_preferences(
    account_id_key: str,
    response: Dict[str, Any],
    preferences: Dict[str, Any],
) -> None:
    logger = get_logger(__name__)
    read_prefs = response.get("Item", {}).get("preferences")
    expression_values: Dict[str, Any] = {":prefs": preferences}
    if read_prefs is not None:
        condition_expression = "attribute_exists(accountId) AND preferences = :read_prefs"
        expression_values[":read_prefs"] = copy.deepcopy(read_prefs)
    else:
        condition_expression = "attribute_not_exists(preferences)"

    try:
        tables.accounts.update_item(
            Key={"accountId": account_id_key},
            UpdateExpression="SET preferences = :prefs",
            ConditionExpression=condition_expression,
            ExpressionAttributeValues=expression_values,
        )
    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code")
        if error_code == "ConditionalCheckFailedException":
            logger.warning(
                "Concurrent modification detected for account",
                account_id=account_id_key,
            )
            raise AppError(
                ErrorCode.INVALID_INPUT,
                "Payment methods were modified by another request. Please retry.",
            ) from e
        raise


def _mutate_payment_methods(
    account_id: str, fn: Callable[[List[Dict[str, Any]]], Optional[List[Dict[str, Any]]]]
) -> None:
    account_id_key = ensure_account_id(account_id)
    response = tables.accounts.get_item(Key={"accountId": account_id_key}, ConsistentRead=True)

    preferences: Dict[str, Any] = {}
    if "Item" in response:
        preferences = copy.deepcopy(response["Item"].get("preferences", {}))

    updated_methods = fn(list(preferences.get("paymentMethods", [])))
    if updated_methods is None:
        return

    preferences["paymentMethods"] = updated_methods
    _save_preferences(account_id_key, response, preferences)


def _check_duplicate_name(existing_methods: list[Dict[str, Any]], name: str, exclude_current: Optional[str]) -> None:
    name_lower = name.lower()
    for method in existing_methods:
        method_name = method.get("name", "")

        if exclude_current and method_name.lower() == exclude_current.lower():
            continue

        if method_name.lower() == name_lower:
            raise AppError(ErrorCode.INVALID_INPUT, f"Payment method '{name}' already exists")


def validate_name_unique(account_id: str, name: str, exclude_current: Optional[str] = None) -> None:
    logger = get_logger(__name__)

    try:
        existing_methods = _get_existing_payment_methods(account_id)

        _check_duplicate_name(existing_methods, name, exclude_current)

    except ClientError as e:
        logger.error("Failed to check payment method uniqueness", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to validate payment method name")


def get_payment_methods(account_id: str) -> List[Dict[str, Any]]:
    logger = get_logger(__name__)

    try:
        account_id_key = ensure_account_id(account_id)
        response = tables.accounts.get_item(Key={"accountId": account_id_key})

        if "Item" not in response:
            return []

        preferences = response["Item"].get("preferences", {})
        methods: List[Dict[str, Any]] = preferences.get("paymentMethods", [])
        return methods

    except ClientError as e:
        logger.error("Failed to get payment methods", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to retrieve payment methods")


def _validate_payment_method_name(name: str) -> str:
    if not name or not name.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method name is required")

    name = name.strip()

    if len(name) > MAX_NAME_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, f"Payment method name must be {MAX_NAME_LENGTH} characters or less")

    if is_reserved_name(name):
        raise AppError(ErrorCode.INVALID_INPUT, f"'{name}' is a reserved payment method name")

    return name


def create_payment_method(account_id: str, name: str) -> Dict[str, Any]:
    logger = get_logger(__name__)

    name = _validate_payment_method_name(name)

    validate_name_unique(account_id, name)

    new_method: Dict[str, Any] = {"name": name, "qrCodeUrl": None}

    try:
        _mutate_payment_methods(account_id, lambda methods: [*methods, new_method])

        logger.info("Created payment method", account_id=account_id, name=name)

        return new_method

    except AppError:
        raise
    except ClientError as e:
        logger.error("Failed to create payment method", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to create payment method")


def _find_and_update_method(existing_methods: list[Dict[str, Any]], old_name: str, new_name: str) -> Dict[str, Any]:
    for method in existing_methods:  # pragma: no branch
        if method.get("name") == old_name:
            method["name"] = new_name
            return dict(method)

    raise AppError(ErrorCode.NOT_FOUND, f"Payment method '{old_name}' not found")


def update_payment_method(account_id: str, old_name: str, new_name: str) -> Dict[str, Any]:
    logger = get_logger(__name__)

    new_name = _validate_payment_method_name(new_name)

    validate_name_unique(account_id, new_name, exclude_current=old_name)

    updated_method: Dict[str, Any] = {}

    try:

        def _apply(methods: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            nonlocal updated_method
            updated_method = _find_and_update_method(methods, old_name, new_name)
            return methods

        _mutate_payment_methods(account_id, _apply)

        logger.info("Updated payment method", account_id=account_id, old_name=old_name, new_name=new_name)

        return updated_method

    except AppError:
        raise
    except ClientError as e:
        logger.error("Failed to update payment method", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to update payment method")


def _find_and_remove_method(
    existing_methods: list[Dict[str, Any]], name: str
) -> tuple[list[Dict[str, Any]], Dict[str, Any]]:
    method_to_delete = None
    new_methods = []

    for method in existing_methods:  # pragma: no branch
        if method.get("name") == name:
            method_to_delete = method
        else:
            new_methods.append(method)

    if not method_to_delete:  # pragma: no branch
        raise AppError(ErrorCode.NOT_FOUND, f"Payment method '{name}' not found")

    return new_methods, method_to_delete


def _delete_qr_if_exists(
    logger: Any,
    account_id: str,
    name: str,
    method_to_delete: Dict[str, Any],
    raise_on_error: bool = False,
) -> None:
    stored_qr_key = method_to_delete.get("qrCodeUrl")
    if not stored_qr_key:
        return

    try:
        if stored_qr_key.startswith(f"{QR_CODE_S3_PREFIX}/"):
            delete_qr_by_key(stored_qr_key)
        else:
            delete_qr_from_s3(account_id, name)
    except Exception as e:
        if raise_on_error:
            raise
        logger.warning("Failed to delete QR code, continuing with method deletion", error=str(e))


def delete_payment_method(account_id: str, name: str) -> None:
    logger = get_logger(__name__)

    if is_reserved_name(name):
        raise AppError(ErrorCode.INVALID_INPUT, f"Cannot delete reserved payment method '{name}'")

    deleted_method: Dict[str, Any] = {}

    try:

        def _apply(methods: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            nonlocal deleted_method
            remaining_methods, deleted_method = _find_and_remove_method(methods, name)
            return remaining_methods

        _mutate_payment_methods(account_id, _apply)

        _delete_qr_if_exists(logger, account_id, name, deleted_method)

        logger.info("Deleted payment method", account_id=account_id, name=name)

    except AppError:
        raise
    except ClientError as e:
        logger.error("Failed to delete payment method", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete payment method")


def validate_qr_file(file_bytes: bytes, content_type: str) -> None:
    if len(file_bytes) > MAX_QR_FILE_SIZE:
        raise AppError(ErrorCode.INVALID_INPUT, f"QR code file must be {MAX_QR_FILE_SIZE // (1024 * 1024)}MB or less")

    if content_type not in ALLOWED_QR_MIME_TYPES:
        raise AppError(ErrorCode.INVALID_INPUT, "QR code must be PNG, JPG, or WEBP format")


def delete_qr_by_key(s3_key: str) -> None:
    logger = get_logger(__name__)
    bucket_name = get_required_env("EXPORTS_BUCKET")

    try:
        s3 = _get_s3_client()
        s3.delete_object(Bucket=bucket_name, Key=s3_key)
        logger.info("Deleted QR code from S3", s3_key=s3_key)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "NoSuchKey":
            logger.error("Failed to delete QR code from S3", s3_key=s3_key, error=str(e))
            raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete QR code")
    except Exception as e:
        logger.error("Failed to delete QR code from S3", s3_key=s3_key, error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete QR code")


def delete_qr_from_s3(account_id: str, payment_method_name: str) -> None:
    logger = get_logger(__name__)

    slug = slugify(payment_method_name)
    bucket_name = get_required_env("EXPORTS_BUCKET")

    extensions = ["png", "jpg", "webp"]

    try:
        s3 = _get_s3_client()

        deleted_any = False
        for ext in extensions:  # pragma: no branch
            s3_key = f"payment-qr-codes/{account_id}/{slug}.{ext}"

            try:
                s3.delete_object(Bucket=bucket_name, Key=s3_key)
                logger.info(
                    "Deleted QR code from S3", account_id=account_id, payment_method=payment_method_name, s3_key=s3_key
                )
                deleted_any = True
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") != "NoSuchKey":
                    logger.error("Failed to delete QR code variant", s3_key=s3_key, error=str(e))
                    raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete QR code")

        if not deleted_any:
            uuid_key = f"payment-qr-codes/{account_id}/{payment_method_name}"
            for ext in extensions:
                s3_key = f"{uuid_key}.{ext}"
                try:
                    s3.delete_object(Bucket=bucket_name, Key=s3_key)
                    logger.info(
                        "Deleted QR code via UUID fallback",
                        account_id=account_id,
                        payment_method=payment_method_name,
                        s3_key=s3_key,
                    )
                except ClientError as e:
                    if e.response.get("Error", {}).get("Code") != "NoSuchKey":
                        logger.error("Failed to delete QR code variant via UUID fallback", s3_key=s3_key, error=str(e))
                        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete QR code")
    except AppError:
        raise
    except Exception as e:
        logger.error("Failed to delete QR code from S3", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete QR code")


def _find_existing_qr_s3_key(
    s3_client: Any, bucket_name: str, account_id: str, payment_method_name: str
) -> Optional[str]:
    extensions = ["png", "jpg", "webp"]

    for ext in extensions:
        test_key = get_qr_code_s3_key(account_id, payment_method_name, ext)
        try:
            s3_client.head_object(Bucket=bucket_name, Key=test_key)
            return test_key
        except ClientError:
            continue

    return None


def generate_presigned_get_url(
    account_id: str, payment_method_name: str, s3_key: Optional[str] = None, expiry_seconds: int = 900
) -> Optional[str]:
    logger = get_logger(__name__)

    bucket_name = get_required_env("EXPORTS_BUCKET")

    try:
        s3: "S3Client" = _get_s3_client()

        if s3_key:
            if not validate_qr_s3_key(s3_key, account_id):
                raise AppError(ErrorCode.FORBIDDEN, "Access denied")
        else:
            s3_key = _find_existing_qr_s3_key(s3, bucket_name, account_id, payment_method_name)
            if not s3_key:
                return None

        url = s3.generate_presigned_url(
            "get_object", Params={"Bucket": bucket_name, "Key": s3_key}, ExpiresIn=expiry_seconds
        )

        logger.info(
            "Generated GET URL",
            account_id=account_id,
            payment_method=payment_method_name,
            s3_key=s3_key,
        )

        return url

    except ClientError as e:
        logger.error("Failed to generate pre-signed URL", error=str(e))
        raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to generate QR code URL")


def delete_all_user_qr_codes(account_id: str, logger: Any = None) -> int:
    bucket_name = os.environ.get("EXPORTS_BUCKET")
    if not bucket_name:
        return 0

    log = logger or get_logger(__name__)
    s3 = _get_s3_client()
    clean_id = account_id.replace("ACCOUNT#", "")
    prefixes = [f"{QR_CODE_S3_PREFIX}/{account_id}/"]
    if clean_id != account_id:
        prefixes.append(f"{QR_CODE_S3_PREFIX}/{clean_id}/")

    deleted_count = 0
    for prefix in set(prefixes):
        try:
            deleted_count += purge_s3_prefix(s3, bucket_name, prefix, logger=log)
        except Exception as e:
            log.error("Error purging S3 payment QR codes", account_id=account_id, error=str(e), exc_info=True)
            raise AppError(ErrorCode.INTERNAL_ERROR, "Failed to purge payment QR codes from S3") from e

    return deleted_count
