from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "dynamodb-drop-gsi.sh"
DEPLOY_SHARED = REPO_ROOT / ".github" / "workflows" / "deploy-shared.yml"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
DYNAMODB_MAIN_TF = REPO_ROOT / "tofu" / "application" / "modules" / "dynamodb" / "main.tf"

TABLE_ADDR = "module.dynamodb.aws_dynamodb_table.order_fulfillments"
INDEX_NAME = "campaignId-createdAt-index"
TABLE_NAME = "kernelworx-order-fulfillments-ue1-dev"

DROP_STEP_NAME = "Drop legacy order_fulfillments GSI before plan"
VERIFY_STEP_NAME = "Verify order_fulfillments GSI removal persisted to OpenTofu state"

AWS_STUB = f"""#!{sys.executable}
import json
import os
import sys
from pathlib import Path

state_path = Path(os.environ["FAKE_AWS_DIR"]) / "state.json"
state = json.loads(state_path.read_text())
args = sys.argv[1:]

def save():
    state_path.write_text(json.dumps(state))

if args[:2] == ["dynamodb", "describe-table"]:
    state["describe_calls"] = state.get("describe_calls", 0) + 1
    if state.get("delete_requested") and not state.get("index_dropped"):
        if state["describe_calls"] >= state["drop_on_describe"]:
            state["index_dropped"] = True
            state["remaining_polls_for_active"] = state.get("updating_polls_after_drop", 0)
    gsi = []
    if state["index_present"] and not state.get("index_dropped"):
        gsi = [{{"IndexName": state["index_name"], "IndexStatus": "ACTIVE"}}]
    status = state["table_status"]
    if state.get("index_dropped") and state.get("remaining_polls_for_active", 0) > 0:
        status = "UPDATING"
        state["remaining_polls_for_active"] -= 1
    save()
    print(json.dumps({{"Table": {{"TableName": state["table_name"], "TableStatus": status, "GlobalSecondaryIndexes": gsi}}}}))
    sys.exit(0)

if args[:2] == ["dynamodb", "update-table"]:
    spec_index = args.index("--global-secondary-index-updates") + 1
    state.setdefault("update_specs", []).append(json.loads(args[spec_index]))
    state["delete_requested"] = True
    save()
    print("{{}}")
    sys.exit(0)

print("unexpected aws args: " + repr(args), file=sys.stderr)
sys.exit(2)
"""

TOFU_STUB = f'''#!{sys.executable}
import os
import sys
from pathlib import Path

fake_dir = Path(os.environ["FAKE_AWS_DIR"])
args = sys.argv[1:]
if args[:2] == ["state", "list"]:
    print((fake_dir / "state_list.txt").read_text(), end="")
    sys.exit(0)
if args[:2] == ["state", "show"]:
    print('  name = "{TABLE_NAME}"')
    sys.exit(0)
print("unexpected tofu args: " + repr(args), file=sys.stderr)
sys.exit(2)
'''


def _run_drop_script(
    tmp_path: Path,
    *,
    in_state: bool = True,
    index_present: bool = True,
    drop_on_describe: int = 1,
    poll_attempts: int = 10,
    poll_seconds: str = "0",
    updating_polls_after_drop: int = 0,
) -> tuple[subprocess.CompletedProcess[str], dict]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in (("aws", AWS_STUB), ("tofu", TOFU_STUB)):
        path = bin_dir / name
        path.write_text(body)
        path.chmod(0o755)

    state = {
        "table_name": TABLE_NAME,
        "index_name": INDEX_NAME,
        "index_present": index_present,
        "table_status": "ACTIVE",
        "drop_on_describe": drop_on_describe,
        "updating_polls_after_drop": updating_polls_after_drop,
        "update_specs": [],
        "describe_calls": 0,
    }
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir(exist_ok=True)
    (fake_dir / "state.json").write_text(json.dumps(state))
    (fake_dir / "state_list.txt").write_text((TABLE_ADDR + "\n") if in_state else "module.other.resource.x\n")

    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    env["FAKE_AWS_DIR"] = str(fake_dir)
    env["GSI_DROP_POLL_ATTEMPTS"] = str(poll_attempts)
    env["GSI_DROP_POLL_SECONDS"] = poll_seconds

    result = subprocess.run(
        [str(SCRIPT), TABLE_ADDR, INDEX_NAME],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    final_state = json.loads((fake_dir / "state.json").read_text())
    return result, final_state


def test_script_is_executable_and_shellcheck_listed():
    assert SCRIPT.is_file()
    assert SCRIPT.stat().st_mode & 0o111, "script must be executable"
    ci_text = CI_WORKFLOW.read_text()
    assert "scripts/dynamodb-drop-gsi.sh" in ci_text


def test_drops_present_index_and_waits_until_gone_and_active(tmp_path: Path):
    result, state = _run_drop_script(
        tmp_path, index_present=True, drop_on_describe=3, poll_attempts=10, updating_polls_after_drop=1
    )
    assert result.returncode == 0, result.stderr
    assert state["update_specs"] == [[{"Delete": {"IndexName": INDEX_NAME}}]]
    assert state["index_dropped"] is True
    assert state["remaining_polls_for_active"] == 0
    assert state["describe_calls"] >= 4
    assert "confirmed absent" in result.stderr
    assert "<none>" in result.stderr


def test_noop_when_index_already_absent_does_not_call_update_table(tmp_path: Path):
    result, state = _run_drop_script(tmp_path, index_present=False)
    assert result.returncode == 0, result.stderr
    assert state["update_specs"] == []
    assert state["describe_calls"] == 1
    assert "already absent" in result.stderr


def test_noop_when_table_not_in_opentofu_state(tmp_path: Path):
    result, state = _run_drop_script(tmp_path, in_state=False)
    assert result.returncode == 0, result.stderr
    assert state["update_specs"] == []
    assert state["describe_calls"] == 0


def test_fails_when_gsi_deletion_times_out(tmp_path: Path):
    result, state = _run_drop_script(tmp_path, drop_on_describe=10_000, poll_attempts=3)
    assert result.returncode != 0
    assert len(state["update_specs"]) == 1
    assert "::error::Timed out" in result.stderr


def test_workflow_runs_migration_before_plan_and_verifies_state_after_apply():
    workflow = yaml.safe_load(DEPLOY_SHARED.read_text())
    steps = workflow["jobs"]["deploy"]["steps"]
    names = [s.get("name") for s in steps]

    assert names.count(DROP_STEP_NAME) == 1
    assert names.count(VERIFY_STEP_NAME) == 1

    drop_idx = names.index(DROP_STEP_NAME)
    verify_idx = names.index(VERIFY_STEP_NAME)
    assert names.index("OpenTofu init") < drop_idx
    assert names.index("Ensure AppSync reference-releasing updates precede function/datasource deletes") < drop_idx
    assert drop_idx < names.index("OpenTofu plan")
    assert verify_idx > names.index("OpenTofu apply")

    drop_step = steps[drop_idx]
    assert drop_step["working-directory"] == "${{ inputs.tofu-directory }}"
    assert "scripts/dynamodb-drop-gsi.sh" in drop_step["run"]
    assert TABLE_ADDR in drop_step["run"]
    assert INDEX_NAME in drop_step["run"]
    for key in ("TF_VAR_encryption_passphrase", "TF_VAR_google_client_id", "TF_VAR_google_client_secret"):
        assert key in drop_step["env"]

    verify_step = steps[verify_idx]
    assert verify_step["working-directory"] == "${{ inputs.tofu-directory }}"
    assert TABLE_ADDR in verify_step["run"]
    assert INDEX_NAME in verify_step["run"]


def test_order_fulfillments_hcl_declares_no_inline_gsi():
    text = DYNAMODB_MAIN_TF.read_text()
    start = text.index('resource "aws_dynamodb_table" "order_fulfillments" {')
    end = text.index("\n}\n", start) + 2
    block = text[start:end]
    assert "global_secondary_index" not in block
    assert INDEX_NAME not in block
