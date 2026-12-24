from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_WORKFLOWS = ("deploy-dev.yml", "deploy-shared.yml")
PINNED_REF = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")


def _external_action_refs(workflow: dict[str, Any]) -> list[str]:
    refs: list[str] = []
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            uses = step.get("uses")
            if uses and not uses.startswith("./"):
                refs.append(uses)
    return refs


@pytest.mark.parametrize("filename", DEPLOY_WORKFLOWS)
def test_deploy_workflow_third_party_actions_pinned_to_commit_sha(filename: str) -> None:
    workflow_path = REPO_ROOT / ".github" / "workflows" / filename
    workflow = yaml.safe_load(workflow_path.read_text())
    refs = _external_action_refs(workflow)

    assert refs
    unpinned = [ref for ref in refs if not PINNED_REF.fullmatch(ref)]
    assert not unpinned, f"{filename} has actions not pinned to a 40-char commit SHA: {unpinned}"
