"""Audit locked runtime dependencies and fail on high/critical advisories.

Runs pip-audit against the frozen runtime export from uv.lock, then looks up
each advisory's severity through the OSV API. Moderate/low findings are
reported without failing; unreachable advisory data fails loudly.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
EXCEPTIONS_FILE = ROOT / "audit-exceptions.toml"
OSV_URL = "https://api.osv.dev/v1/vulns/"
BLOCKING_SEVERITIES = {"HIGH", "CRITICAL"}
KNOWN_SEVERITIES = {"CRITICAL", "HIGH", "MODERATE", "MEDIUM", "LOW"}


def load_exceptions() -> dict[str, dict[str, str]]:
    """Load accepted advisory exceptions keyed by vulnerability id."""
    if not EXCEPTIONS_FILE.exists():
        return {}
    data = tomllib.loads(EXCEPTIONS_FILE.read_text())
    exceptions: dict[str, dict[str, str]] = {}
    for entry in data.get("vuln", []):
        missing = {"id", "owner", "reason", "review_date"} - entry.keys()
        if missing:
            raise SystemExit(f"audit exception missing fields {sorted(missing)}: {entry}")
        exceptions[str(entry["id"])] = {
            "owner": str(entry["owner"]),
            "reason": str(entry["reason"]),
            "review_date": str(entry["review_date"]),
        }
    return exceptions


def export_runtime_requirements() -> str:
    """Export locked runtime requirements from uv.lock."""
    result = subprocess.run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--no-emit-project",
            "--no-hashes",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print("uv export failed; the lockfile may be out of date.", file=sys.stderr)
        print(result.stderr.strip(), file=sys.stderr)
        raise SystemExit(2)
    return result.stdout


def run_pip_audit(requirements: str) -> list[dict[str, Any]]:
    """Run pip-audit on exported requirements and return reported dependencies."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt") as handle:
        handle.write(requirements)
        handle.flush()
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip_audit",
                "--requirement",
                handle.name,
                "--format=json",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        print("pip-audit did not return JSON; advisory data may be unreachable.", file=sys.stderr)
        print((result.stderr or result.stdout).strip(), file=sys.stderr)
        raise SystemExit(2) from None
    if result.returncode not in (0, 1):
        print("pip-audit failed to complete.", file=sys.stderr)
        print(result.stderr.strip(), file=sys.stderr)
        raise SystemExit(2)
    return list(report.get("dependencies", []))


def fetch_severity(vuln: dict[str, Any]) -> str:
    """Resolve an advisory's severity through OSV, failing closed as UNKNOWN."""
    ids = [str(vuln.get("id", ""))]
    ids.extend(str(alias) for alias in vuln.get("aliases", []))
    ids = [identifier for identifier in ids if identifier]
    for identifier in ids:
        try:
            with urllib.request.urlopen(OSV_URL + identifier, timeout=20) as response:
                record = json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                continue
            raise SystemExit(f"OSV lookup failed for {identifier}: HTTP {error.code}") from error
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise SystemExit(f"OSV advisory database unreachable: {error}") from error
        for key in ("database_specific", "ecosystem_specific"):
            severity = record.get(key, {}).get("severity")
            if isinstance(severity, str) and severity.upper() in KNOWN_SEVERITIES:
                return severity.upper()
    # Fail closed when severity cannot be established.
    return "UNKNOWN"


def main() -> int:
    """Run the dependency audit and return the process exit code."""
    exceptions = load_exceptions()
    dependencies = run_pip_audit(export_runtime_requirements())
    blocking: list[str] = []
    advisory: list[str] = []
    seen: set[str] = set()

    for dependency in dependencies:
        for vuln in dependency.get("vulns", []):
            vuln_id = str(vuln.get("id", "unknown"))
            if vuln_id in seen:
                continue
            seen.add(vuln_id)
            label = f"{dependency['name']} {dependency['version']} {vuln_id}"
            if vuln_id in exceptions:
                exception = exceptions[vuln_id]
                print(
                    f"ACCEPTED {label} (owner: {exception['owner']}, "
                    f"review: {exception['review_date']})"
                )
                continue
            severity = fetch_severity(vuln)
            if severity in BLOCKING_SEVERITIES or severity == "UNKNOWN":
                blocking.append(f"{severity} {label}")
            else:
                advisory.append(f"{severity} {label}")

    for line in advisory:
        print(f"ADVISORY {line}")
    for line in blocking:
        print(f"BLOCKING {line}", file=sys.stderr)

    if blocking:
        print(
            f"{len(blocking)} blocking vulnerability finding(s); "
            "fix, upgrade, or record an exception in audit-exceptions.toml.",
            file=sys.stderr,
        )
        return 1
    print(f"No high/critical vulnerabilities in {len(dependencies)} runtime dependencies.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
