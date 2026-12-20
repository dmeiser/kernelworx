from datetime import datetime, timezone
from typing import Any, Dict

from botocore.exceptions import ClientError

try:  # pragma: no cover
    from utils.dynamodb import EMAIL_SEARCH_KEY, tables
    from utils.ids import ensure_account_id
    from utils.logging import get_logger, mask_email
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.dynamodb import EMAIL_SEARCH_KEY, tables
    from ..utils.ids import ensure_account_id
    from ..utils.logging import get_logger, mask_email

logger = get_logger(__name__)


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    try:
        logger.info("Account bootstrap trigger invoked", trigger_source=event.get("triggerSource"))

        user_attributes = event.get("request", {}).get("userAttributes", {})
        account_id = user_attributes.get("sub")
        email = user_attributes.get("email", "")

        if not account_id:
            logger.error("Missing sub (account_id) in user attributes")
            return event

        account_id_key = ensure_account_id(account_id) or ""

        existing_account = tables.accounts.get_item(Key={"accountId": account_id_key}).get("Item")

        timestamp = datetime.now(timezone.utc).isoformat()

        if existing_account:
            logger.info("Updating existing account", account_id=account_id)
            update_expression = "SET updatedAt = :updated"
            expression_values = {":updated": timestamp}
            if email:
                update_expression += ", email = :email, emailSearchKey = :emailSearchKey"
                expression_values[":email"] = email
                expression_values[":emailSearchKey"] = EMAIL_SEARCH_KEY
            tables.accounts.update_item(
                Key={"accountId": account_id_key},
                UpdateExpression=update_expression,
                ExpressionAttributeValues=expression_values,
            )
        else:
            logger.info("Creating new account", account_id=account_id)

            account_item = {
                "accountId": account_id_key,
                "email": email,
                "emailSearchKey": EMAIL_SEARCH_KEY,
                "givenName": user_attributes.get("given_name", ""),
                "familyName": user_attributes.get("family_name", ""),
                "city": "",
                "state": "",
                "unitType": "",
                "preferences": {"paymentMethods": []},
                "createdAt": timestamp,
                "updatedAt": timestamp,
            }

            try:
                tables.accounts.put_item(
                    Item=account_item,
                    ConditionExpression="attribute_not_exists(accountId)",
                )
                logger.info("Account created successfully", account_id=account_id, email=mask_email(email))
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                    logger.info("Account already exists (concurrent initialization)", account_id=account_id)
                else:
                    raise

        return event

    except Exception as e:
        logger.error("Error in post-authentication trigger", error=str(e), exc_info=True)
        return event
