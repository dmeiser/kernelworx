import json
from pathlib import Path

import hcl2
import pytest

S3_MODULE = Path(__file__).resolve().parent.parent.parent / "tofu/application/modules/s3/main.tf"


def _norm(key: str) -> str:
    if isinstance(key, str) and key.startswith('"') and key.endswith('"'):
        return key[1:-1]
    return key


def _clean(value):
    if isinstance(value, dict):
        return {_norm(k): _clean(v) for k, v in value.items() if k not in ("__is_block__", "__comments__")}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, str) and value.startswith('"') and value.endswith('"'):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _load_module() -> dict:
    with open(S3_MODULE, encoding="utf-8") as f:
        return _clean(hcl2.load(f))


def _resources(doc: dict, resource_type: str) -> dict:
    found = {}
    for entry in doc.get("resource", []):
        for rtype, bodies in entry.items():
            if rtype != resource_type:
                continue
            for label, attrs in bodies.items():
                found[_norm(label)] = attrs
    return found


def _exports_lifecycle_rules(doc: dict) -> list:
    rules = []
    for body in _resources(doc, "aws_s3_bucket_lifecycle_configuration").values():
        if "exports" in json.dumps(body.get("bucket", "")):
            rules.extend(body.get("rule", []))
    return rules


def _has_filter(rule: dict) -> bool:
    return "filter" in rule and bool(rule["filter"])


def test_exports_bucket_versioning_enabled():
    versioning = _resources(_load_module(), "aws_s3_bucket_versioning")
    assert "exports" in versioning, "no versioning block for the exports bucket"
    assert versioning["exports"]["versioning_configuration"][0]["status"] == "Enabled"


def test_cleanup_actions_are_whole_bucket():
    rules = _exports_lifecycle_rules(_load_module())
    assert rules, "no lifecycle configuration found for the exports bucket"

    unfiltered = [r for r in rules if not _has_filter(r)]
    assert len(unfiltered) == 1, f"expected exactly one whole-bucket (filter-less) rule, found {len(unfiltered)}"
    whole = unfiltered[0]
    assert whole["status"] == "Enabled"

    noncurrent = whole["noncurrent_version_expiration"][0]
    assert noncurrent["noncurrent_days"] > 0

    abort = whole["abort_incomplete_multipart_upload"][0]
    assert abort["days_after_initiation"] > 0

    expiration = whole["expiration"][0]
    assert expiration["expired_object_delete_marker"] is True
    assert "days" not in expiration
    assert "date" not in expiration


def test_current_object_expiration_stays_reports_scoped():
    rules = _exports_lifecycle_rules(_load_module())

    report_rule = next(
        (r for r in rules if r.get("filter") and r["filter"][0].get("prefix") == "reports/"),
        None,
    )
    assert report_rule is not None, "expected the reports/-scoped lifecycle rule"
    assert report_rule["status"] == "Enabled"

    expiration = report_rule["expiration"][0]
    assert expiration["days"] == 7
    assert "expired_object_delete_marker" not in expiration

    assert "noncurrent_version_expiration" not in report_rule
    assert "abort_incomplete_multipart_upload" not in report_rule

    for r in rules:
        if r is report_rule:
            continue
        if "expiration" in r:
            exp = r["expiration"][0]
            assert "days" not in exp, "a second Days-based current-object rule must not exist"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
