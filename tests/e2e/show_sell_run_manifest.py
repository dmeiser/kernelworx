from __future__ import annotations

import argparse
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "DEFAULT_WORKERS",
    "STACK_ID",
    "ManifestError",
    "build_manifest",
    "capture_deployed_app_config",
    "assert_manifest_secret_free",
    "generate_env_files",
    "load_captured_outputs",
    "main",
    "new_run_id",
    "public_deployment_outputs",
    "smoke_probes",
    "write_manifest",
    "write_outputs_capture",
]

STACK_ID = "application/dev"
STATE_BUCKET = "kernelworx-tofu-state-us-east-1-dev"
STATE_KEY = "application/dev/terraform.tfstate"
DEFAULT_REGION = "us-east-1"

DEFAULT_WORKERS = 4
MAX_WORKERS = 16

PUBLIC_OUTPUTS: tuple[str, ...] = (
    "appsync_api_url",
    "cognito_user_pool_id",
    "cognito_client_id",
    "cognito_domain",
    "site_url",
)

WITHHELD_OUTPUTS: tuple[str, ...] = ("appsync_api_key",)

CAPTURED_TOFU_PROVENANCE = "captured-tofu-output-json"
DEPLOYED_APP_PROVENANCE = "deployed-app-config"

RUN_ID_PATTERN = re.compile(r"^\d{10}-[0-9a-f]{6}$")
_SHA_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "generate_integration_env.py"


class ManifestError(RuntimeError): ...


def new_run_id(now: float | None = None) -> str:
    seconds = int(time.time() if now is None else now)
    return f"{seconds}-{secrets.token_hex(3)}"


def load_captured_outputs(path: Path) -> dict[str, str]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ManifestError(f"--outputs-json file not found: {path}") from None
    except json.JSONDecodeError as exc:
        raise ManifestError(f"--outputs-json file {path} is not valid JSON: {exc}") from None
    if not isinstance(raw, dict):
        raise ManifestError(f"--outputs-json file {path} must contain a JSON object")
    outputs: dict[str, str] = {}
    for name, entry in raw.items():
        value = entry.get("value") if isinstance(entry, dict) else entry
        if isinstance(value, str) and value:
            outputs[name] = value
    return outputs


def _fetch(url: str, timeout: float, payload: bytes | None = None, content_type: str = "") -> tuple[int, str, str]:
    request = urllib.request.Request(url, data=payload)
    if payload is not None:
        request.add_header("content-type", content_type)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace"), response.headers.get("content-type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), exc.headers.get("content-type", "")


_POOL_ID_PATTERN = re.compile(r'userPoolId:"([^"]{10,64})"')
_CLIENT_ID_PATTERN = re.compile(r'userPoolClientId:"([^"]{5,64})"')
_MODULE_SRC_PATTERN = re.compile(r'src="(/assets/[A-Za-z0-9._-]+\.js)"')
_CHUNK_PATTERN = re.compile(r"""["'`](\.?/)?assets/([A-Za-z0-9._-]+\.js)["'`]""")


def capture_deployed_app_config(app_url: str, timeout: float = 30.0) -> dict[str, str]:
    origin = app_url.rstrip("/")
    status, html, _ = _fetch(origin + "/", timeout)
    if status != 200:
        raise ManifestError(f"{origin}/ answered {status}; cannot read the deployed app config")
    entry = _MODULE_SRC_PATTERN.search(html)
    if entry is None:
        raise ManifestError(f"{origin}/ served no module script; the SPA index is not what was expected")
    scripts = [origin + entry.group(1)]
    entry_body = _fetch(scripts[0], timeout)[1]
    scripts.extend(f"{origin}/assets/{name}" for _, name in _CHUNK_PATTERN.findall(entry_body)[:40])
    found: dict[str, str] = {}
    for script in scripts:
        body = _fetch(script, timeout)[1]
        for pattern, name in (
            (_POOL_ID_PATTERN, "cognito_user_pool_id"),
            (_CLIENT_ID_PATTERN, "cognito_client_id"),
        ):
            if name not in found:
                match = pattern.search(body)
                if match is not None:
                    found[name] = match.group(1)
        if "cognito_user_pool_id" in found:
            break
    if "cognito_user_pool_id" not in found:
        raise ManifestError(f"the bundle served by {origin} names no Cognito user pool")
    found["site_url"] = origin
    found["appsync_api_url"] = f"{origin}/graphql"
    return found


def public_deployment_outputs(outputs: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    carried = {name: outputs[name] for name in PUBLIC_OUTPUTS if outputs.get(name)}
    withheld = sorted(name for name in outputs if name not in PUBLIC_OUTPUTS)
    return carried, withheld


def endpoints(outputs: dict[str, str]) -> dict[str, str]:
    names = {"app": "site_url", "graphql": "appsync_api_url", "cognitoDomain": "cognito_domain"}
    return {key: outputs[name] for key, name in names.items() if outputs.get(name)}


def build_manifest(
    *,
    run_id: str,
    commit_sha: str,
    worker_count: int,
    outputs: dict[str, str],
    provenance: str,
    deploy_run: int | None = None,
    captured_at: str | None = None,
) -> dict[str, Any]:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise ManifestError(f"RUN_ID {run_id!r} is not the smoke plan's <epoch-seconds>-<6 hex>")
    if not _SHA_PATTERN.fullmatch(commit_sha):
        raise ManifestError(f"commit SHA {commit_sha!r} is not 7-40 hex characters")
    if not 1 <= worker_count <= MAX_WORKERS:
        raise ManifestError(f"worker count must be between 1 and {MAX_WORKERS}")
    carried, withheld = public_deployment_outputs(outputs)
    if "site_url" not in carried or "appsync_api_url" not in carried:
        raise ManifestError("the captured outputs name no site_url and appsync_api_url; the run has no target")
    return {
        "schemaVersion": 1,
        "section": "6.1.1",
        "capturedAt": captured_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "runId": run_id,
        "workerCount": worker_count,
        "stack": {
            "stackId": STACK_ID,
            "stateBucket": STATE_BUCKET,
            "stateKey": STATE_KEY,
            "region": DEFAULT_REGION,
        },
        "commitSha": commit_sha,
        "deployRun": deploy_run,
        "outputsProvenance": provenance,
        "deploymentOutputs": carried,
        "withheldOutputs": withheld,
        "endpoints": endpoints(carried),
    }


def assert_manifest_secret_free(manifest: dict[str, Any], secrets: list[str]) -> None:
    text = json.dumps(manifest)
    for index, secret in enumerate(secrets):
        if secret and secret in text:
            raise ManifestError(f"the manifest carries a value it must never publish (secret #{index})")


def generate_env_files(
    *,
    integration_out: str,
    frontend_out: str | None,
    outputs_json: Path | None,
    stack: str = "dev",
    timeout: float = 300.0,
) -> dict[str, Any]:
    base = [sys.executable, str(_SCRIPT)]
    source = ["--outputs-json", str(outputs_json)] if outputs_json else ["--env", stack]
    frontend = ["--frontend-out", frontend_out] if frontend_out else []
    write = [*base, *source, "--out", integration_out, *frontend]
    check = [*base, *source, "--check", "--out", integration_out, *frontend]
    steps: dict[str, Any] = {}
    for label, argv in (("generate", write), ("check", check)):
        result = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=timeout)
        steps[label] = {"argv": argv[1:], "returncode": result.returncode}
        if result.returncode != 0:
            steps[label]["stderr"] = result.stderr.strip()[-2000:]
    return steps


def smoke_probes(app_url: str, timeout: float = 30.0) -> dict[str, Any]:
    origin = app_url.rstrip("/")
    app_status, _, app_type = _fetch(origin + "/", timeout)
    api_status, _, api_type = _fetch(
        f"{origin}/graphql", timeout, payload=b'{"query":"query { __typename }"}', content_type="application/json"
    )
    app_ok = 200 <= app_status < 300 and app_type.startswith("text/html")
    api_ok = api_status == 401 and "text/html" not in api_type
    graphql_detail = "" if api_ok else f"answered {api_status} with content-type {api_type or 'unknown'}"
    return {
        "app": {"url": f"{origin}/", "status": app_status, "contentType": app_type, "ok": app_ok},
        "graphql": {"url": f"{origin}/graphql", "status": api_status, "ok": api_ok, "detail": graphql_detail},
        "ok": app_ok and api_ok,
    }


def write_outputs_capture(out_dir: Path, run_id: str, outputs: dict[str, str]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{run_id}-outputs.json"
    document = {name: {"value": value} for name, value in sorted(outputs.items())}
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return path


def write_manifest(out_dir: Path, manifest: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{manifest['runId']}.json"
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Write the Stage 6 acceptance run manifest (§6.1.1).")
    parser.add_argument("--sha", required=True, help="the deployed commit this run measures")
    parser.add_argument("--deploy-run", type=int, default=None, help="the green Deploy Dev run id for --sha")
    parser.add_argument("--run-id", default=None, help="the run id to record; a fresh one when omitted")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="lanes/workers the run uses")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--outputs-json", type=Path, default=None, help="a captured `tofu output -json` document")
    source.add_argument("--from-deployed-app", default=None, help="capture the public app config from this origin")
    parser.add_argument(
        "--cognito-domain",
        default=None,
        help="the stack's Cognito hosted-UI host, for the frontend env file; this module never reads AWS, "
        "so a bundle capture cannot supply it and the operator names it here",
    )
    parser.add_argument(
        "--cognito-domain-source",
        default=None,
        help="where --cognito-domain came from, recorded verbatim in the manifest's provenance",
    )
    parser.add_argument("--out", type=Path, default=Path("../lane-records"), help="where to write the manifest")
    parser.add_argument("--integration-env", default=".env", help="integration env file to generate")
    parser.add_argument("--frontend-env", default="frontend/.env", help="frontend env file to generate")
    parser.add_argument(
        "--skip-env-generation",
        action="store_true",
        help="record the manifest without touching env files (a read-only rehearsal)",
    )
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> int:
    run_id = args.run_id or new_run_id()
    capture: Path | None = args.outputs_json
    if args.outputs_json is not None:
        outputs = load_captured_outputs(args.outputs_json)
        provenance = CAPTURED_TOFU_PROVENANCE
    else:
        outputs = capture_deployed_app_config(args.from_deployed_app)
        provenance = DEPLOYED_APP_PROVENANCE
        if "cognito_domain" not in outputs and args.cognito_domain:
            outputs["cognito_domain"] = args.cognito_domain
            provenance = f"{provenance} + {args.cognito_domain_source or 'operator-supplied, source unstated'}"
        capture = write_outputs_capture(args.out, run_id, outputs)
    manifest = build_manifest(
        run_id=run_id,
        commit_sha=args.sha,
        worker_count=args.workers,
        outputs=outputs,
        provenance=provenance,
        deploy_run=args.deploy_run,
    )
    frontend_out = None if args.skip_env_generation else args.frontend_env
    if frontend_out is not None and "cognito_domain" not in outputs:
        manifest_note = (
            f"the frontend env file {args.frontend_env} cannot be generated from the deployed app at "
            f"{args.from_deployed_app}: the served bundle is a same-origin build and carries no "
            f"cognito_domain. Name the host instead — pass --cognito-domain <host> together with "
            f"--cognito-domain-source <where it came from> — or capture the stack outputs "
            f"(tofu -chdir=tofu/application/environments/dev output -json > outputs.json) and pass --outputs-json."
        )
        print(manifest_note)
        return 1
    manifest["envFiles"] = (
        {"skipped": True}
        if args.skip_env_generation
        else generate_env_files(
            integration_out=args.integration_env,
            frontend_out=frontend_out,
            outputs_json=capture,
        )
    )
    manifest["smoke"] = smoke_probes(manifest["endpoints"]["app"])
    withheld_values = [outputs[name] for name in manifest["withheldOutputs"] if name in outputs]
    assert_manifest_secret_free(manifest, withheld_values)
    path = write_manifest(args.out, manifest)
    env_ok = manifest["envFiles"].get("skipped") or all(
        step["returncode"] == 0 for key, step in manifest["envFiles"].items()
    )
    print(f"run manifest: {path}")
    print(f"  run id {run_id} · stack {manifest['stack']['stackId']} · sha {args.sha} · workers {args.workers}")
    print(f"  smoke app {manifest['smoke']['app']['status']} · graphql {manifest['smoke']['graphql']['status']}")
    return 0 if manifest["smoke"]["ok"] and env_ok else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return run(args)
    except (ManifestError, EnvironmentError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
