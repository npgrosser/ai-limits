#!/usr/bin/env python3
"""Read subscription limits via the installed CLIs without starting a model turn."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
from argparse import Namespace
from datetime import datetime, timezone

COMMANDS = {
    "claude": (
        "--safe-mode",
        "--print",
        "--no-session-persistence",
        "--verbose",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--strict-mcp-config",
        "--tools",
        "",
    ),
    "agy": ("usage", "--json"),
    "codex": ("app-server",),
}
AGY_WINDOWS = {"5h": 300, "weekly": 10080}
UTC = timezone.utc
TIMEOUT = 15
ERRORS = {
    "timeout": "Zeitlimit erreicht",
    "invalid_response": "Unerwartete CLI-Antwort",
    "query_failed": "Abfrage fehlgeschlagen – CLI-Version und Anmeldung prüfen",
    "unavailable": "Keine Abo-Limits verfügbar",
}


def _time(text: str) -> datetime:
    """Parse ISO 8601 with Z or long fractions; fromisoformat needs 3.11 for both."""
    text = re.sub(r"[Zz]$", "+00:00", text)
    text = re.sub(r"\.(\d+)", lambda match: "." + match[1][:6].ljust(6, "0"), text)
    return datetime.fromisoformat(text)


def _limit(name: str, minutes: int | None, used: float, reset: datetime | None) -> dict:
    if not 0 <= used <= 100:
        raise ValueError("Invalid usage percentage")
    return {
        "name": name,
        "window_minutes": minutes,
        "used_percent": used,
        "remaining_percent": round(100 - used, 6),
        "resets_at": reset.astimezone(UTC).isoformat() if reset else None,
    }


def _claude(usage: dict, status: dict) -> dict:
    rate_limits = usage["rate_limits"] or {}
    windows = {
        key: (
            window.get("utilization_precise"),
            window.get("utilization"),
            window.get("resets_at"),
        )
        for key, window in rate_limits.items()
        if isinstance(window, dict) and key.startswith(("five_hour", "seven_day"))
    }
    # Newer CLIs report some model limits, such as Fable's, only in this list.
    for entry in rate_limits.get("limits") or []:
        if entry.get("group") == "weekly" and entry.get("scope_key"):
            windows.setdefault(
                f"seven_day_{entry['scope_key']}",
                (
                    entry.get("percent_precise"),
                    entry.get("percent"),
                    entry.get("resets_at"),
                ),
            )
    limits = []
    for key, (precise, rounded, reset) in windows.items():
        used = rounded if precise is None else precise
        if used is None:
            continue
        minutes = 300 if key.startswith("five_hour") else 10080
        resets_at = _time(reset) if reset else None
        limits.append(_limit(key, minutes, used, resets_at))
    # Only auth status names the tier, such as max_20x; get_usage just says max.
    plan = status.get("planTier") or usage.get("subscription_type")
    return {"plan": plan, "limits": limits}


def _agy(output: dict, show_all: bool) -> dict:
    limits = []
    for group in output["command"]["data"]["groups"]:
        for bucket in group["buckets"]:
            # The third-party group (Claude and GPT) holds only small included quotas.
            if bucket.get("id", "").startswith("3p-") and not show_all:
                continue
            reset = bucket.get("reset_time")
            limits.append(
                _limit(
                    f"{group['name']}.{bucket['window']}",
                    AGY_WINDOWS.get(bucket["window"]),
                    round(100 - bucket["remaining_fraction"] * 100, 1),
                    _time(reset) if reset else None,
                )
            )
    return {"plan": None, "limits": limits}


def _codex(result: dict) -> dict:
    default = result.get("rateLimits") or {}
    buckets = result.get("rateLimitsByLimitId") or {"codex": default}
    plan = default.get("planType")
    limits = []
    for key, bucket in buckets.items():
        plan = plan or bucket.get("planType")
        for field in ("primary", "secondary"):
            window = bucket.get(field)
            if not window:
                continue
            reset = window.get("resetsAt")
            resets_at = datetime.fromtimestamp(reset, UTC) if reset else None
            limits.append(
                _limit(
                    f"{key}.{field}",
                    window.get("windowDurationMins"),
                    window["usedPercent"],
                    resets_at,
                )
            )
    return {"plan": plan, "limits": limits}


async def _request(process: asyncio.subprocess.Process, message: dict) -> dict:
    """Wait for the matching reply, ignoring unrelated notifications."""
    assert process.stdin and process.stdout
    process.stdin.write((json.dumps(message) + "\n").encode())
    await process.stdin.drain()
    while line := await process.stdout.readline():
        event = json.loads(line)
        if "id" in message and event.get("id") == message["id"]:
            if "error" in event:
                raise ValueError("Codex rejected the request")
            return event["result"]
        if event.get("type") == "control_response":
            response = event["response"]
            if response["request_id"] == message.get("request_id"):
                if response.get("subtype") == "error":
                    raise ValueError("Claude rejected the request")
                return response["response"]
    raise ValueError("No matching response")


async def _output(env: dict, *command: str) -> str:
    """Run a short helper command; a failure yields an empty string."""
    process = await asyncio.create_subprocess_exec(
        *command,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return "" if process.returncode else output.decode()


async def _read(
    name: str, process: asyncio.subprocess.Process, env: dict, options: Namespace
) -> dict | None:
    if name == "agy":
        output, error = await process.communicate()
        if b"no quota summary is available" in (error + output).lower():
            return None
        if process.returncode or not output.strip():
            raise ValueError("No quota response")
        report = _agy(json.loads(output), options.all)
        if options.account:
            # agy prints its sign-in only as text and reports no organization.
            status = await _output(env, name, "login", "--status")
            email = re.search(r"Signed in as (\S+)", status)
            report["account"] = {
                "email": email[1].rstrip(".") if email else None,
                "org": None,
            }
        return report

    if name == "claude":
        usage = await _request(
            process,
            {
                "type": "control_request",
                "request_id": "limits",
                "request": {"subtype": "get_usage"},
            },
        )
        try:
            status = json.loads(await _output(env, name, "auth", "status", "--json"))
        except ValueError:
            status = {}
        report = _claude(usage, status)
        if options.account:
            report["account"] = {
                "email": status.get("email"),
                "org": status.get("orgName"),
            }
        return report

    client = {"name": "ai-limits", "version": "1.0"}
    await _request(
        process,
        {
            "id": 1,
            "method": "initialize",
            "params": {"clientInfo": client},
        },
    )
    assert process.stdin
    process.stdin.write(b'{"method":"initialized"}\n')
    result = await _request(process, {"id": 2, "method": "account/rateLimits/read"})
    report = _codex(result)
    if options.account:
        try:
            info = await _request(
                process, {"id": 3, "method": "account/read", "params": {}}
            )
            info = info.get("account") or {}
        except ValueError:
            info = {}
        report["account"] = {
            "email": info.get("email"),
            "org": info.get("workspaceName"),
        }
    return report


async def _query(name: str, options: Namespace) -> dict | None:
    env = os.environ.copy()
    if name == "claude":
        env.update(
            DISABLE_AUTOUPDATER="1", DISABLE_TELEMETRY="1", DISABLE_ERROR_REPORTING="1"
        )
    process = await asyncio.create_subprocess_exec(
        name,
        *COMMANDS[name],
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE if name == "agy" else asyncio.subprocess.DEVNULL,
        limit=2**20,
    )
    try:
        return await asyncio.wait_for(_read(name, process, env, options), TIMEOUT)
    finally:
        if process.returncode is None:
            assert process.stdin
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), 1)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()


async def collect(options: Namespace) -> dict[str, dict]:
    """Query installed CLIs concurrently, isolating errors by provider."""
    names = [name for name in COMMANDS if shutil.which(name)]
    results = await asyncio.gather(
        *(_query(name, options) for name in names), return_exceptions=True
    )
    reports = {}
    for name, result in zip(names, results):
        if result is None:
            continue
        if isinstance(result, asyncio.TimeoutError):
            result = {"error": "timeout"}
        elif isinstance(result, (KeyError, TypeError, json.JSONDecodeError)):
            result = {"error": "invalid_response"}
        elif isinstance(result, BaseException):
            result = {"error": "query_failed"}
        elif not result["limits"]:
            result["error"] = "unavailable"
        reports[name] = result
    return reports


def _duration(minutes: int | None) -> str:
    if not minutes:
        return ""
    if minutes % 1440 == 0:
        return "1 Tag" if minutes == 1440 else f"{minutes // 1440} Tage"
    if minutes % 60 == 0:
        return f"{minutes // 60} Std."
    return f"{minutes} Min."


def _label(limit: dict) -> str:
    name = limit["name"]
    label = _duration(limit["window_minutes"])
    if name.startswith(("five_hour", "seven_day")):
        suffix = name.split("_", 2)[2:]
        if suffix:
            label += " " + suffix[0].replace("_", " ").title()
    elif not name.startswith("codex.") or not label:
        label = f"{name.rsplit('.', 1)[0]} {label}" if label else name
    return label


def _row(label: str, limit: dict, width: int) -> str:
    free = f"{limit['remaining_percent']:g}".replace(".", ",")
    used = f"{limit['used_percent']:g}".replace(".", ",")
    line = f"  {label:<{width}} {free:>5} % frei  {used:>5} % genutzt"
    if limit["resets_at"]:
        reset = datetime.fromisoformat(limit["resets_at"]).astimezone()
        line += f"  Reset {reset:%d.%m. %H:%M %Z}"
    return line


def _plan(plan: str) -> str:
    if plan.startswith("self_serve_business_"):
        return f"Business ({plan})"
    return plan[:1].upper() + plan[1:].replace("_", " ")


def _display(reports: dict[str, dict]):
    if not reports:
        print("Keine CLI mit Abo-Kontingent verfügbar.")
    rows = {
        name: [(_label(limit), limit) for limit in report.get("limits", [])]
        for name, report in reports.items()
    }
    # One column width for all CLIs keeps the figures aligned.
    width = max([13] + [len(label) for row in rows.values() for label, _ in row])
    for index, (name, report) in enumerate(reports.items()):
        plan = report.get("plan")
        print(
            ("\n" if index else "")
            + name.capitalize()
            + (f" · {_plan(plan)}" if plan else "")
        )
        if account := report.get("account"):
            print(f"  {'Konto':<{width}} {account['email'] or 'unbekannt'}")
            if account["org"]:
                print(f"  {'Organisation':<{width}} {account['org']}")
        if "error" in report:
            print("  " + ERRORS[report["error"]])
        for label, limit in rows[name]:
            print(_row(label, limit, width))


def main() -> int:
    """Print the report and signal missing or incomplete results to the shell."""
    parser = argparse.ArgumentParser(
        prog="ai-limits", description="Zeigt die Abo-Limits von Claude, agy und Codex."
    )
    parser.add_argument(
        "--json", action="store_true", help="Strukturierte Ausgabe als JSON"
    )
    parser.add_argument(
        "-a",
        "--account",
        action="store_true",
        help="Angemeldetes Konto (E-Mail, Organisation) je CLI anzeigen",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Auch die kleinen Claude- und GPT-Kontingente von agy anzeigen",
    )
    args = parser.parse_args()
    reports = asyncio.run(collect(args))
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        _display(reports)
    return int(not reports or any("error" in report for report in reports.values()))


if __name__ == "__main__":
    raise SystemExit(main())
