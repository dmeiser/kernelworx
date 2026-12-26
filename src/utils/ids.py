from typing import Optional, Union


def ensure_prefix(prefix: str, id_value: Optional[str]) -> Optional[str]:
    if not id_value:
        return None
    wanted = f"{prefix}#"
    return id_value if id_value.startswith(wanted) else f"{wanted}{id_value}"


def strip_prefix(id_value: Optional[str]) -> str:
    if not id_value:
        return ""
    hash_index = id_value.find("#")
    return id_value[hash_index + 1 :] if hash_index >= 0 else id_value


def ensure_profile_id(id_value: Optional[str]) -> Optional[str]:
    return ensure_prefix("PROFILE", id_value)


def ensure_campaign_id(id_value: Optional[str]) -> Optional[str]:
    return ensure_prefix("CAMPAIGN", id_value)


def ensure_catalog_id(id_value: Optional[str]) -> Optional[str]:
    return ensure_prefix("CATALOG", id_value)


def ensure_account_id(id_value: Optional[str]) -> Optional[str]:
    return ensure_prefix("ACCOUNT", id_value)


def build_unit_campaign_key(
    unit_type: str, unit_number: int, city: str, state: str, campaign_name: str, campaign_year: Union[int, str]
) -> str:
    return f"{unit_type}#{unit_number}#{city}#{state}#{campaign_name}#{campaign_year}"
