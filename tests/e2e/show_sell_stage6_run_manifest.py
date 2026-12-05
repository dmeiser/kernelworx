"""The Stage 6 acceptance run manifest: one record of the stack a run ran on.

Checklist leaf §6.1.1 asks for "a secret-free run manifest with stack ID, commit SHA, endpoints,
``RUN_ID``, worker count, and deployment outputs", for env files generated through
``scripts/generate_integration_env.py``, and for one application smoke request.  This module produces all
three in one pass and writes the record as ``<RUN_ID>.json``.

Why the manifest is secret-free by construction rather than by scrubbing: the deployment outputs an
acceptance run needs are a small allow-list (the app origin, the AppSync origin, the Cognito pool, the app
client, the hosted-UI domain).  Anything else a captured ``tofu output -json`` document carries — the
AppSync API key first — is never copied, so there is nothing to redact afterwards.  The withheld names are
still listed, so a reader can see what the record deliberately omits instead of wondering whether the
capture was partial.  ``assert_secret_free`` then proves it on the serialized document: a value handed to
it (a fixture password, an API key) that appears anywhere in the manifest text fails the run.

Two ways the outputs arrive, and the difference is recorded rather than hidden:

* ``--outputs-json FILE`` — a captured ``tofu output -json`` document.  That is the sanctioned source, the
  one ``scripts/generate_integration_env.py`` reads, and it is captured by whoever holds the dev stack
  passphrase: ``tofu -chdir=tofu/application/environments/dev output -json > outputs.json``.
* ``--from-deployed-app <url>`` — the same names read out of the bundle the deployed app already serves.
  No lane on this pipeline holds the passphrase or the state bucket (the QA identity is denied both), so
  without this path the manifest could only ever be written by a human at a laptop.  It is a public read:
  the pool id and app client id are in the shipped JavaScript because the browser needs them, and it never
  touches Cognito or AppSync administration, which is where the "do not look the app client up by name"
  rule lives.  A capture taken this way says so in ``outputsProvenance``.

The smoke request is two probes, both unauthenticated, because the deployed app answers the same way for
paths that do not exist: the static origin proves CloudFront and S3 served the SPA, and a ``/graphql``
request with no token is what proves the AppSync proxy is wired to a running API — it must come back
``401``, not the SPA index.  A ``200`` on the GraphQL probe would mean the API path fell through to the
index page, which is exactly the drift the static-asset assertion in ``.github/workflows/deploy-shared.yml``
watches for.

Nothing here writes to AWS.  The only writes are the manifest record and the env files
``scripts/generate_integration_env.py`` manages.
"""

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

#: The dev stack the stage's acceptance runs execute against.
STACK_ID = "application/dev"
STATE_BUCKET = "kernelworx-tofu-state-us-east-1-dev"
STATE_KEY = "application/dev/terraform.tfstate"
DEFAULT_REGION = "us-east-1"

#: ``SHOW_AND_SELL_SMOKE_TEST_PLAN.md`` §1.2: "Start with 4 lanes/workers."
DEFAULT_WORKERS = 4
MAX_WORKERS = 16

#: Deployment outputs the manifest copies.  This allow-list is the secret-free rule.
PUBLIC_OUTPUTS: tuple[str, ...] = (
    "appsync_api_url",
    "cognito_user_pool_id",
    "cognito_client_id",
    "cognito_domain",
    "site_url",
)

#: Recorded with their names only, so an omitted value is visible as an omission.
WITHHELD_OUTPUTS: tuple[str, ...] = ("appsync_api_key",)

CAPTURED_TOFU_PROVENANCE = "captured-tofu-output-json"
DEPLOYED_APP_PROVENANCE = "deployed-app-config"

#: ``SHOW_AND_SELL_SMOKE_TEST_PLAN.md`` §3.1: UTC epoch seconds plus a short UUID tail.
RUN_ID_PATTERN = re.compile(r"^\d{10}-[0-9a-f]{6}$")
_SHA_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "generate_integration_env.py"


class ManifestError(RuntimeError):
    """The manifest cannot be built, or what was built does not hold the contract."""


def new_run_id(now: float | None = None) -> str:
    """Return a fresh ``RUN_ID`` in the smoke plan's spelling.

    Args:
        now: seconds since the epoch; the wall clock when omitted.
    """
    seconds = int(time.time() if now is None else now)
    return f"{seconds}-{secrets.token_hex(3)}"


def load_captured_outputs(path: Path) -> dict[str, str]:
    """Read a captured ``tofu output -json`` document into ``{name: value}``.

    Args:
        path: the captured document.

    Returns:
        Every string output with a non-empty value.

    Raises:
        ManifestError: the file is missing, is not JSON, or is not an object.
    """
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
    """Make one HTTP request and return ``(status, body, content-type)``.

    A non-2xx response is an answer, not an error: the GraphQL probe expects 401.

    Args:
        url: the request target.
        timeout: seconds to wait.
        payload: request body for a POST; a GET when omitted.
        content_type: the request's content type, for a POST.
    """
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
    """Read the public application configuration out of the deployed bundle.

    The bundle carries the Cognito pool id and the app client id because the
    browser authenticates with them, so reading them back is a public read of what
    the deployment already published.  The hosted-UI domain is deliberately not
    read: the bundle names a sign-in redirect rather than the domain, and a value
    recorded under the wrong name is worse than an absent one.

    Args:
        app_url: the deployed app origin.
        timeout: seconds per request.

    Returns:
        Output-named values, the same names a captured ``tofu output -json`` exposes.

    Raises:
        ManifestError: the app did not answer, or no bundle named the pool.
    """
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
    """Split captured outputs into what the manifest may carry and what it withholds.

    Args:
        outputs: every output the source exposed.

    Returns:
        ``(carried, withheld)``: the allow-listed values, and the names of everything
        else — including ``appsync_api_key`` — sorted for a stable record.
    """
    carried = {name: outputs[name] for name in PUBLIC_OUTPUTS if outputs.get(name)}
    withheld = sorted(name for name in outputs if name not in PUBLIC_OUTPUTS)
    return carried, withheld


def endpoints(outputs: dict[str, str]) -> dict[str, str]:
    """Return the endpoints a run needs to reach the stack.

    Args:
        outputs: the manifest's deployment outputs.
    """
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
    """Assemble the secret-free run manifest.

    Args:
        run_id: the smoke plan's ``RUN_ID``.
        commit_sha: the deployed commit the run measures.
        worker_count: lanes/workers the run will use.
        outputs: deployment outputs from either capture path.
        provenance: which capture path produced them.
        deploy_run: the ``Deploy Dev`` run id that deployed ``commit_sha``, when known.
        captured_at: ISO-8601 timestamp; the wall clock when omitted.

    Returns:
        The manifest, carrying only allow-listed outputs.

    Raises:
        ManifestError: an id is malformed or the outputs name no app or API endpoint.
    """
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
    """Fail if any value that must never be published appears in the manifest.

    Args:
        manifest: the manifest, before it is written.
        secrets: values that must not appear — a fixture password, an API key.

    Raises:
        ManifestError: naming which kind of value leaked, never the value itself.
    """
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
    """Generate then check the integration and frontend env files.

    ``scripts/generate_integration_env.py`` is the only writer: it replaces the
    managed keys in place and preserves every secret the operator already put in
    the file.  The check pass is run against the same outputs so a stale file is
    reported rather than assumed current.

    Args:
        integration_out: the integration env file.
        frontend_out: the frontend env file, or None to generate the integration file alone.
        outputs_json: a captured outputs document; the live stack path when omitted.
        stack: the stack to read when no captured document was supplied.
        timeout: seconds per script run.

    Returns:
        ``{"generate": {"argv": [...], "returncode": n}, "check": {...}}`` with no
        output text: the generated file's own content stays in the file.
    """
    base = [sys.executable, str(_SCRIPT)]
    source = ["--outputs-json", str(outputs_json)] if outputs_json else ["--env", stack]
    # The frontend file needs the stack's cognito_domain output; a capture that
    # does not name it gets the integration file alone rather than a hard failure,
    # because the acceptance run drives the deployed app and never a Vite server.
    frontend = ["--frontend-out", frontend_out] if frontend_out else []
    write = [*base, *source, "--out", integration_out, *frontend]
    check = [*base, *source, "--check", "--out", integration_out, *frontend]
    steps: dict[str, Any] = {}
    for label, argv in (("generate", write), ("check", check)):
        result = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=timeout)
        steps[label] = {"argv": argv[1:], "returncode": result.returncode}
        if result.returncode != 0:
            # The script's own diagnostics are needed to act on a failure; they
            # never echo a managed value (its stale-key report says so by design).
            steps[label]["stderr"] = result.stderr.strip()[-2000:]
    return steps


def smoke_probes(app_url: str, timeout: float = 30.0) -> dict[str, Any]:
    """Complete the run's application smoke request against the deployed stack.

    Args:
        app_url: the deployed app origin.
        timeout: seconds per request.

    Returns:
        One record per probe, and ``ok`` only when the SPA served and the API path
        refused an unauthenticated request.
    """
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
    """Write a deployed-app capture in the shape ``tofu output -json`` uses.

    ``scripts/generate_integration_env.py`` reads a captured document, so a capture
    taken from the served bundle is handed to it in the same shape rather than
    forcing the live-stack path, which needs the state passphrase no lane holds.

    Args:
        out_dir: where the run's records go.
        run_id: the run this capture belongs to.
        outputs: the captured values.

    Returns:
        The path written.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{run_id}-outputs.json"
    document = {name: {"value": value} for name, value in sorted(outputs.items())}
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return path


def write_manifest(out_dir: Path, manifest: dict[str, Any]) -> Path:
    """Write the manifest as ``<RUN_ID>.json``.

    Args:
        out_dir: where to write.
        manifest: the record.

    Returns:
        The path written.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{manifest['runId']}.json"
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse the manifest runner's arguments."""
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
    """Build, verify, and write one run manifest; return the process exit code.

    Args:
        args: parsed command-line arguments.
    """
    run_id = args.run_id or new_run_id()
    capture: Path | None = args.outputs_json
    if args.outputs_json is not None:
        outputs = load_captured_outputs(args.outputs_json)
        provenance = CAPTURED_TOFU_PROVENANCE
    else:
        outputs = capture_deployed_app_config(args.from_deployed_app)
        provenance = DEPLOYED_APP_PROVENANCE
        if "cognito_domain" not in outputs and args.cognito_domain:
            # The bundle is a same-origin build and carries no hosted-UI host, so the operator names it —
            # and names where the value came from, because a login host guessed into an env file pins the
            # run to a deployment that may not be the one under test.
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
        # The frontend env file names the stack's hosted-UI domain.  The deployed bundle never carries
        # that value — it is a stack output, not app configuration — so a capture taken from the running
        # app cannot produce the file.  Generating the integration file alone used to be reported as a
        # run with one env file; an acceptance run drives the deployed app through a browser, so the
        # frontend file is not optional and the omission is a failed manifest.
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
    # A secret can only reach the manifest through the deployment outputs, so the
    # check runs on the withheld values themselves; the fixture passwords are not
    # read here, and this module never opens the fixture secrets file.
    withheld_values = [outputs[name] for name in manifest["withheldOutputs"] if name in outputs]
    assert_manifest_secret_free(manifest, withheld_values)
    path = write_manifest(args.out, manifest)
    # A manifest that skipped the env step proves nothing about the deployment it names: the env files
    # are how a run's browser and its API are pinned to one stack.  --skip-env-generation stays available
    # for a read-only rehearsal, and such a manifest says so and is never accepted by the walk.
    env_ok = manifest["envFiles"].get("skipped") or all(
        step["returncode"] == 0 for key, step in manifest["envFiles"].items()
    )
    print(f"run manifest: {path}")
    print(f"  run id {run_id} · stack {manifest['stack']['stackId']} · sha {args.sha} · workers {args.workers}")
    print(f"  smoke app {manifest['smoke']['app']['status']} · graphql {manifest['smoke']['graphql']['status']}")
    return 0 if manifest["smoke"]["ok"] and env_ok else 1


def main(argv: list[str] | None = None) -> int:
    """Entry point: run, and report a manifest error as a one-line failure."""
    args = parse_args(argv)
    try:
        return run(args)
    except (ManifestError, EnvironmentError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
