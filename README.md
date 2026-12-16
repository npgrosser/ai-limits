# ai-limits

`ai-limits` zeigt den Tarif, den verbrauchten und freien Anteil sowie die nächste Rücksetzung je Abo-Zeitfenster. `ai-limits --account` (kurz `-a`) zeigt zusätzlich E-Mail und Organisation des angemeldeten Kontos je CLI. `ai-limits --json` liefert die Werte für Skripte. Das Terminal zeigt die lokale Zeitzone, JSON verwendet UTC.

Das Skript braucht Python ab 3.8 und sucht `claude`, `agy` und `codex` im `PATH`. Es fragt die installierten CLIs parallel ab. Die Anmeldung und die Verbindung zum Anbieter übernimmt die jeweilige CLI. Das Skript liest keine Anmeldedateien, sendet keine Modellprompts und ruft keine Anbieter-API direkt auf.

| CLI | Abfrage | Umfang |
|---|---|---|
| Claude Code | `get_usage` über `claude --print` mit Stream-JSON, Tarifstufe und Konto über `claude auth status --json` | Fünf-Stunden- und Wochenfenster einschließlich modellspezifischer Wochenlimits wie Fable (`seven_day_fable`) |
| Codex | `account/rateLimits/read` und für `--account` `account/read` über `codex app-server` | Primäre und sekundäre Zeitfenster je Kontingent |
| agy | `agy usage --json`, für `--account` `agy login --status` | Wochen- und Fünf-Stunden-Fenster je Modellgruppe von agy, etwa „Gemini Models“. Die kleinen mitgelieferten Kontingente der Gruppe „Claude and GPT models“ erscheinen nur mit `--all`. Meldet agy, dass keine Übersicht verfügbar ist, entfällt der Eintrag. |

Der Tarif steht immer neben dem CLI-Namen, so weit die CLI ihn aufschlüsselt. Claude meldet die Stufe wie `max_20x` nur über `claude auth status`; schlägt das fehl, bleibt es bei `max`. agy meldet keinen Tarif und keine Organisation, Codex eine Organisation nur für Workspaces. Guthaben und verbrauchsabhängige Kosten werden nicht berechnet.

## Installation

`ai_limits.py` ist eine einzelne Datei und nutzt nur die Standardbibliothek von Python. Zum Installieren genügt es, sie als `ai-limits` in ein Verzeichnis im `PATH` zu laden, etwa `~/.local/bin`:

```sh
mkdir -p "$HOME/.local/bin"
curl -fsSL https://raw.githubusercontent.com/npgrosser/ai-limits/main/ai_limits.py -o "$HOME/.local/bin/ai-limits"
chmod +x "$HOME/.local/bin/ai-limits"
ai-limits
```

Aus einem Klon des Repositorys geht es auch mit `cp ai_limits.py "$HOME/.local/bin/ai-limits"`. Ein Link statt der Kopie übernimmt Änderungen im Repository sofort: `ln -s "$PWD/ai_limits.py" "$HOME/.local/bin/ai-limits"`.

## JSON und Rückgabewert

Jede verfügbare CLI hat einen eigenen Eintrag unter ihrem Befehlsnamen. `plan` enthält die originale Tarifkennung oder `null`. Jedes Element von `limits` enthält `name`, `window_minutes`, `used_percent`, `remaining_percent` und `resets_at` (ISO 8601). Ein unbekannter Zeitraum oder Reset ist `null`. Bei agy heißen die Limits `<Gruppe>.<Fenster>`, etwa `Gemini Models.weekly`. Mit `--account` enthält jeder Eintrag `account` mit `email` und `org`, jeweils auch `null`.

Fehler betreffen nur die jeweilige CLI. Das Feld `error` enthält `timeout` (15 Sekunden), `query_failed`, `invalid_response` oder `unavailable`. Bei einem Fehler oder ganz ohne Ergebnis ist der Rückgabewert 1, sonst 0. Fehlende CLIs und agy ohne Kontingentübersicht werden übersprungen. Ohne Einträge ist die JSON-Ausgabe `{}`.

Die Offline-Tests laufen mit `python3 -m unittest`. Sie verwenden Ersatzprogramme in einem isolierten Suchpfad. Mit uv lässt sich die Mindestversion prüfen: `uv run --no-project --python 3.8 python -m unittest`.
