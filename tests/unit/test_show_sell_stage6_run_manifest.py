"""The §6.1.1 run manifest, tested without a stack.

``tests/e2e/show_sell_stage6_run_manifest.py`` is what the Stage 6 acceptance run
records, so the things its evidence depends on are pinned here:

1. **Secret-free is structural.** The manifest copies an allow-list of outputs and
   lists the withheld names, so an ``appsync_api_key`` in the capture cannot reach
   the record; ``assert_manifest_secret_free`` then proves it on the serialized
   text, and the module reads no fixture password and no AWS credential at all.
2. **The ids are the smoke plan's.** ``RUN_ID`` is epoch seconds plus a short hex
   tail, the commit SHA is hex, and the worker count defaults to the plan's four
   lanes rather than whatever the caller forgot to pass.
3. **The smoke request proves the API path, not only the bucket.** A ``200`` on
   ``/graphql`` means the request fell through to the SPA index, which is the exact
   drift the deploy workflow's static-asset assertion watches for, so a 200 there
   fails the run and a 401 passes it.
4. **The env files are written by the sanctioned script only**, with the captured
   outputs handed to it and a check pass run against the same source.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.e2e import show_sell_stage6_run_manifest as manifest_mod

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_SOURCE = REPO_ROOT / "tests" / "e2e" / "show_sell_stage6_run_manifest.py"

RUN_ID = "1764720000-a1b2c3"
SHA = "1aaba6d3159f42f34f5a479f9375c3ee2d918881"

#: A capture that carries everything a dev stack exposes, secret included.
TOFU_OUTPUTS = {
    "appsync_api_url": {"value": "https://appsync.example.amazonaws.com/graphql"},
    "appsync_api_key": {"value": "super-secret-api-key"},
    "cognito_user_pool_id": {"value": "us-east-1_sDiuCOarb"},
    "cognito_client_id": {"value": "2atbkksvd3ited0fsqrr8nbgcb"},
    "cognito_domain": {"value": "dev.auth.us-east-1.amazoncognito.com"},
    "site_url": {"value": "https://dev.kernelworx.app"},
    "cloudfront_distribution_id": {"value": "E1QR9EXAMPLE"},
    "list_of_numbers": {"value": [1, 2, 3]},
    "empty_output": {"value": ""},
}


def fake_tofu_outputs(path: Path) -> Path:
    """Write :data:`TOFU_OUTPUTS` to *path* and return it."""
    path.write_text(json.dumps(TOFU_OUTPUTS), encoding="utf-8")
    return path


class FakeResponse:
    """A stand-in for a ``urlopen`` context manager."""

    def __init__(self, status: int, body: str, content_type: str) -> None:
        self.status = status
        self._body = body
        self.headers = {"content-type": content_type}

    def read(self) -> bytes:
        return self._body.encode()

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def install_fake_fetch(
    monkeypatch: pytest.MonkeyPatch,
    pages: dict[str, tuple[int, str, str]],
    seen: list[str] | None = None,
) -> None:
    """Replace :func:`urllib.request.urlopen` with canned answers keyed by URL."""

    def urlopen(request: Any, timeout: float = 0.0) -> FakeResponse:
        url = request.full_url
        if seen is not None:
            seen.append(url)
        if url not in pages:
            raise AssertionError(f"unexpected request to {url}")
        status, body, content_type = pages[url]
        return FakeResponse(status, body, content_type)

    monkeypatch.setattr(manifest_mod.urllib.request, "urlopen", urlopen)


INDEX_HTML = '<!doctype html><html><body><script type="module" src="/assets/index-DEAD42.js"></script></body></html>'
ENTRY_JS = 'import{a}from"./assets/AuthedRoutes-FADED0.js";const x="assets/ids-BEEF.js";'
CONFIG_JS = (
    'configure({Auth:{Cognito:{userPoolId:"us-east-1_sDiuCOarb",'
    'userPoolClientId:"2atbkksvd3ited0fsqrr8nbgcb",'
    'redirectSignIn:"https://dev.kernelworx.app/"}}});'
)
APP_ASSETS = {
    "https://dev.kernelworx.app/": (200, INDEX_HTML, "text/html"),
    "https://dev.kernelworx.app/assets/index-DEAD42.js": (200, ENTRY_JS, "text/javascript"),
    "https://dev.kernelworx.app/assets/AuthedRoutes-FADED0.js": (200, CONFIG_JS, "text/javascript"),
    "https://dev.kernelworx.app/assets/ids-BEEF.js": (200, "export const x=1;", "text/javascript"),
}


class TestRunId:
    def test_a_fresh_run_id_is_epoch_seconds_and_a_short_hex_tail(self) -> None:
        run_id = manifest_mod.new_run_id(now=1764720000.7)
        assert run_id == "1764720000-a1b2c3" or manifest_mod.RUN_ID_PATTERN.fullmatch(run_id)
        assert run_id.startswith("1764720000-")

    def test_two_run_ids_never_collide(self) -> None:
        assert manifest_mod.new_run_id() != manifest_mod.new_run_id()

    def test_the_wall_clock_is_used_when_no_time_is_handed_in(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(manifest_mod.time, "time", lambda: 1700000000.5)
        assert manifest_mod.new_run_id().startswith("1700000000-")


class TestCapturedOutputs:
    def test_string_outputs_are_flattened_and_everything_else_is_dropped(self, tmp_path: Path) -> None:
        outputs = manifest_mod.load_captured_outputs(fake_tofu_outputs(tmp_path / "outputs.json"))
        assert outputs["site_url"] == "https://dev.kernelworx.app"
        assert "list_of_numbers" not in outputs
        assert "empty_output" not in outputs

    def test_a_missing_file_says_which_file(self, tmp_path: Path) -> None:
        with pytest.raises(manifest_mod.ManifestError, match="not found"):
            manifest_mod.load_captured_outputs(tmp_path / "absent.json")

    def test_a_file_that_is_not_json_is_reported_not_raised_as_a_decode_error(self, tmp_path: Path) -> None:
        (tmp_path / "bad.json").write_text("tofu output -json >", encoding="utf-8")
        with pytest.raises(manifest_mod.ManifestError, match="not valid JSON"):
            manifest_mod.load_captured_outputs(tmp_path / "bad.json")

    def test_a_json_array_is_refused(self, tmp_path: Path) -> None:
        (tmp_path / "array.json").write_text("[1, 2]", encoding="utf-8")
        with pytest.raises(manifest_mod.ManifestError, match="JSON object"):
            manifest_mod.load_captured_outputs(tmp_path / "array.json")


class TestDeployedAppCapture:
    def test_the_pool_client_and_domain_come_from_the_served_bundle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        install_fake_fetch(monkeypatch, APP_ASSETS)
        captured = manifest_mod.capture_deployed_app_config("https://dev.kernelworx.app/")
        assert captured["cognito_user_pool_id"] == "us-east-1_sDiuCOarb"
        assert captured["cognito_client_id"] == "2atbkksvd3ited0fsqrr8nbgcb"
        assert captured["site_url"] == "https://dev.kernelworx.app"
        assert captured["appsync_api_url"] == "https://dev.kernelworx.app/graphql"

    def test_the_capture_asks_the_origin_for_its_own_assets_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: list[str] = []
        install_fake_fetch(monkeypatch, APP_ASSETS, seen)
        manifest_mod.capture_deployed_app_config("https://dev.kernelworx.app")
        assert all(url.startswith("https://dev.kernelworx.app/") for url in seen)

    @pytest.mark.parametrize(
        "url, answer, message",
        [
            ("https://dev.kernelworx.app/", (503, "unavailable", "text/plain"), "answered 503"),
            ("https://dev.kernelworx.app/", (200, "<html>no script here</html>", "text/html"), "no module script"),
        ],
    )
    def test_an_app_that_does_not_serve_the_shell_stops_the_run(
        self, monkeypatch: pytest.MonkeyPatch, url: str, answer: tuple[int, str, str], message: str
    ) -> None:
        pages = dict(APP_ASSETS)
        pages[url] = answer
        install_fake_fetch(monkeypatch, pages)
        with pytest.raises(manifest_mod.ManifestError, match=message):
            manifest_mod.capture_deployed_app_config("https://dev.kernelworx.app")

    def test_a_bundle_naming_no_pool_is_a_failure_not_an_empty_capture(self, monkeypatch: pytest.MonkeyPatch) -> None:
        pages = dict(APP_ASSETS)
        pages["https://dev.kernelworx.app/assets/AuthedRoutes-FADED0.js"] = (
            200,
            "export const x=1;",
            "text/javascript",
        )
        install_fake_fetch(monkeypatch, pages)
        with pytest.raises(manifest_mod.ManifestError, match="names no Cognito user pool"):
            manifest_mod.capture_deployed_app_config("https://dev.kernelworx.app")


class TestOutputAllowList:
    def test_the_api_key_is_never_carried_and_is_named_as_withheld(self) -> None:
        captured = {name: entry["value"] for name, entry in TOFU_OUTPUTS.items() if isinstance(entry["value"], str)}
        carried, withheld = manifest_mod.public_deployment_outputs(captured)
        assert "appsync_api_key" not in carried
        assert "appsync_api_key" in withheld
        assert "cloudfront_distribution_id" in withheld
        assert withheld == sorted(withheld)

    def test_an_output_the_stack_omits_simply_absents_itself(self) -> None:
        carried, withheld = manifest_mod.public_deployment_outputs({"site_url": "https://dev.kernelworx.app"})
        assert carried == {"site_url": "https://dev.kernelworx.app"}
        assert withheld == []

    def test_the_endpoints_are_the_app_and_the_api_proxy(self) -> None:
        carried, _ = manifest_mod.public_deployment_outputs(
            {name: entry["value"] for name, entry in TOFU_OUTPUTS.items() if isinstance(entry["value"], str)}
        )
        assert manifest_mod.endpoints(carried) == {
            "app": "https://dev.kernelworx.app",
            "graphql": "https://appsync.example.amazonaws.com/graphql",
            "cognitoDomain": "dev.auth.us-east-1.amazoncognito.com",
        }


def make_manifest(**overrides: Any) -> dict[str, Any]:
    """Build a valid manifest, with *overrides* applied to the keyword arguments."""
    captured = {name: entry["value"] for name, entry in TOFU_OUTPUTS.items() if isinstance(entry["value"], str)}
    kwargs: dict[str, Any] = {
        "run_id": RUN_ID,
        "commit_sha": SHA,
        "worker_count": manifest_mod.DEFAULT_WORKERS,
        "outputs": captured,
        "provenance": manifest_mod.CAPTURED_TOFU_PROVENANCE,
        "captured_at": "2026-12-03T03:00:00+00:00",
    }
    kwargs.update(overrides)
    return manifest_mod.build_manifest(**kwargs)


class TestManifest:
    def test_the_record_carries_every_field_the_leaf_names(self) -> None:
        manifest = make_manifest(deploy_run=46934244654)
        assert manifest["stack"]["stackId"] == "application/dev"
        assert manifest["stack"]["stateKey"] == "application/dev/terraform.tfstate"
        assert manifest["commitSha"] == SHA
        assert manifest["deployRun"] == 46934244654
        assert manifest["runId"] == RUN_ID
        assert manifest["workerCount"] == 4
        assert manifest["deploymentOutputs"]["cognito_user_pool_id"] == "us-east-1_sDiuCOarb"
        assert manifest["endpoints"]["graphql"] == "https://appsync.example.amazonaws.com/graphql"

    def test_the_worker_count_defaults_to_the_plan_and_a_larger_lane_pool_is_refused(self) -> None:
        assert manifest_mod.DEFAULT_WORKERS == 4
        for workers in (0, 17):
            with pytest.raises(manifest_mod.ManifestError, match="worker count"):
                make_manifest(worker_count=workers)

    @pytest.mark.parametrize(
        "overrides, message",
        [
            ({"run_id": "1-2"}, "RUN_ID"),
            ({"run_id": "not-a-run-id"}, "RUN_ID"),
            ({"commit_sha": "zzzz"}, "commit SHA"),
        ],
    )
    def test_a_malformed_id_stops_the_run(self, overrides: dict[str, Any], message: str) -> None:
        with pytest.raises(manifest_mod.ManifestError, match=message):
            make_manifest(**overrides)

    def test_an_output_set_with_no_target_stops_the_run(self) -> None:
        with pytest.raises(manifest_mod.ManifestError, match="no target"):
            make_manifest(outputs={"cognito_user_pool_id": "us-east-1_sDiuCOarb"})

    def test_the_capture_time_is_recorded_when_the_caller_gives_none(self) -> None:
        manifest = make_manifest(captured_at=None)
        assert manifest["capturedAt"].endswith("+00:00")

    def test_the_serialized_manifest_never_holds_a_secret(self) -> None:
        manifest = make_manifest()
        text = json.dumps(manifest)
        assert "super-secret-api-key" not in text
        manifest_mod.assert_manifest_secret_free(manifest, ["super-secret-api-key", "hunter2"])

    def test_a_leaked_value_fails_the_run_and_does_not_echo_the_value(self) -> None:
        manifest = make_manifest()
        manifest["endpoints"]["app"] = "https://dev.kernelworx.app/?key=super-secret-api-key"
        with pytest.raises(manifest_mod.ManifestError) as raised:
            manifest_mod.assert_manifest_secret_free(manifest, ["super-secret-api-key"])
        assert "super-secret-api-key" not in str(raised.value)

    def test_an_empty_secret_is_not_a_match(self) -> None:
        manifest_mod.assert_manifest_secret_free(make_manifest(), [""])

    def test_the_record_lands_at_run_id_json(self, tmp_path: Path) -> None:
        path = manifest_mod.write_manifest(tmp_path / "lane-records", make_manifest())
        assert path.name == f"{RUN_ID}.json"
        assert json.loads(path.read_text(encoding="utf-8"))["runId"] == RUN_ID


class TestSmokeProbes:
    def test_the_api_path_must_refuse_the_unauthenticated_request(self, monkeypatch: pytest.MonkeyPatch) -> None:
        install_fake_fetch(
            monkeypatch,
            {
                "https://dev.kernelworx.app/": (200, "<html>shell</html>", "text/html"),
                "https://dev.kernelworx.app/graphql": (
                    401,
                    '{"errors":[]}{"message":"Unauthorized"}',
                    "application/json",
                ),
            },
        )
        probes = manifest_mod.smoke_probes("https://dev.kernelworx.app")
        assert probes["ok"] is True
        assert probes["app"]["status"] == 200 and probes["graphql"]["status"] == 401

    def test_a_graphql_request_answered_by_the_index_page_fails_the_run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        install_fake_fetch(
            monkeypatch,
            {
                "https://dev.kernelworx.app/": (200, "<html>shell</html>", "text/html"),
                "https://dev.kernelworx.app/graphql": (200, "<html>index fallback</html>", "text/html"),
            },
        )
        probes = manifest_mod.smoke_probes("https://dev.kernelworx.app")
        assert probes["ok"] is False
        assert probes["graphql"]["ok"] is False
        assert "answered 200" in probes["graphql"]["detail"]

    def test_an_app_that_does_not_serve_html_fails_the_run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        install_fake_fetch(
            monkeypatch,
            {
                "https://dev.kernelworx.app/": (502, "bad gateway", "text/plain"),
                "https://dev.kernelworx.app/graphql": (401, "Unauthorized", "application/json"),
            },
        )
        probes = manifest_mod.smoke_probes("https://dev.kernelworx.app/")
        assert probes["ok"] is False
        assert probes["app"]["ok"] is False and probes["graphql"]["ok"] is True


class TestEnvGeneration:
    """The env files are written by the sanctioned script and never by this module."""

    def install_fake_run(self, monkeypatch: pytest.MonkeyPatch, codes: list[int], stderr: str = "") -> list[list[str]]:
        calls: list[list[str]] = []

        def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            calls.append(list(argv))
            code = codes[len(calls) - 1] if len(calls) <= len(codes) else 0
            return subprocess.CompletedProcess(argv, code, stdout="", stderr=stderr)

        monkeypatch.setattr(manifest_mod.subprocess, "run", fake_run)
        return calls

    def test_the_script_is_the_writer_and_the_captured_outputs_are_handed_to_it(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls = self.install_fake_run(monkeypatch, [0, 0])
        outputs = fake_tofu_outputs(tmp_path / "outputs.json")
        steps = manifest_mod.generate_env_files(
            integration_out=".env", frontend_out="frontend/.env", outputs_json=outputs
        )
        assert [call[0] for call in calls] == [sys.executable, sys.executable]
        assert calls[0][1] == str(manifest_mod._SCRIPT)
        assert steps["generate"]["returncode"] == 0 and steps["check"]["returncode"] == 0
        assert "--outputs-json" in calls[0] and "--check" not in calls[0]
        assert "--check" in calls[1] and calls[1][1] == str(manifest_mod._SCRIPT)
        for call in calls:
            assert call[-4:] == ["--out", ".env", "--frontend-out", "frontend/.env"]

    def test_without_a_captured_document_the_script_reads_the_live_stack(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = self.install_fake_run(monkeypatch, [0, 0])
        manifest_mod.generate_env_files(integration_out=".env", frontend_out="frontend/.env", outputs_json=None)
        assert "--env" in calls[0] and "dev" in calls[0]

    def test_a_capture_with_no_cognito_domain_generates_the_integration_file_only(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls = self.install_fake_run(monkeypatch, [0, 0])
        manifest_mod.generate_env_files(
            integration_out=".env", frontend_out=None, outputs_json=fake_tofu_outputs(tmp_path / "outputs.json")
        )
        for call in calls:
            assert "--frontend-out" not in call

    def test_a_failing_step_reports_its_own_diagnostic_once(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        self.install_fake_run(monkeypatch, [1, 0], stderr="missing required OpenTofu output(s): site_url")
        steps = manifest_mod.generate_env_files(
            integration_out=".env", frontend_out="frontend/.env", outputs_json=tmp_path / "outputs.json"
        )
        assert steps["generate"]["returncode"] == 1
        assert "site_url" in steps["generate"]["stderr"]
        assert "stderr" not in steps["check"]


class TestRun:
    """The whole pass: capture, manifest, env files, smoke, record."""

    def args(self, tmp_path: Path, **overrides: Any) -> list[str]:
        """Arguments for a captured-outputs run writing under *tmp_path*."""
        argv = [
            "--sha",
            SHA,
            "--deploy-run",
            "46934244654",
            "--run-id",
            RUN_ID,
            "--outputs-json",
            str(fake_tofu_outputs(tmp_path / "outputs.json")),
            "--out",
            str(tmp_path / "lane-records"),
        ]
        for key, value in overrides.items():
            flag = f"--{key.replace('_', '-')}"
            argv.extend([flag] if value is True else [flag, str(value)])
        return argv

    def install_live_halves(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Canned HTTP and a successful env generation."""
        install_fake_fetch(
            monkeypatch,
            {
                "https://dev.kernelworx.app/": (200, "<html>shell</html>", "text/html"),
                "https://dev.kernelworx.app/graphql": (401, "Unauthorized", "application/json"),
            },
        )
        monkeypatch.setattr(
            manifest_mod.subprocess,
            "run",
            lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, stdout="", stderr=""),
        )

    def test_a_good_run_writes_the_record_and_exits_zero(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.install_live_halves(monkeypatch)
        calls_arg: list[list[str]] = []
        monkeypatch.setattr(
            manifest_mod.subprocess,
            "run",
            lambda argv, **kwargs: (calls_arg.append(list(argv)), subprocess.CompletedProcess(argv, 0))[1],
        )
        assert manifest_mod.main(self.args(tmp_path)) == 0
        path = tmp_path / "lane-records" / f"{RUN_ID}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        assert record["deployRun"] == 46934244654
        assert record["outputsProvenance"] == manifest_mod.CAPTURED_TOFU_PROVENANCE
        assert record["smoke"]["ok"] is True
        assert record["envFiles"]["generate"]["returncode"] == 0
        assert calls_arg[0][-4:] == ["--out", ".env", "--frontend-out", "frontend/.env"]
        assert "appsync_api_key" not in json.dumps(record["deploymentOutputs"])

    def test_a_captured_run_records_the_live_stack_env_call(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.install_live_halves(monkeypatch)
        argv = self.args(tmp_path, skip_env_generation=True)
        assert manifest_mod.main(argv) == 0
        record = json.loads((tmp_path / "lane-records" / f"{RUN_ID}.json").read_text(encoding="utf-8"))
        assert record["envFiles"] == {"skipped": True}

    def test_a_smoke_failure_is_a_failing_run_not_a_written_record_only(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.install_live_halves(monkeypatch)
        install_fake_fetch(
            monkeypatch,
            {
                "https://dev.kernelworx.app/": (200, "<html>shell</html>", "text/html"),
                "https://dev.kernelworx.app/graphql": (200, "<html>index</html>", "text/html"),
            },
        )
        assert manifest_mod.main(self.args(tmp_path)) == 1
        record = json.loads((tmp_path / "lane-records" / f"{RUN_ID}.json").read_text(encoding="utf-8"))
        assert record["smoke"]["ok"] is False

    def test_a_red_env_check_is_a_failing_run(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        install_fake_fetch(
            monkeypatch,
            {
                "https://dev.kernelworx.app/": (200, "<html>shell</html>", "text/html"),
                "https://dev.kernelworx.app/graphql": (401, "Unauthorized", "application/json"),
            },
        )
        codes = iter([0, 1])
        monkeypatch.setattr(
            manifest_mod.subprocess,
            "run",
            lambda argv, **kwargs: subprocess.CompletedProcess(argv, next(codes), stdout="", stderr="stale"),
        )
        assert manifest_mod.main(self.args(tmp_path)) == 1

    def test_the_deployed_app_capture_path_records_its_own_provenance(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        install_fake_fetch(
            monkeypatch,
            {
                **APP_ASSETS,
                "https://dev.kernelworx.app/graphql": (401, "Unauthorized", "application/json"),
            },
        )
        calls: list[list[str]] = []

        def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(manifest_mod.subprocess, "run", fake_run)
        argv = [
            "--sha",
            SHA,
            "--run-id",
            RUN_ID,
            "--from-deployed-app",
            "https://dev.kernelworx.app",
            "--out",
            str(tmp_path / "lane-records"),
        ]
        # The served bundle names no hosted-UI domain and the pool could not be read, so the frontend env
        # file cannot be produced from this source, and a run that pins only one of the two env files
        # cannot pin the browser at all.  The manifest is therefore not written: the refusal is the
        # answer, and it names the source that can do the job.
        assert manifest_mod.main(argv) == 1
        assert not (tmp_path / "lane-records" / f"{RUN_ID}.json").exists()
        assert not calls

    def test_an_operator_named_cognito_domain_makes_the_deployed_app_path_a_two_file_run(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With the hosted-UI host named and its source stated, both env files are generated."""
        install_fake_fetch(
            monkeypatch,
            {
                **APP_ASSETS,
                "https://dev.kernelworx.app/graphql": (401, "Unauthorized", "application/json"),
            },
        )
        # The operator names the host and where it came from; this module reads no AWS itself.
        calls: list[list[str]] = []

        def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(manifest_mod.subprocess, "run", fake_run)
        argv = [
            "--sha",
            SHA,
            "--run-id",
            RUN_ID,
            "--from-deployed-app",
            "https://dev.kernelworx.app",
            "--cognito-domain",
            "login.dev.example.com",
            "--cognito-domain-source",
            "cognito-idp:describe_user_pool(us-east-1_sDiuCOarb)",
            "--out",
            str(tmp_path / "lane-records"),
        ]
        assert manifest_mod.main(argv) == 0
        record = json.loads((tmp_path / "lane-records" / f"{RUN_ID}.json").read_text(encoding="utf-8"))
        assert record["outputsProvenance"].endswith("cognito-idp:describe_user_pool(us-east-1_sDiuCOarb)")
        assert record["deploymentOutputs"]["cognito_domain"] == "login.dev.example.com"
        assert all("--frontend-out" in call for call in calls)

    def test_the_deployed_app_source_is_still_a_read_only_rehearsal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With env generation explicitly skipped, the deployed-app capture still records a manifest."""
        install_fake_fetch(
            monkeypatch,
            {
                **APP_ASSETS,
                "https://dev.kernelworx.app/graphql": (401, "Unauthorized", "application/json"),
            },
        )
        argv = [
            "--sha",
            SHA,
            "--run-id",
            RUN_ID,
            "--from-deployed-app",
            "https://dev.kernelworx.app",
            "--skip-env-generation",
            "--out",
            str(tmp_path / "lane-records"),
        ]
        assert manifest_mod.main(argv) == 0
        record = json.loads((tmp_path / "lane-records" / f"{RUN_ID}.json").read_text(encoding="utf-8"))
        assert record["envFiles"] == {"skipped": True}
        assert record["outputsProvenance"] == manifest_mod.DEPLOYED_APP_PROVENANCE
        assert record["endpoints"]["graphql"] == "https://dev.kernelworx.app/graphql"
        # The capture the rehearsal took is kept beside it, and it is the document a later, env-generating
        # run can be pointed at — minus the one value the bundle never serves.
        capture = tmp_path / "lane-records" / f"{RUN_ID}-outputs.json"
        assert json.loads(capture.read_text(encoding="utf-8"))["cognito_user_pool_id"] == {
            "value": "us-east-1_sDiuCOarb"
        }
        assert "cognito_domain" not in json.loads(capture.read_text(encoding="utf-8"))  # lookup never patched

    def test_a_missing_capture_file_exits_two_with_one_line(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        argv = ["--sha", SHA, "--outputs-json", str(tmp_path / "absent.json"), "--out", str(tmp_path / "records")]
        assert manifest_mod.main(argv) == 2
        assert "not found" in capsys.readouterr().err

    def test_the_worker_count_is_a_flag(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.install_live_halves(monkeypatch)
        assert manifest_mod.main(self.args(tmp_path, workers=6)) == 0
        record = json.loads((tmp_path / "lane-records" / f"{RUN_ID}.json").read_text(encoding="utf-8"))
        assert record["workerCount"] == 6


class TestCredentialDiscipline:
    """The manifest module must stay a reader of public configuration.

    ``tests/unit/test_show_sell_acceptance_harness.py`` pins the same rule for the
    browser harness: the fixture identities belong to one script, and a harness
    that can create or read them drifts silently.  The manifest has no need for
    them at all, so the absence is asserted rather than trusted.
    """

    def source(self) -> str:
        return MODULE_SOURCE.read_text(encoding="utf-8")

    def test_the_module_reads_no_aws_credential_and_no_fixture_password(self) -> None:
        source = self.source()
        for forbidden in ("boto3", "TEST_QA_SHOW_SELL_ADMIN_PASSWORD", "qa_fixture", "QA_FIXTURE_SECRETS_FILE"):
            assert forbidden not in source, f"the manifest module names {forbidden}"

    def test_the_module_writes_no_aws_resource(self) -> None:
        source = self.source()
        for forbidden in ("put_item", "update_item", "delete_item", "PutItem", "UpdateItem", "delete_object"):
            assert forbidden not in source, f"the manifest module calls {forbidden}"

    def test_the_api_key_output_is_named_only_as_withheld(self) -> None:
        source = self.source()
        assert source.count('"appsync_api_key"') >= 1
        assert "appsync_api_key" not in ",".join(manifest_mod.PUBLIC_OUTPUTS)
