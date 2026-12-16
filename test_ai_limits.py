"""Offline checks with stand-in CLIs on a private PATH."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent

ROOT = Path(__file__).resolve().parent

CLAUDE_USAGE = """
import json, sys
assert '--print' in sys.argv and '--no-session-persistence' in sys.argv
msg = json.loads(input())
assert msg['type'] == 'control_request' and msg['request'] == {'subtype':'get_usage'}
usage = {'subscription_type':'max', 'rate_limits':{
    'five_hour': None,
    'seven_day': {'utilization': 63, 'utilization_precise': 62.6,
                  'resets_at': '2026-01-03T11:00:00+01:00'},
    'seven_day_extra': {'resets_at': None},
    'seven_day_opus': {'utilization': 5, 'resets_at': None},
    'extra_usage': {'used_credits': 10},
    'limits': [
        {'kind': 'weekly_all', 'group': 'weekly', 'percent': 63, 'scope': None},
        {'kind': 'weekly_scoped', 'group': 'weekly', 'percent': 82,
         'percent_precise': 81.4, 'resets_at': '2026-01-03T11:00:00+01:00',
         'scope': {'model': {'display_name': 'Fable'}}, 'scope_key': 'fable'},
        {'kind': 'weekly_scoped', 'group': 'weekly', 'percent': 99,
         'scope': {'model': {'display_name': 'Opus'}}, 'scope_key': 'opus'},
    ],
}}
print(json.dumps({'type':'control_response', 'response':{
    'request_id':msg['request_id'], 'response':usage}}))
"""

CLAUDE = (
    """
import json, sys
if sys.argv[1:] == ['auth', 'status', '--json']:
    print(json.dumps({'loggedIn': True, 'email': 'a@example.org',
                      'orgName': 'Example Org', 'subscriptionType': 'max',
                      'planTier': 'max_20x'}))
    sys.exit()
"""
    + CLAUDE_USAGE
)

CODEX = """
import json, sys
assert sys.argv[1:] == ['app-server']
init = json.loads(input())
assert init['method'] == 'initialize'
print(json.dumps({'id':init['id'], 'result':{}}), flush=True)
assert json.loads(input())['method'] == 'initialized'
read = json.loads(input())
assert read['method'] == 'account/rateLimits/read'
print('{"method":"notification"}')
bucket = {'primary':{'windowDurationMins':300,'usedPercent':0},
          'secondary':{'windowDurationMins':10080,'usedPercent':100, 'resetsAt':60},
          'planType':'plus', 'individualLimit':{'remainingPercent':25}}
print(json.dumps({'id':read['id'], 'result':{
    'rateLimits':bucket, 'rateLimitsByLimitId':{'codex':bucket}}}), flush=True)
try:
    account = json.loads(input())
except EOFError:
    sys.exit()
assert account['method'] == 'account/read'
print(json.dumps({'id':account['id'], 'result':{'account':{
    'type':'chatgpt', 'email':'c@example.org', 'planType':'plus',
    'workspaceName':'Example Workspace'}, 'requiresOpenaiAuth':True}}))
"""

AGY = """
import json, sys
if sys.argv[1:] == ['login', '--status']:
    print('Signed in as g@example.org (Google OAuth).')
    sys.exit()
assert sys.argv[1:] == ['usage', '--json']
groups = [
    {'name': 'Gemini Models', 'buckets': [
        {'id': 'gemini-weekly', 'window': 'weekly',
         'remaining_fraction': 0.9322624, 'reset_time': '2026-01-03T10:00:00Z'},
        {'id': 'gemini-5h', 'window': '5h', 'remaining_fraction': 1}]},
    {'name': 'Claude and GPT models', 'buckets': [
        {'id': '3p-weekly', 'window': 'weekly', 'remaining_fraction': 1}]},
]
print(json.dumps({'status': 'SUCCESS', 'response': 'Gemini Models\\t93%',
                  'command': {'name': 'usage', 'data': {'groups': groups}}}))
"""


class TestLimits(unittest.TestCase):
    def _run(self, *args: str, **clis: str) -> subprocess.CompletedProcess[str]:
        with TemporaryDirectory(dir=ROOT) as folder:
            for name, body in clis.items():
                path = Path(folder, name)
                path.write_text(f"#!{sys.executable}\n" + dedent(body))
                path.chmod(0o700)
            return subprocess.run(
                [sys.executable, str(ROOT / "ai_limits.py"), *args],
                env={"PATH": folder, "TZ": "UTC", "PYTHONUTF8": "1"},
                check=False,
                text=True,
                capture_output=True,
                timeout=5,
            )

    def test_claude_skips_metadata_without_usage_and_agy_without_quota(self):
        result = self._run(
            "--json",
            claude=CLAUDE,
            agy="""
                import sys
                assert sys.argv[1:] == ['usage', '--json']
                sys.exit('Error: no quota summary is available for this account')
            """,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "claude": {
                    "plan": "max_20x",
                    "limits": [
                        {
                            "name": "seven_day",
                            "window_minutes": 10080,
                            "used_percent": 62.6,
                            "remaining_percent": 37.4,
                            "resets_at": "2026-01-03T10:00:00+00:00",
                        },
                        {
                            "name": "seven_day_opus",
                            "window_minutes": 10080,
                            "used_percent": 5,
                            "remaining_percent": 95,
                            "resets_at": None,
                        },
                        {
                            "name": "seven_day_fable",
                            "window_minutes": 10080,
                            "used_percent": 81.4,
                            "remaining_percent": 18.6,
                            "resets_at": "2026-01-03T10:00:00+00:00",
                        },
                    ],
                }
            },
        )

    def test_claude_shows_fable_and_falls_back_to_usage_plan(self):
        result = self._run(claude=CLAUDE_USAGE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Claude · Max\n"), result.stdout)
        self.assertRegex(result.stdout, r"7 Tage Fable\s+18,6 % frei\s+81,4 % genutzt")
        self.assertEqual(result.stdout.count("% frei"), 3)

    def test_agy_groups_become_aligned_rows_without_third_party_quotas(self):
        result = self._run(claude=CLAUDE, agy=AGY)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(
            result.stdout.endswith(
                "\nAgy\n"
                "  Gemini Models 7 Tage  93,2 % frei    6,8 % genutzt"
                "  Reset 03.01. 10:00 UTC\n"
                "  Gemini Models 5 Std.   100 % frei      0 % genutzt\n"
            ),
            result.stdout,
        )
        self.assertIn("  7 Tage Fable          18,6 % frei", result.stdout)
        self.assertNotIn("\t", result.stdout)

    def test_all_adds_agy_third_party_quotas(self):
        result = self._run("--all", claude=CLAUDE, agy=AGY)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "  Gemini Models 5 Std.           100 % frei      0 % genutzt\n"
            "  Claude and GPT models 7 Tage   100 % frei      0 % genutzt\n",
            result.stdout,
        )
        self.assertIn("  7 Tage Fable                  18,6 % frei", result.stdout)

    def test_account_shows_email_and_org_only_on_request(self):
        result = self._run("--account", claude=CLAUDE, agy=AGY, codex=CODEX)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(
            result.stdout,
            r"Claude · Max 20x\n  Konto\s+a@example\.org\n  Organisation\s+Example Org\n",
        )
        self.assertRegex(result.stdout, r"Agy\n  Konto\s+g@example\.org\n  Gemini")
        self.assertRegex(
            result.stdout,
            r"Codex · Plus\n  Konto\s+c@example\.org\n"
            r"  Organisation\s+Example Workspace\n",
        )
        data = json.loads(self._run("--json", "-a", codex=CODEX).stdout)
        self.assertEqual(
            data["codex"]["account"],
            {"email": "c@example.org", "org": "Example Workspace"},
        )
        plain = self._run(claude=CLAUDE, agy=AGY, codex=CODEX).stdout
        self.assertNotIn("@", plain)

    def test_codex_shows_each_window_once_and_ignores_credits(self):
        result = self._run(codex=CODEX)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Codex · Plus", result.stdout)
        self.assertEqual(result.stdout.count("% frei"), 2)
        self.assertRegex(result.stdout, r"5 Std\.\s+100 % frei")
        self.assertRegex(result.stdout, r"7 Tage\s+0 % frei\s+100 % genutzt")
        self.assertIn("01.01. 00:01 UTC", result.stdout)

    def test_error_preserves_other_results_and_keeps_stderr_private(self):
        result = self._run(
            "--json",
            agy=AGY,
            codex="import sys; sys.exit('diagnostic')",
        )
        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)
        self.assertEqual(data["codex"], {"error": "query_failed"})
        self.assertEqual(data["agy"]["plan"], None)
        self.assertEqual(
            data["agy"]["limits"][0],
            {
                "name": "Gemini Models.weekly",
                "window_minutes": 10080,
                "used_percent": 6.8,
                "remaining_percent": 93.2,
                "resets_at": "2026-01-03T10:00:00+00:00",
            },
        )
        self.assertEqual(result.stderr, "")

    def test_no_cli_still_returns_valid_json(self):
        result = self._run("--json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout), {})
