# ai-limits

`ai-limits` shows the plan, the used and remaining share, and the next reset for each subscription window of Claude Code, Codex and agy. `ai-limits --account` (short `-a`) also shows the email and organization of the signed-in account per CLI. `ai-limits --json` prints the values for scripts. The terminal shows local time, JSON uses UTC.

```
$ ai-limits
Claude · Max 20x
  7 days                 54.4% left   45.6% used  resets Dec 17 08:00 CET
  7 days Fable           13.8% left   86.2% used  resets Dec 17 08:00 CET

Agy
  Gemini Models 7 days   92.5% left    7.5% used  resets Dec 22 11:17 CET
  Gemini Models 5 hours    97% left      3% used  resets Dec 16 14:12 CET

Codex · Plus
  7 days                   79% left     21% used  resets Dec 22 00:45 CET
```

The script needs Python 3.8 or later and looks for `claude`, `agy` and `codex` on the `PATH`. It queries the installed CLIs in parallel. Each CLI handles sign-in and the connection to its provider. The script reads no credential files, sends no model prompts and calls no provider API directly.

| CLI | Query | Coverage |
|---|---|---|
| Claude Code | `get_usage` through `claude --print` with stream JSON; plan tier and account through `claude auth status --json` | Five-hour and weekly windows, including model-specific weekly limits such as Fable (`seven_day_fable`) |
| Codex | `account/rateLimits/read`, and `account/read` for `--account`, through `codex app-server` | Primary and secondary windows per quota |
| agy | `agy usage --json`; `agy login --status` for `--account` | Weekly and five-hour windows per agy model group, such as "Gemini Models". The small included quotas of the "Claude and GPT models" group appear only with `--all`. If agy reports that no quota summary is available, the entry is left out. |

The plan appears next to the CLI name as far as the CLI breaks it down. Claude reports the tier, such as `max_20x`, only through `claude auth status`; if that fails, it stays at `max`. agy reports no plan and no organization, Codex an organization only for workspaces. Credits and usage-based costs are not calculated.

## Installation

`ai_limits.py` is a single file that uses only the Python standard library. To install it, download it as `ai-limits` into a directory on your `PATH`, such as `~/.local/bin`:

```sh
mkdir -p "$HOME/.local/bin"
curl -fsSL https://raw.githubusercontent.com/npgrosser/ai-limits/main/ai_limits.py -o "$HOME/.local/bin/ai-limits"
chmod +x "$HOME/.local/bin/ai-limits"
ai-limits
```

From a clone of the repository, `cp ai_limits.py "$HOME/.local/bin/ai-limits"` works too. A symlink instead of a copy picks up changes in the repository right away: `ln -s "$PWD/ai_limits.py" "$HOME/.local/bin/ai-limits"`.

## JSON and exit code

Each available CLI has its own entry under its command name. `plan` holds the original plan identifier or `null`. Each item in `limits` holds `name`, `window_minutes`, `used_percent`, `remaining_percent` and `resets_at` (ISO 8601). An unknown window or reset is `null`. For agy, limits are named `<group>.<window>`, such as `Gemini Models.weekly`. With `--account`, each entry holds `account` with `email` and `org`, either of which can be `null`.

Errors affect only the CLI concerned. The `error` field holds `timeout` (15 seconds), `query_failed`, `invalid_response` or `unavailable`. The exit code is 1 on any error or when there is no result at all, otherwise 0. Missing CLIs and agy without a quota summary are skipped. Without entries, the JSON output is `{}`.

## Tests

The offline tests run with `python3 -m unittest`. They use stand-in programs on an isolated search path. To check the minimum Python version with uv: `uv run --no-project --python 3.8 python -m unittest`.

## License

MIT, see [LICENSE](LICENSE).
