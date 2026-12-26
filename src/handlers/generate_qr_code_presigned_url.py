from typing import TYPE_CHECKING, Any, Dict, cast

try:  # pragma: no cover
    from utils.appsync_types import get_caller_id
    from utils.auth import check_profile_access
    from utils.errors import AppError, ErrorCode
    from utils.ids import strip_prefix
    from utils.logging import get_logger
    from utils.payment_methods import generate_presigned_get_url
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.appsync_types import get_caller_id
    from ..utils.auth import check_profile_access
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import strip_prefix
    from ..utils.logging import get_logger
    from ..utils.payment_methods import generate_presigned_get_url

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling


def _caller_can_access_qr(caller_id: str, owner_account_id: str, profile_id: str | None) -> bool:
    if profile_id:
        try:
            return cast(bool, check_profile_access(caller_id, profile_id, "WRITE"))
        except AppError as e:
            if e.error_code == ErrorCode.NOT_FOUND:
                return False
            raise

    owner_bare_id: str = strip_prefix(owner_account_id)
    return caller_id == owner_bare_id


def _validate_and_extract_params(event: Dict[str, Any]) -> tuple[str, str, str | None]:
    caller_id = get_caller_id(event)
    if not caller_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Authentication required")

    owner_account_id: str | None = event.get("ownerAccountId")
    if not owner_account_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Owner account ID required")

    profile_id: str | None = event.get("profileId")
    if not _caller_can_access_qr(caller_id, owner_account_id, profile_id):
        raise AppError(ErrorCode.FORBIDDEN, "Access denied")

    method_name: str = event.get("methodName", "")
    s3_key: str | None = event.get("s3Key")
    return owner_account_id, method_name, s3_key


def _generate_batch_presigned_urls(event: Dict[str, Any], owner_account_id: str) -> Dict[str, str]:
    logger = get_logger(__name__)

    url_map: Dict[str, str] = {}
    s3_keys = event.get("s3Keys") or []
    for s3_key in s3_keys:
        if not isinstance(s3_key, str) or not s3_key:
            continue
        try:
            url = cast(str, generate_presigned_get_url(owner_account_id, "", s3_key=s3_key, expiry_seconds=900))
        except AppError as e:
            if e.error_code == ErrorCode.FORBIDDEN:
                logger.warning("Skipping QR key that failed ownership validation", s3_key=s3_key)
                continue
            raise
        url_map[s3_key] = url

    logger.info(
        "Batch generated QR code presigned URLs",
        owner_account_id=owner_account_id,
        requested=len(s3_keys),
        signed=len(url_map),
    )
    return url_map


@with_error_handling(error_message="Failed to generate QR code URL")
def generate_qr_code_presigned_url(event: Dict[str, Any], context: Any) -> str | None | Dict[str, str]:
    logger = get_logger(__name__)

    if event.get("s3Keys") is not None:
        owner_account_id, _, _ = _validate_and_extract_params(event)
        return _generate_batch_presigned_urls(event, owner_account_id)

    qr_code_url: str | None = event.get("qrCodeUrl")
    if not qr_code_url:
        return None

    owner_account_id, method_name, s3_key = _validate_and_extract_params(event)

    presigned_url: str | None = generate_presigned_get_url(owner_account_id, method_name, s3_key, expiry_seconds=900)

    logger.info("Generated QR code presigned URL", owner_account_id=owner_account_id, method_name=method_name)
    return presigned_url
