from __future__ import annotations

import re
from typing import Any, Dict, FrozenSet, Iterator, List, Mapping

from botocore.exceptions import ClientError

_PLACEHOLDER = re.compile(r":[A-Za-z0-9_]+")
_TOKEN = re.compile(r"[#A-Za-z0-9_.]+")

_EXPRESSION_KEYWORDS: FrozenSet[str] = frozenset(
    {
        "and",
        "or",
        "not",
        "between",
        "in",
        "begins_with",
        "contains",
        "attribute_exists",
        "attribute_not_exists",
        "attribute_type",
        "size",
        "if_not_exists",
    }
)


def attribute_tokens(expression: str) -> Iterator[str]:
    for token in _TOKEN.findall(_PLACEHOLDER.sub(" ", expression)):
        if token.startswith("#"):
            yield token
            continue
        name = token.split(".")[0]
        if not name or name.lower() in _EXPRESSION_KEYWORDS:
            continue
        yield name


def key_attributes_by_index(schema: Mapping[str, Any]) -> Dict[str, FrozenSet[str]]:
    scopes: Dict[str, FrozenSet[str]] = {
        "": frozenset(str(key["AttributeName"]) for key in schema.get("KeySchema", []))
    }
    indexes: List[Mapping[str, Any]] = [
        *schema.get("GlobalSecondaryIndexes", []),
        *schema.get("LocalSecondaryIndexes", []),
    ]
    for index in indexes:
        scopes[str(index["IndexName"])] = frozenset(str(key["AttributeName"]) for key in index.get("KeySchema", []))
    return scopes


def violating_key_attribute(params: Mapping[str, Any], scopes: Mapping[str, FrozenSet[str]]) -> str | None:
    expression = params.get("FilterExpression")
    if not isinstance(expression, str) or not expression:
        return None
    scope = scopes.get(str(params.get("IndexName") or ""))
    if not scope:
        return None
    names: Mapping[str, str] = params.get("ExpressionAttributeNames") or {}
    for token in attribute_tokens(expression):
        attribute = names.get(token, token) if token.startswith("#") else token
        if attribute in scope:
            return attribute
    return None


def install_query_filter_guard(client: Any, schema: Mapping[str, Any]) -> None:
    table_name = str(schema["TableName"])
    scopes = key_attributes_by_index(schema)

    def _reject_key_attribute_filter(params: Dict[str, Any], **kwargs: Any) -> None:
        if str(params.get("TableName", "")) != table_name:
            return
        attribute = violating_key_attribute(params, scopes)
        if attribute is None:
            return
        raise ClientError(
            {
                "Error": {
                    "Code": "ValidationException",
                    "Message": (
                        "Filter Expression can only contain non-primary key attributes: "
                        f"Primary key attribute: {attribute}"
                    ),
                },
                "ResponseMetadata": {"HTTPStatusCode": 400},
            },
            "Query",
        )

    client.meta.events.register("before-parameter-build.dynamodb.Query", _reject_key_attribute_filter)
