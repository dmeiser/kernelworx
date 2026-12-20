from __future__ import annotations

import json
from pathlib import Path

import hcl2

REPO_ROOT = Path(__file__).resolve().parents[2]
TF_APP = REPO_ROOT / "tofu" / "application"
WAF_MODULE = TF_APP / "modules" / "waf" / "main.tf"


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


def load_hcl(path: Path) -> dict:
    with path.open() as f:
        return _clean(hcl2.load(f))


def block(value):
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict):
        return value[0]
    return value


def env_waf_module(env: str) -> dict:
    doc = load_hcl(TF_APP / "environments" / env / "main.tf")
    for entry in doc.get("module", []):
        if _norm("waf") in entry:
            return entry["waf"]
    raise AssertionError(f"module waf not found in {env}/main.tf")


def module_default(doc: dict, name: str):
    for entry in doc.get("variable", []):
        if name in entry:
            return entry[name].get("default")
    raise AssertionError(f"variable {name} not found")


def override_blocks_for(doc: dict, action: str) -> set[str]:
    acl = None
    for entry in doc.get("resource", []):
        for bodies in entry.get("aws_wafv2_web_acl", {}).items():
            acl = bodies[1]
    assert acl is not None, "aws_wafv2_web_acl.main not found"
    managed = next(r for e in acl["dynamic"] for r in e["rule"]["content"] if r["name"] == "aws-core-managed-rules")
    selected = set()
    for dyn in block(managed["override_action"])["dynamic"]:
        for name, spec in dyn.items():
            for_each = spec["for_each"]
            if for_each == f'${{var.managed_rule_action == "{action}" ? [1] : []}}':
                selected.add(name)
    return selected


def effective_action(env: str) -> str:
    waf = load_hcl(WAF_MODULE)
    override = env_waf_module(env).get("managed_rule_action")
    return override if override is not None else module_default(waf, "managed_rule_action")


def test_prod_flips_managed_rule_action_to_block():
    assert effective_action("prod") == "Block"


def test_prod_renders_override_none_so_managed_rules_block():
    waf = load_hcl(WAF_MODULE)
    assert override_blocks_for(waf, effective_action("prod")) == {"none"}


def test_dev_stays_in_count_and_renders_count_override():
    assert effective_action("dev") == "Count"
    waf = load_hcl(WAF_MODULE)
    assert override_blocks_for(waf, effective_action("dev")) == {"count"}


def test_ephemeral_creates_no_waf_and_overrides_nothing():
    mod = env_waf_module("ephemeral")
    assert mod["create"] is False
    assert "managed_rule_action" not in mod


def test_module_default_remains_count_for_staged_rollout():
    waf = load_hcl(WAF_MODULE)
    assert module_default(waf, "managed_rule_action") == "Count"
