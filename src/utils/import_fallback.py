import importlib
from typing import Any


def import_from_utils(module_name: str, *names: str) -> Any:
    try:
        module = importlib.import_module(f"utils.{module_name}")
    except ModuleNotFoundError:
        module = importlib.import_module(f".{module_name}", package=__package__)
    values = tuple(getattr(module, name) for name in names)
    return values[0] if len(values) == 1 else values
