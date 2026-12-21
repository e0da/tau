"""Crypto-agile AST policy enforcement over `py/tau/` (e0da/tau#674).

Forbids deprecated or weak cryptographic primitives across production Python code:
- `hashlib.md5` (unconditionally banned unless explicitly exempted)
- `hashlib.sha1` without literal `usedforsecurity=False`
- `hmac.new` / `hmac.digest` / `hmac.HMAC` with MD5 or SHA-1
- `hashlib.pbkdf2_hmac` / `hashlib.file_digest` with MD5 or SHA-1
- `getattr(hashlib, "md5" | "sha1")` and unguarded `hashlib.md5` / `hashlib.sha1` references
- `MD5`, `SHA1`, `DES`, `DES3`, `TripleDES`, `RC4`, `ARC4`, `ECB`, `MODE_ECB`, `PKCS1v15`

Any temporary exception must be registered in `AUDITED_CRYPTO_EXEMPTIONS` with
a structured reason and justification; stale exemptions fail CI.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

import pytest

PY_ROOT = Path(__file__).resolve().parents[1]
TAU_SRC = PY_ROOT / "tau"

VALID_EXEMPTION_REASONS = frozenset(
    {
        "structural_inapplicability",
        "external_platform_mandate",
        "intentional_tradeoff",
        "staged_migration",
        "analyzer_false_positive",
    }
)

BANNED_CRYPTO_SYMBOLS = frozenset(
    {
        "MD5",
        "SHA1",
        "DES",
        "DES3",
        "TripleDES",
        "RC4",
        "ARC4",
        "ECB",
        "MODE_ECB",
        "PKCS1v15",
    }
)

WEAK_HASH_ALGORITHMS = frozenset({"md5", "sha1"})
HMAC_CALL_ATTRS = frozenset({"new", "digest", "HMAC"})


@dataclass(frozen=True)
class CryptoExemption:
    """Explicit audited exemption for a banned cryptographic primitive."""

    path: str
    primitive: str
    reason: str
    justification: str
    tracking_issue: str = ""


@dataclass(frozen=True)
class CryptoViolation:
    """A detected use of a banned cryptographic primitive."""

    path: str
    lineno: int
    primitive: str
    detail: str

    def format(self) -> str:
        return f"{self.path}:{self.lineno}: banned primitive {self.primitive} ({self.detail})"


@dataclass
class _ImportContext:
    """Resolved module aliases and direct symbol imports for one file."""

    hashlib_aliases: set[str] = field(default_factory=lambda: {"hashlib"})
    hmac_aliases: set[str] = field(default_factory=lambda: {"hmac"})
    md5_names: set[str] = field(default_factory=set)
    sha1_names: set[str] = field(default_factory=set)
    hashlib_new_names: set[str] = field(default_factory=set)
    pbkdf2_names: set[str] = field(default_factory=set)
    file_digest_names: set[str] = field(default_factory=set)
    hmac_call_names: set[str] = field(default_factory=set)


# Audited exemptions for `py/tau/`. Keep empty unless a platform mandate or
# staged migration strictly requires an exception.
AUDITED_CRYPTO_EXEMPTIONS: tuple[CryptoExemption, ...] = ()


def _normalize_alg(raw: str) -> str:
    return raw.lower().replace("-", "").replace("_", "")


def _has_usedforsecurity_false(call: ast.Call) -> bool:
    """Return True iff the call passes literal `usedforsecurity=False`."""
    return any(
        kw.arg == "usedforsecurity"
        and isinstance(kw.value, ast.Constant)
        and kw.value.value is False
        for kw in call.keywords
    )


def _extract_arg(call: ast.Call, pos: int, kw_names: set[str]) -> ast.expr | None:
    """Return keyword argument matching `kw_names` or positional argument at `pos`."""
    for kw in call.keywords:
        if kw.arg in kw_names:
            return kw.value
    if len(call.args) > pos:
        return call.args[pos]
    return None


def _weak_hash_expr(expr: ast.expr | None, ctx: _ImportContext) -> str | None:
    """Resolve an AST expression to `'md5'` or `'sha1'` if it names a weak hash."""
    result: str | None = None
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        norm = _normalize_alg(expr.value)
        result = norm if norm in WEAK_HASH_ALGORITHMS else None
    elif (
        isinstance(expr, ast.Attribute)
        and isinstance(expr.value, ast.Name)
        and expr.value.id in ctx.hashlib_aliases
        and expr.attr in WEAK_HASH_ALGORITHMS
    ):
        result = expr.attr
    elif isinstance(expr, ast.Name):
        if expr.id in ctx.md5_names:
            result = "md5"
        elif expr.id in ctx.sha1_names:
            result = "sha1"
    return result


def _record_import(node: ast.Import, ctx: _ImportContext) -> None:
    targets = {"hashlib": ctx.hashlib_aliases, "hmac": ctx.hmac_aliases}
    for alias in node.names:
        if alias.name in targets:
            targets[alias.name].add(alias.asname or alias.name)


def _record_import_from(
    node: ast.ImportFrom,
    rel_path: str,
    ctx: _ImportContext,
    violations: list[CryptoViolation],
) -> None:
    mod = node.module or ""
    hashlib_targets = {
        "md5": ctx.md5_names,
        "sha1": ctx.sha1_names,
        "new": ctx.hashlib_new_names,
        "pbkdf2_hmac": ctx.pbkdf2_names,
        "file_digest": ctx.file_digest_names,
    }
    for alias in node.names:
        local = alias.asname or alias.name
        if mod == "hashlib" and alias.name in hashlib_targets:
            hashlib_targets[alias.name].add(local)
        elif mod == "hmac" and alias.name in HMAC_CALL_ATTRS:
            ctx.hmac_call_names.add(local)
        if alias.name in BANNED_CRYPTO_SYMBOLS:
            violations.append(
                CryptoViolation(
                    path=rel_path,
                    lineno=node.lineno,
                    primitive=alias.name,
                    detail=f"imported from {mod or '<relative>'}",
                )
            )


def _collect_imports(
    tree: ast.Module,
    rel_path: str,
) -> tuple[_ImportContext, list[CryptoViolation]]:
    ctx = _ImportContext()
    violations: list[CryptoViolation] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _record_import(node, ctx)
        elif isinstance(node, ast.ImportFrom):
            _record_import_from(node, rel_path, ctx, violations)
    return ctx, violations


def _check_hashlib_new_call(
    node: ast.Call,
    rel_path: str,
    ctx: _ImportContext,
) -> CryptoViolation | None:
    alg = _weak_hash_expr(_extract_arg(node, 0, {"name"}), ctx)
    if alg == "md5":
        return CryptoViolation(
            path=rel_path,
            lineno=node.lineno,
            primitive="hashlib.md5",
            detail='hashlib.new("md5") is banned',
        )
    if alg == "sha1" and not _has_usedforsecurity_false(node):
        return CryptoViolation(
            path=rel_path,
            lineno=node.lineno,
            primitive="hashlib.sha1",
            detail='hashlib.new("sha1") requires usedforsecurity=False',
        )
    return None


def _check_weak_digest_call(
    node: ast.Call,
    pos: int,
    kw_names: set[str],
    label: str,
    rel_path: str,
    ctx: _ImportContext,
) -> CryptoViolation | None:
    weak = _weak_hash_expr(_extract_arg(node, pos, kw_names), ctx)
    if weak is None:
        return None
    return CryptoViolation(
        path=rel_path,
        lineno=node.lineno,
        primitive=f"hashlib.{weak}",
        detail=f"{label} with weak digest {weak!r} is banned",
    )


def _check_hashlib_attr(
    node: ast.Call,
    attr: str,
    rel_path: str,
    ctx: _ImportContext,
) -> CryptoViolation | None:
    violation: CryptoViolation | None = None
    if attr == "md5":
        violation = CryptoViolation(
            path=rel_path,
            lineno=node.lineno,
            primitive="hashlib.md5",
            detail="MD5 is banned by crypto-agile policy",
        )
    elif attr == "sha1" and not _has_usedforsecurity_false(node):
        violation = CryptoViolation(
            path=rel_path,
            lineno=node.lineno,
            primitive="hashlib.sha1",
            detail="SHA-1 requires literal usedforsecurity=False",
        )
    elif attr == "new":
        violation = _check_hashlib_new_call(node, rel_path, ctx)
    elif attr == "pbkdf2_hmac":
        violation = _check_weak_digest_call(node, 0, {"hash_name"}, "pbkdf2_hmac", rel_path, ctx)
    elif attr == "file_digest":
        violation = _check_weak_digest_call(node, 1, {"digest"}, "file_digest", rel_path, ctx)
    return violation


def _check_attr_call(
    node: ast.Call,
    func: ast.Attribute,
    rel_path: str,
    ctx: _ImportContext,
) -> CryptoViolation | None:
    if not isinstance(func.value, ast.Name):
        return None
    if func.value.id in ctx.hashlib_aliases:
        return _check_hashlib_attr(node, func.attr, rel_path, ctx)
    if func.value.id in ctx.hmac_aliases and func.attr in HMAC_CALL_ATTRS:
        return _check_weak_digest_call(
            node, 2, {"digestmod", "digest"}, f"hmac.{func.attr}", rel_path, ctx
        )
    return None


def _check_getattr_call(
    node: ast.Call,
    rel_path: str,
    ctx: _ImportContext,
) -> CryptoViolation | None:
    if len(node.args) < 2:
        return None
    obj, attr_arg = node.args[0], node.args[1]
    if not (isinstance(obj, ast.Name) and obj.id in ctx.hashlib_aliases):
        return None
    weak = _weak_hash_expr(attr_arg, ctx)
    if weak is None:
        return None
    return CryptoViolation(
        path=rel_path,
        lineno=node.lineno,
        primitive=f"hashlib.{weak}",
        detail=f"getattr(hashlib, {weak!r}) is banned",
    )


def _check_name_call(
    node: ast.Call,
    func: ast.Name,
    rel_path: str,
    ctx: _ImportContext,
) -> CryptoViolation | None:
    violation: CryptoViolation | None = None
    if func.id == "getattr":
        violation = _check_getattr_call(node, rel_path, ctx)
    elif func.id in ctx.md5_names:
        violation = CryptoViolation(
            path=rel_path,
            lineno=node.lineno,
            primitive="hashlib.md5",
            detail="imported hashlib.md5 is banned",
        )
    elif func.id in ctx.sha1_names and not _has_usedforsecurity_false(node):
        violation = CryptoViolation(
            path=rel_path,
            lineno=node.lineno,
            primitive="hashlib.sha1",
            detail="imported hashlib.sha1 requires usedforsecurity=False",
        )
    elif func.id in ctx.hashlib_new_names:
        violation = _check_hashlib_new_call(node, rel_path, ctx)
    elif func.id in ctx.pbkdf2_names:
        violation = _check_weak_digest_call(node, 0, {"hash_name"}, "pbkdf2_hmac", rel_path, ctx)
    elif func.id in ctx.file_digest_names:
        violation = _check_weak_digest_call(node, 1, {"digest"}, "file_digest", rel_path, ctx)
    elif func.id in ctx.hmac_call_names:
        violation = _check_weak_digest_call(node, 2, {"digestmod", "digest"}, "hmac", rel_path, ctx)
    return violation


def _check_symbol_reference(
    node: ast.AST,
    rel_path: str,
    ctx: _ImportContext,
    called_funcs: set[ast.AST],
) -> CryptoViolation | None:
    if isinstance(node, ast.Attribute):
        if node.attr in BANNED_CRYPTO_SYMBOLS:
            return CryptoViolation(
                path=rel_path,
                lineno=node.lineno,
                primitive=node.attr,
                detail=f"attribute reference .{node.attr} is banned",
            )
        if (
            node not in called_funcs
            and isinstance(node.value, ast.Name)
            and node.value.id in ctx.hashlib_aliases
            and node.attr in WEAK_HASH_ALGORITHMS
        ):
            return CryptoViolation(
                path=rel_path,
                lineno=node.lineno,
                primitive=f"hashlib.{node.attr}",
                detail=f"bare hashlib.{node.attr} reference is banned",
            )
    if (
        isinstance(node, ast.Name)
        and isinstance(node.ctx, ast.Load)
        and node.id in BANNED_CRYPTO_SYMBOLS
    ):
        return CryptoViolation(
            path=rel_path,
            lineno=node.lineno,
            primitive=node.id,
            detail=f"symbol reference {node.id} is banned",
        )
    return None


def scan_source_for_banned_crypto(source: str, rel_path: str) -> list[CryptoViolation]:
    """Scan a Python module's AST for banned cryptographic primitives."""
    tree = ast.parse(source, filename=rel_path)
    ctx, violations = _collect_imports(tree, rel_path)
    called_funcs: set[ast.AST] = {
        node.func for node in ast.walk(tree) if isinstance(node, ast.Call)
    }

    for node in ast.walk(tree):
        found: CryptoViolation | None = None
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                found = _check_attr_call(node, node.func, rel_path, ctx)
            elif isinstance(node.func, ast.Name):
                found = _check_name_call(node, node.func, rel_path, ctx)
        else:
            found = _check_symbol_reference(node, rel_path, ctx, called_funcs)
        if found is not None:
            violations.append(found)

    return violations


def filter_exempted_violations(
    violations: list[CryptoViolation],
    exemptions: tuple[CryptoExemption, ...],
) -> tuple[list[CryptoViolation], list[CryptoExemption]]:
    """Separate unexempted violations and detect stale exemptions."""
    exemption_keys = {(e.path, e.primitive): e for e in exemptions}
    matched_keys: set[tuple[str, str]] = set()
    unexempted: list[CryptoViolation] = []

    for violation in violations:
        key = (violation.path, violation.primitive)
        if key in exemption_keys:
            matched_keys.add(key)
        else:
            unexempted.append(violation)

    stale = [e for k, e in exemption_keys.items() if k not in matched_keys]
    return unexempted, stale


def scan_tau_tree() -> list[CryptoViolation]:
    """Scan all Python files under `py/tau/`."""
    all_violations: list[CryptoViolation] = []
    for path in sorted(TAU_SRC.rglob("*.py")):
        rel_path = path.relative_to(PY_ROOT).as_posix()
        all_violations.extend(scan_source_for_banned_crypto(path.read_text(), rel_path))
    return all_violations


def test_py_tau_has_no_banned_crypto_primitives() -> None:
    violations = scan_tau_tree()
    unexempted, stale = filter_exempted_violations(violations, AUDITED_CRYPTO_EXEMPTIONS)
    assert not unexempted, "\n".join(v.format() for v in unexempted)
    assert not stale, f"Stale audited crypto exemptions must be removed: {stale}"


def test_audited_crypto_exemptions_metadata_is_valid() -> None:
    seen_keys: set[tuple[str, str]] = set()
    for ex in AUDITED_CRYPTO_EXEMPTIONS:
        key = (ex.path, ex.primitive)
        assert key not in seen_keys, f"duplicate audited crypto exemption: {key}"
        seen_keys.add(key)
        assert ex.path.startswith("tau/"), f"exemption path must be under tau/: {ex.path}"
        assert ex.primitive, "exemption primitive must be non-empty"
        assert ex.reason in VALID_EXEMPTION_REASONS, f"invalid reason: {ex.reason}"
        assert ex.justification.strip(), "exemption justification must be non-empty"
        if ex.reason == "staged_migration":
            assert ex.tracking_issue.strip(), "staged_migration requires tracking_issue"


@pytest.mark.parametrize(
    ("source", "expected_primitive"),
    [
        ("import hashlib\nhashlib.md5(b'data')\n", "hashlib.md5"),
        ("import hashlib\nhashlib.md5(b'data', usedforsecurity=False)\n", "hashlib.md5"),
        ("import hashlib as h\nh.md5(b'data')\n", "hashlib.md5"),
        ("from hashlib import md5\nmd5(b'data')\n", "hashlib.md5"),
        ("import hashlib\nhashlib.new('md5', b'data')\n", "hashlib.md5"),
        ("import hashlib\nhashlib.new(name='MD5', data=b'data')\n", "hashlib.md5"),
        ("import hashlib\nhashlib.sha1(b'data')\n", "hashlib.sha1"),
        ("import hashlib\nhashlib.sha1(b'data', usedforsecurity=True)\n", "hashlib.sha1"),
        ("from hashlib import sha1\nsha1(b'data')\n", "hashlib.sha1"),
        ("import hashlib\nhashlib.new('sha1', b'data')\n", "hashlib.sha1"),
        ("import hashlib\nhashlib.new('sha_1', b'data')\n", "hashlib.sha1"),
        ("import hashlib\nhashlib.pbkdf2_hmac('sha1', b'p', b's', 1000)\n", "hashlib.sha1"),
        ("from hashlib import pbkdf2_hmac\npbkdf2_hmac('md5', b'p', b's', 1000)\n", "hashlib.md5"),
        ("import hashlib\nhashlib.file_digest(f, 'sha1')\n", "hashlib.sha1"),
        ("from hashlib import file_digest, md5\nfile_digest(f, md5)\n", "hashlib.md5"),
        ("import hmac\nhmac.new(b'k', b'm', digestmod='sha1')\n", "hashlib.sha1"),
        ("import hmac\nhmac.HMAC(b'k', b'm', digestmod='md5')\n", "hashlib.md5"),
        ("from hmac import new\nfrom hashlib import md5\nnew(b'k', b'm', md5)\n", "hashlib.md5"),
        ("from hmac import digest\ndigest(b'k', b'm', 'sha_1')\n", "hashlib.sha1"),
        (
            "from hmac import HMAC\nfrom hashlib import sha1\nHMAC(b'k', b'm', sha1)\n",
            "hashlib.sha1",
        ),
        ("import hmac, hashlib\nhmac.new(b'k', b'm', hashlib.md5)\n", "hashlib.md5"),
        ("import hashlib\nfn = getattr(hashlib, 'md5')\n", "hashlib.md5"),
        ("import hashlib\nfn = getattr(hashlib, 'sha1')\n", "hashlib.sha1"),
        ("import hashlib\nfn = hashlib.md5\n", "hashlib.md5"),
        ("import hashlib\nfn = hashlib.sha1\n", "hashlib.sha1"),
        ("from cryptography.hazmat.primitives import hashes\nh = hashes.MD5()\n", "MD5"),
        ("from cryptography.hazmat.primitives import hashes\nh = hashes.SHA1()\n", "SHA1"),
        ("from Crypto.Cipher import DES\n", "DES"),
        (
            "from cryptography.hazmat.primitives.ciphers import algorithms\n"
            "a = algorithms.TripleDES(k)\n",
            "TripleDES",
        ),
        (
            "from cryptography.hazmat.primitives.ciphers import algorithms\n"
            "a = algorithms.ARC4(k)\n",
            "ARC4",
        ),
        ("cipher = RC4(key)\n", "RC4"),
        ("from cryptography.hazmat.primitives.ciphers import modes\nm = modes.ECB()\n", "ECB"),
        ("m = AES.MODE_ECB\n", "MODE_ECB"),
        (
            "from cryptography.hazmat.primitives.asymmetric import padding\n"
            "p = padding.PKCS1v15()\n",
            "PKCS1v15",
        ),
    ],
)
def test_banned_crypto_primitives_are_flagged(source: str, expected_primitive: str) -> None:
    violations = scan_source_for_banned_crypto(source, "tau/example.py")
    assert any(v.primitive == expected_primitive for v in violations), (
        f"expected {expected_primitive} in {violations}"
    )


@pytest.mark.parametrize(
    "source",
    [
        "import hashlib\nhashlib.sha256(b'data')\n",
        "import hashlib\nhashlib.sha384(b'data')\n",
        "import hashlib\nhashlib.sha512(b'data')\n",
        "import hashlib\nhashlib.blake2b(b'data')\n",
        "import hashlib\nhashlib.sha1(b'git-blob', usedforsecurity=False)\n",
        "from hashlib import sha1\nsha1(b'git-blob', usedforsecurity=False)\n",
        "import hashlib\nhashlib.new('sha1', b'git-blob', usedforsecurity=False)\n",
        "import hashlib\nhashlib.pbkdf2_hmac('sha256', b'p', b's', 100000)\n",
        "import hashlib\nhashlib.file_digest(f, 'sha256')\n",
        "import hmac, hashlib\nhmac.new(b'k', b'm', hashlib.sha256)\n",
        "from hmac import HMAC\nHMAC(b'k', b'm', 'sha256')\n",
        "query = 'orderBy: {field: UPDATED_AT, direction: DESC}'\n",
    ],
)
def test_approved_crypto_primitives_pass(source: str) -> None:
    violations = scan_source_for_banned_crypto(source, "tau/example.py")
    assert not violations, f"unexpected violations: {violations}"


def test_audited_exemption_allows_matching_violation_and_rejects_others() -> None:
    source = "import hashlib\nhashlib.md5(b'legacy-etag')\n"
    violations = scan_source_for_banned_crypto(source, "tau/adapters/legacy.py")
    assert len(violations) == 1

    matching_exemption = (
        CryptoExemption(
            path="tau/adapters/legacy.py",
            primitive="hashlib.md5",
            reason="external_platform_mandate",
            justification="External object store ETag protocol mandates MD5 checksum.",
        ),
    )
    unexempted, stale = filter_exempted_violations(violations, matching_exemption)
    assert not unexempted
    assert not stale

    mismatched_exemption = (
        CryptoExemption(
            path="tau/adapters/other.py",
            primitive="hashlib.md5",
            reason="external_platform_mandate",
            justification="Different file.",
        ),
    )
    unexempted2, stale2 = filter_exempted_violations(violations, mismatched_exemption)
    assert len(unexempted2) == 1
    assert len(stale2) == 1
