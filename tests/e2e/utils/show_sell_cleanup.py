"""Scenario-scoped, dependency-ordered cleanup for lane-aware Show & Sell suites.

WORK-193 §9.2.1: a lane's scenario runs inside a ``finally`` so that every row it
wrote is removed whether the scenario returned, failed, or was refused mid-way —
and the removals happen in dependency order, children before parents, so a delete
never orphans a row that still references it and a product-mediated step always
sees its parent in place until the last steps.

The domain order below is the §9.2.1 work order's enumeration, verbatim; each
domain names the data-model section whose rows it removes:

- ``artifacts``       the scenario's own files — uploads, downloads, ICS builds
- ``obligations``     ``WeOweObligation`` and ``WeOweFulfillment`` rows (spec §5.15)
- ``finalization``    ``ShowAndSellFinalization`` and its cash/credit version rows (§5.16)
- ``sales``           ``ShowAndSellSale`` and ``ShowAndSellSaleLineItem`` rows (§5.14)
- ``signups``         ``ShowAndSellSignup`` rows (§5.13)
- ``work``            ``ScoutCommitment`` work rows (§5.13)
- ``slots``           ``ShowAndSellSlot`` rows (§5.12)
- ``events``          ``ShowAndSell`` event metadata partitions (§5.10)
- ``orders``          ``OrderFulfillment`` rows (§5.19)
- ``custody``         ``ScoutCustodyBalance`` rows (§5.9)
- ``movements``       only the ``InventoryMovement`` rows this scenario wrote (§5.8)
- ``on_order``        Council on-order balance adjustments (§5.7)
- ``memberships``     ``UnitCampaignMembership`` rows (§5.6)
- ``campaigns``       Campaign rows on the legacy roster
- ``catalogs``        catalogs this scenario created
- ``qr_methods``      ``UnitPaymentMethod`` QR rows (§5.4)
- ``qr_objects``      QR object files uploaded to the exports bucket
- ``invites``         ``UnitInvite`` rows (§5.3)
- ``unit_campaigns``  ``UnitCampaign`` rows (§5.5)
- ``units``           Unit rows (§5.1)
- ``grants``          ``UnitAccessGrant`` rows (§5.2)
- ``seller_profiles`` SellerProfile rows — the last rows a lane owns

Two rules the mechanism enforces, because a lane sweep that breaks either of them
leaves residue a future card has to rediscover (the WORK-173/174/175/176/177
residue ledgers on WORK-193):

1. **Scope.** A step may only remove rows this scenario owns. Every step carries a
   typed lane token (``unit=<uuid>``, ``data-id=<DATA_ID>``, …, the same vocabulary
   ``scripts/qa_fixture.py sweep`` accepts). A token that is not this run's — bound
   at construction or carrying this run's ``DATA_ID`` — is refused with an observed
   row naming the refusal: another lane's data is never removed by this cleanup.
   That is the other-lane-canary protection.
2. **Movements are the audit trail.** §2.8.7's sweep skips append-only
   ``InventoryMovement`` ``HISTORY`` rows; this mechanism does not sweep them at
   all. The ``movements`` domain removes only the movement rows the scenario wrote
   itself, and only through a token bound to this run — a movement row no token of
   this run names is refused by rule 1, exactly as the sweep refuses it.

Evidence retention: every run writes ``cleanup-record.json`` into its evidence
directory (the lane's artifact directory, per attempt) — the receipt of what the
cleanup removed, step by step, with its verdict. The record is written even when a
step fails, when the probe fails, or when the scenario body raised before the
cleanup ran; the mechanism never deletes evidence, only the rows it is told to
remove. A record write that fails is reported, never swallowed.

Usage::

    cleanup = ScenarioCleanup(
        data_id=resources.data_id,
        lane_id=resources.lane_id,
        bound_tokens={"unit": [unit_id], "unit-campaign": [campaign_id]},
        evidence_dir=resources.artifact_dir,
    )
    with cleanup:  # finally semantics: the body may return or raise
        cleanup.register(
            domain="events",
            token=f"show-and-sell={event_id}",
            action=lambda: delete_event(event_id),
        )
        ...  # the scenario writes its rows and registers each one as it goes

    cleanup.assert_clean()  # raises StageTwoCleanupError on any failed step
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils.show_sell_lane_ids import (
    LANE_ID_PATTERN,
    LaneIdError,
    belongs_to_data_id,
    parse_data_id,
)

__all__ = [
    "CLEANUP_DOMAIN_ORDER",
    "TOKEN_KINDS",
    "CleanupOutcome",
    "CleanupStep",
    "ScenarioCleanup",
    "ScenarioCleanupError",
    "cleanup_verdict",
    "domain_rank",
    "is_cleanup_domain",
    "parse_cleanup_token",
    "read_cleanup_record",
]

# The §9.2.1 work order's enumeration, verbatim: children before parents.
CLEANUP_DOMAIN_ORDER: tuple[str, ...] = (
    "artifacts",
    "obligations",
    "finalization",
    "sales",
    "signups",
    "work",
    "slots",
    "events",
    "orders",
    "custody",
    "movements",
    "on_order",
    "memberships",
    "campaigns",
    "catalogs",
    "qr_methods",
    "qr_objects",
    "invites",
    "unit_campaigns",
    "units",
    "grants",
    "seller_profiles",
)

DOMAIN_RANK: dict[str, int] = {domain: rank for rank, domain in enumerate(CLEANUP_DOMAIN_ORDER)}

_UUID_SHAPE = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

# The token vocabulary and shapes mirror scripts/qa_fixture.py's TOKEN_SHAPES, so a
# cleanup token and a sweep token naming the same row are the same string. The
# data-id kind also accepts a <City>-<DATA_ID> display name, which
# belongs_to_data_id already reads as this run's.
_TOKEN_SHAPES: dict[str, str] = {
    "unit": _UUID_SHAPE,
    "unit-campaign": _UUID_SHAPE,
    "campaign": _UUID_SHAPE,
    "profile": _UUID_SHAPE,
    "show-and-sell": _UUID_SHAPE,
    "order": f"ORDER#{_UUID_SHAPE}#[A-Za-z0-9_-]{{4,64}}",
    "join-code": r"[A-Z0-9]{16}",
    "idem": r"[A-Za-z][A-Za-z0-9_-]{7,127}",
}
_TOKEN_PATTERNS: dict[str, re.Pattern[str]] = {kind: re.compile(f"^{shape}$") for kind, shape in _TOKEN_SHAPES.items()}
# A display data-id token is a single-word city prefix carrying a real
# DATA_ID (``Denver-<DATA_ID>``). An arbitrary hyphen-separated prefix
# (``Foo-Bar-Baz``) is not a display name for this run's data and must not
# parse as a data-id token: it would register a step that can never belong
# to the run and mask a mistyped token.
_DISPLAY_CITY_SHAPE = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")

# The kinds the sweep vocabulary adds beyond stage2.LANE_TOKEN_KINDS.
TOKEN_KINDS: tuple[str, ...] = ("data-id", *_TOKEN_SHAPES)


class ScenarioCleanupError(ValueError): ...


def is_cleanup_domain(domain: str) -> bool:
    return domain in DOMAIN_RANK


def domain_rank(domain: str) -> int:
    if domain not in DOMAIN_RANK:
        raise ScenarioCleanupError(
            f"{domain!r}: not a cleanup domain; expected one of {', '.join(CLEANUP_DOMAIN_ORDER)}"
        )
    return DOMAIN_RANK[domain]


def _data_id_token_shape_ok(raw: str) -> bool:
    try:
        parse_data_id(raw)
        return True
    except LaneIdError:
        city, _, carried = raw.partition("-")
        if not city or _DISPLAY_CITY_SHAPE.fullmatch(city) is None:
            return False
        try:
            parse_data_id(carried)
            return True
        except LaneIdError:
            return False


def parse_cleanup_token(value: str) -> tuple[str, str]:
    """Split a ``<kind>=<value>`` lane token and validate its kind and shape."""
    kind, separator, raw = value.partition("=")
    if not separator or not kind or not raw:
        raise ScenarioCleanupError(f"{value!r}: a cleanup token names its kind, e.g. unit-campaign=<uuid>")
    if kind not in TOKEN_KINDS:
        raise ScenarioCleanupError(f"{value!r}: unknown token kind; expected one of {', '.join(TOKEN_KINDS)}")
    if kind == "data-id":
        if not _data_id_token_shape_ok(raw):
            raise ScenarioCleanupError(
                f"{value!r}: a data-id token must be a <RUN_ID>-<SCENARIO_ID>-<LANE_ID>-<ATTEMPT_ID> "
                "DATA_ID or a <City>-<DATA_ID> display name"
            )
        return kind, raw
    if _TOKEN_PATTERNS[kind].fullmatch(raw) is None:
        raise ScenarioCleanupError(
            f"{value!r}: a {kind} token must match its sweep shape; "
            "a short or partial token could name another run's rows"
        )
    return kind, raw


def read_cleanup_record(path: str | Path) -> dict[str, Any]:
    """Read back the cleanup receipt a run wrote into its evidence directory."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cleanup_verdict(results: Sequence[str], *, strict: bool | None = None) -> str:
    """Collapse step results into one verdict, the §2.8.7 fail-closed way.

    Any failed result fails. A blocked result fails only under ``SS_STRICT_CLEANUP``
    (``stage2.STRICT_CLEANUP``), matching ``assert_cleanup_clean``.
    """
    if strict is None:
        strict = stage2.STRICT_CLEANUP
    if stage2.CLEANUP_FAILED in results:
        return stage2.CLEANUP_FAILED
    if strict and stage2.CLEANUP_BLOCKED in results:
        return stage2.CLEANUP_BLOCKED
    return stage2.CLEANUP_OBSERVED


@dataclass(frozen=True)
class CleanupStep:
    seq: int
    domain: str
    token: str
    kind: str
    raw: str
    acceptance: str
    summary: str
    action: Callable[[], str | None]

    @property
    def rank(self) -> int:
        return DOMAIN_RANK[self.domain]


@dataclass(frozen=True)
class CleanupOutcome:
    data_id: str
    lane_id: str
    run_id: str
    scenario_id: str
    attempt_id: str
    started_at: str
    finished_at: str
    scenario_error: str
    steps: tuple[dict[str, Any], ...]
    residue: tuple[str, ...] | None
    residue_error: str
    canary: str
    verdict: str
    record_path: str | None
    record_error: str

    @property
    def rows(self) -> list[dict[str, str]]:
        """The §2.8.7 cleanup-row vocabulary over this run's steps, residue and canary."""
        rows: list[dict[str, str]] = []
        for record in self.steps:
            summary = record["summary"]
            if record["result"] != stage2.CLEANUP_OBSERVED and record["error"]:
                summary = f"{summary} — {record['error']}"
            rows.append(stage2.cleanup_row(record["acceptance"], summary, record["result"]))
        if self.residue is not None or self.residue_error:
            if self.residue_error:
                rows.append(
                    stage2.cleanup_row(
                        "§9.2.1 residue",
                        f"the residue probe failed: {self.residue_error} — a probe that cannot "
                        "read back is not evidence of a clean lane",
                        stage2.CLEANUP_FAILED,
                    )
                )
            elif self.residue:
                rows.append(
                    stage2.cleanup_row(
                        "§9.2.1 residue",
                        "the residue probe still finds this lane's rows: " + ", ".join(self.residue),
                        stage2.CLEANUP_FAILED,
                    )
                )
            else:
                rows.append(
                    stage2.cleanup_row(
                        "§9.2.1 residue",
                        "the residue probe reads this lane back clean after the cleanup",
                        stage2.CLEANUP_OBSERVED,
                    )
                )
        if self.canary != "not-checked":
            if self.canary == "intact":
                rows.append(
                    stage2.cleanup_row(
                        "§9.2.1 canary",
                        "the other lane's canary read back intact after this cleanup",
                        stage2.CLEANUP_OBSERVED,
                    )
                )
            else:
                rows.append(
                    stage2.cleanup_row(
                        "§9.2.1 canary",
                        f"the other lane's canary is not proven intact: {self.canary}",
                        stage2.CLEANUP_FAILED,
                    )
                )
        return rows


class ScenarioCleanup:
    """One scenario's ``finally`` cleanup: register rows as you write them, run once.

    The context-manager form is the ``finally``: ``run()`` happens on ``__exit__``
    whether the body returned, raised, or was refused mid-way, and the body's
    exception is never swallowed. Steps run in dependency order — domain rank,
    then registration order within a domain — and a step that fails is a verdict,
    never a crash mid-teardown: every later step still runs.
    """

    def __init__(
        self,
        *,
        data_id: str,
        lane_id: str = "",
        bound_tokens: Mapping[str, Sequence[str]] | None = None,
        evidence_dir: str | Path | None = None,
        residue_probe: Callable[[], Sequence[str]] | None = None,
        canary_check: Callable[[], bool] | None = None,
        now: Callable[[], float] | None = None,
    ) -> None:
        try:
            parsed = parse_data_id(data_id)
        except LaneIdError as exc:
            raise ScenarioCleanupError(
                f"{data_id!r}: not a <RUN_ID>-<SCENARIO_ID>-<LANE_ID>-<ATTEMPT_ID> DATA_ID: {exc}"
            ) from exc
        if lane_id and LANE_ID_PATTERN.fullmatch(lane_id) is None:
            raise ScenarioCleanupError(f"{lane_id!r}: a lane id must match L<zero-padded-index>, e.g. L01")
        bound: dict[str, tuple[str, ...]] = {}
        for kind, values in (bound_tokens or {}).items():
            if kind not in TOKEN_KINDS:
                raise ScenarioCleanupError(f"{kind!r}: unknown token kind; expected one of {', '.join(TOKEN_KINDS)}")
            if isinstance(values, (str, bytes)):
                # A bare string is iterable: tuple() over it would register each
                # character as its own token, silently scoping the plan wrong.
                raise ScenarioCleanupError(f"{kind!r}: bound tokens must be a sequence of tokens, not a bare string")
            bound[kind] = tuple(values)
        self._data_id = data_id
        self._parsed = parsed
        self._lane_id = lane_id
        self._bound = bound
        self._evidence_dir = Path(evidence_dir) if evidence_dir is not None else None
        self._residue_probe = residue_probe
        self._canary_check = canary_check
        self._now = now
        self._steps: list[CleanupStep] = []
        self.outcome: CleanupOutcome | None = None

    @property
    def data_id(self) -> str:
        return self._data_id

    @property
    def steps(self) -> tuple[CleanupStep, ...]:
        return tuple(self._steps)

    def register(
        self,
        *,
        domain: str,
        token: str,
        action: Callable[[], str | None],
        acceptance: str = "§9.2.1",
        summary: str = "",
    ) -> None:
        """Add one row this scenario owns to the cleanup plan.

        The action removes the row (or reports it was already gone); returning a
        string appends it to the step's summary as the observed note. Raising is
        the step's verdict: ``CleanupBlocked`` blocks, any other exception fails.
        """
        if domain not in DOMAIN_RANK:
            raise ScenarioCleanupError(
                f"{domain!r}: not a cleanup domain; expected one of {', '.join(CLEANUP_DOMAIN_ORDER)}"
            )
        kind, raw = parse_cleanup_token(token)
        if not callable(action):
            raise ScenarioCleanupError(f"{token!r}: a cleanup step needs a callable action")
        if not summary:
            summary = f"remove this lane's {domain} row named {token}"
        self._steps.append(
            CleanupStep(
                seq=len(self._steps),
                domain=domain,
                token=token,
                kind=kind,
                raw=raw,
                acceptance=acceptance,
                summary=summary,
                action=action,
            )
        )

    def bind(self, kind: str, tokens: Sequence[str]) -> None:
        """Bind tokens this scenario owns to the run, as it discovers them.

        A scenario learns some of its row ids mid-flight — the ids the product
        assigned when it wrote the row — so it binds them as it writes them and
        registers the matching cleanup step. Binding applies the same scope the
        constructor does: the kind must be a known token kind, and a bare string
        is refused because iterating it would register each character as its own
        token. A bound token scopes the run's steps; it never widens them to
        another lane's rows.
        """
        if kind not in TOKEN_KINDS:
            raise ScenarioCleanupError(f"{kind!r}: unknown token kind; expected one of {', '.join(TOKEN_KINDS)}")
        if isinstance(tokens, (str, bytes)):
            # A bare string is iterable: tuple() over it would bind each
            # character as its own token, silently scoping the plan wrong.
            raise ScenarioCleanupError(f"{kind!r}: bound tokens must be a sequence of tokens, not a bare string")
        self._bound[kind] = self._bound.get(kind, ()) + tuple(tokens)

    def _token_belongs_to_run(self, step: CleanupStep) -> bool:
        if step.kind == "data-id":
            return step.raw == self._data_id or belongs_to_data_id(step.raw, self._data_id)
        return step.raw in self._bound.get(step.kind, ()) or belongs_to_data_id(step.raw, self._data_id)

    def _stamp(self) -> str:
        return datetime.fromtimestamp((self._now or time.time)(), tz=timezone.utc).isoformat()

    def _write_record(self, payload: dict[str, Any]) -> tuple[str | None, str]:
        if self._evidence_dir is None:
            return None, ""
        try:
            self._evidence_dir.mkdir(parents=True, exist_ok=True)
            target = self._evidence_dir / "cleanup-record.json"
            target.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            return str(target), ""
        except OSError as exc:
            return None, f"{type(exc).__name__}: {exc}"

    def run(
        self,
        *,
        residue_probe: Callable[[], Sequence[str]] | None = None,
        canary_check: Callable[[], bool] | None = None,
        scenario_error: str = "",
    ) -> CleanupOutcome:
        """Run every registered step in dependency order and write the receipt.

        Total by construction: a step that raises is a verdict, a probe that raises
        fails closed, a canary that cannot be read fails closed, and a record that
        cannot be written is reported — none of them abort the cleanup or crash the
        lane. ``residue_probe``/``canary_check`` default to the construction-time
        callables; passing one here overrides it for this run.
        """
        probe = residue_probe if residue_probe is not None else self._residue_probe
        check = canary_check if canary_check is not None else self._canary_check
        started = self._stamp()

        step_records: list[dict[str, Any]] = []
        for step in sorted(self._steps, key=lambda item: (item.rank, item.seq)):
            if not self._token_belongs_to_run(step):
                step_records.append(
                    {
                        "domain": step.domain,
                        "rank": step.rank,
                        "seq": step.seq,
                        "token": step.token,
                        "acceptance": step.acceptance,
                        "summary": (
                            f"refused: {step.token} is not this lane's row — another lane's data "
                            "is not removed by this cleanup"
                        ),
                        "result": stage2.CLEANUP_OBSERVED,
                        "error": "",
                    }
                )
                continue
            try:
                note = step.action()
                result = stage2.CLEANUP_OBSERVED
                summary = step.summary if not note else f"{step.summary}: {note}"
                error = ""
            except stage2.CleanupBlocked as exc:
                result, summary, error = stage2.CLEANUP_BLOCKED, step.summary, f"CleanupBlocked: {exc}"
            except Exception as exc:
                result, summary, error = stage2.CLEANUP_FAILED, step.summary, f"{type(exc).__name__}: {exc}"
            step_records.append(
                {
                    "domain": step.domain,
                    "rank": step.rank,
                    "seq": step.seq,
                    "token": step.token,
                    "acceptance": step.acceptance,
                    "summary": summary,
                    "result": result,
                    "error": error,
                }
            )

        residue: tuple[str, ...] | None = None
        residue_error = ""
        if probe is not None:
            try:
                residue = tuple(str(item) for item in probe())
            except Exception as exc:
                residue_error = f"{type(exc).__name__}: {exc}"

        canary = "not-checked"
        if check is not None:
            try:
                canary = "intact" if check() else "moved"
            except Exception as exc:
                canary = f"unproven — {type(exc).__name__}: {exc}"

        results = [record["result"] for record in step_records]
        if residue is not None or residue_error:
            results.append(stage2.CLEANUP_FAILED if (residue or residue_error) else stage2.CLEANUP_OBSERVED)
        if canary != "not-checked":
            results.append(stage2.CLEANUP_FAILED if canary != "intact" else stage2.CLEANUP_OBSERVED)
        verdict = cleanup_verdict(results)

        finished = self._stamp()
        payload = {
            "schema": "show-sell-scenario-cleanup/1",
            "data_id": self._data_id,
            "lane_id": self._lane_id,
            "run_id": self._parsed.run_id,
            "scenario_id": self._parsed.scenario_id,
            "attempt_id": self._parsed.attempt_id,
            "started_at": started,
            "finished_at": finished,
            "scenario_error": scenario_error,
            "steps": step_records,
            "residue": list(residue) if residue is not None else None,
            "residue_error": residue_error,
            "canary": canary,
            "verdict": verdict,
        }
        record_path, record_error = self._write_record(payload)

        self.outcome = CleanupOutcome(
            data_id=self._data_id,
            lane_id=self._lane_id,
            run_id=self._parsed.run_id,
            scenario_id=self._parsed.scenario_id,
            attempt_id=self._parsed.attempt_id,
            started_at=started,
            finished_at=finished,
            scenario_error=scenario_error,
            steps=tuple(step_records),
            residue=residue,
            residue_error=residue_error,
            canary=canary,
            verdict=verdict,
            record_path=record_path,
            record_error=record_error,
        )
        return self.outcome

    def assert_clean(self, outcome: CleanupOutcome | None = None, *, strict: bool | None = None) -> None:
        """Raise ``StageTwoCleanupError`` unless this run's rows are all observed.

        The receipt is part of the verdict: a ``cleanup-record.json`` that could
        not be written (``record_error``) leaves the run without the evidence an
        audit reads, so it fails here even when every row reads observed.
        """
        target = outcome if outcome is not None else self.outcome
        if target is None:
            raise ScenarioCleanupError("nothing has been cleaned yet; call run() first")
        if target.record_error:
            raise stage2.StageTwoCleanupError(f"the cleanup receipt could not be written: {target.record_error}")
        stage2.assert_cleanup_clean(target.rows, strict=strict)

    def __enter__(self) -> ScenarioCleanup:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> bool:
        # `finally` semantics: the cleanup runs whether the body returned or raised,
        # the receipt names the scenario error when there was one, and the body's
        # exception is never swallowed by the cleanup.
        text = "" if exc_type is None else f"{exc_type.__name__}: {exc_val}"
        self.run(scenario_error=text)
        return False
