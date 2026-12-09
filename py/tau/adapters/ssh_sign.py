"""SSH-signed PR author and review receipts (D-095)."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import cast

RECEIPT_NAMESPACE = "tau-receipt"
_MIN_SIGNER_TOKENS = 3
_JSON_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)
_SSH_SIG_RE = re.compile(
    r"(-----BEGIN SSH SIGNATURE-----.*?-----END SSH SIGNATURE-----)",
    re.DOTALL,
)


def canonical_payload(data: dict[str, str]) -> bytes:
    """Deterministic compact JSON bytes with sorted keys."""
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_payload(payload: bytes, key_path: Path, *, namespace: str = RECEIPT_NAMESPACE) -> str:
    """Sign canonical bytes with `ssh-keygen -Y sign` and return the armored SSH signature."""
    result = subprocess.run(
        ["ssh-keygen", "-Y", "sign", "-f", str(key_path), "-n", namespace],
        input=payload,
        capture_output=True,
        check=True,
    )
    return result.stdout.decode("utf-8").strip()


def verify_payload(
    payload: bytes,
    signature: str,
    *,
    principal: str,
    allowed_signers: Path,
    namespace: str = RECEIPT_NAMESPACE,
) -> bool:
    """Verify an armored SSH signature against `allowed_signers` for `principal`."""
    if (
        not principal
        or not allowed_signers.is_file()
        or not principal_keys(allowed_signers, principal)
    ):
        return False
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".sig") as sig_file:
        sig_file.write(signature.strip() + "\n")
        sig_file.flush()
        result = subprocess.run(
            [
                "ssh-keygen",
                "-Y",
                "verify",
                "-f",
                str(allowed_signers),
                "-I",
                principal,
                "-n",
                namespace,
                "-s",
                sig_file.name,
            ],
            input=payload,
            capture_output=True,
            check=False,
        )
    return result.returncode == 0


def principal_keys(allowed_signers: Path, principal: str) -> set[str]:
    """Return normalized `<key-type> <base64>` keys for an exact principal match."""
    if not principal or not allowed_signers.is_file():
        return set()
    keys: set[str] = set()
    for raw_line in allowed_signers.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < _MIN_SIGNER_TOKENS:
            continue
        principals = [p.strip() for p in parts[0].split(",")]
        if principal in principals:
            key_idx = next((i for i, tok in enumerate(parts[1:], 1) if tok.startswith("ssh-")), -1)
            if key_idx > 0 and key_idx + 1 < len(parts):
                keys.add(f"{parts[key_idx]} {parts[key_idx + 1]}")
    return keys


def format_review_receipt(
    *, reviewer: str, head_sha: str, verdict: str, at: str, key_path: Path
) -> str:
    """Format a signed `## Review Receipt` PR comment."""
    data = {"reviewer": reviewer, "head_sha": head_sha, "verdict": verdict, "at": at}
    payload = canonical_payload(data)
    sig = sign_payload(payload, key_path)
    return (
        "## Review Receipt\n"
        f"- Reviewed SHA: `{head_sha}`\n"
        f"- Reviewer: {reviewer}\n"
        f"- Verdict: {verdict}\n\n"
        f"```json\n{payload.decode('utf-8')}\n```\n\n"
        f"```\n{sig}\n```"
    )


def format_author_receipt(*, author: str, head_sha: str, key_path: Path) -> str:
    """Format a signed `## Author Receipt` PR comment."""
    data = {"author": author, "head_sha": head_sha}
    payload = canonical_payload(data)
    sig = sign_payload(payload, key_path)
    return (
        "## Author Receipt\n"
        f"- Author: {author}\n"
        f"- SHA: `{head_sha}`\n\n"
        f"```json\n{payload.decode('utf-8')}\n```\n\n"
        f"```\n{sig}\n```"
    )


def _str_dict(raw: str) -> dict[str, str] | None:
    try:
        parsed: object = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    items = cast(dict[object, object], parsed).items()
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in items):
        return None
    return {str(k): str(v) for k, v in items}


def extract_signed_block(text: str) -> tuple[dict[str, str], str] | None:
    """Extract a single JSON object and armored SSH signature from a PR comment."""
    json_matches = _JSON_BLOCK_RE.findall(text)
    sig_matches = _SSH_SIG_RE.findall(text)
    if len(json_matches) != 1 or len(sig_matches) != 1:
        return None
    data = _str_dict(str(json_matches[0]))
    return None if data is None else (data, str(sig_matches[0]))
