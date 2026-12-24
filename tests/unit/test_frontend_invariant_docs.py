from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _read(relative_path: str) -> str:
    return (REPO_ROOT / relative_path).read_text(encoding="utf-8")


def test_payment_method_choice_security_invariants_documented() -> None:
    source = _read("frontend/src/components/public/PaymentMethodChoice.tsx")
    assert "tainted-canvas" in source
    assert "getImageData" in source
    assert "/o/<campaignId>/<token>" in source
    assert "Referer" in source
    assert "noreferrer" in source

    adr = _read("docs/adr/0004-edge-security-cloudfront-free-tier-and-waf.md")
    for needle in (
        "frontend/src/components/public/PaymentMethodChoice.tsx",
        'crossOrigin="anonymous"',
        "tainted canvas",
        "getImageData",
        'referrerPolicy="no-referrer"',
        "Referrer-Policy: strict-origin-when-cross-origin",
        "/o/<campaignId>/<token>",
        'rel="noopener noreferrer"',
    ):
        assert needle in adr, f"ADR-0004 missing {needle!r}"


def test_passkey_mfa_workaround_invariants_documented() -> None:
    source = _read("frontend/src/lib/passkeyMfa.ts")
    assert "aws-amplify 6.x" in source
    assert "WebAuthnMfaSettings" in source
    assert "SetUserMFAPreference" in source
    assert "fetch" in source
    assert "WebAuthn-only" in source
    assert "re-send enabled methods" in source

    adr = _read("docs/adr/0005-cognito-auth-mfa-passkeys-and-listusers-filtering.md")
    for needle in (
        "frontend/src/lib/passkeyMfa.ts",
        "SetUserMFAPreference",
        "`fetch`",
        "aws-amplify",
        "WebAuthnMfaSettings",
        "fetchMFAPreference()",
        "WebAuthn MFA requires enabling an additional MFA setting.",
    ):
        assert needle in adr, f"ADR-0005 missing {needle!r}"
