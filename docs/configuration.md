# Configuration Guide

Every Playbook deployment runs from a single YAML file. Start by copying `config/config.sample.yaml`, then enable sports, pattern sets, and integrations one section at a time. This guide mirrors the dataclasses under `src/playbook/config.py`.

## 1. Global Settings

| Field | Description | Default |
|-------|-------------|---------|
| `source_dir` | Root directory containing downloads to normalize. | `/data/source` |
| `destination_dir` | Library root where organized folders/files are created. | `/data/destination` |
| `cache_dir` | Metadata cache directory (`metadata/<hash>.json`). Safe to delete to force refetch. | `/data/cache` |
| `dry_run` | When `true`, logs intent but skips filesystem writes. | `false` |
| `link_mode` | Default link behavior: `hardlink`, `copy`, or `symlink`. | `hardlink` |
| `use_default_sports` | Auto-enable all built-in sports. Set `false` to only use explicitly defined sports. | `true` |
| `disabled_sports` | List of sport base IDs to exclude from defaults (e.g., `[formula_e, moto2]`). The id of a [season Playbook found itself](#new-seasons), such as `ufc_2027`, works too. | `[]` |
| `file_watcher.enabled` | Keeps Playbook running and reacts to filesystem events. | `false` |
| `file_watcher.paths` | Directories to observe; defaults to `source_dir` when empty. | `[]` |
| `file_watcher.include` / `ignore` | Glob filters to allow/skip events (e.g., ignore `*.part`). | `[]` / `["*.part","*.tmp"]` |
| `file_watcher.debounce_seconds` | Minimum seconds between watcher-triggered runs. | `5` |
| `file_watcher.reconcile_interval` | Forces a full scan every _N_ seconds even if no events arrive. | `900` |
| `destination.*` | Default templates for root folder, season folder, and filename. | See sample |

### Default Sports

When `use_default_sports: true` (the default), Playbook automatically enables these sports:

| Category | Sports |
|----------|--------|
| **Motorsport** | Formula 1, Formula E, IndyCar, MotoGP, Moto2, Moto3, World Superbike, World Supersport, World Sportbike, Isle of Man TT |
| **Combat Sports** | UFC |
| **North American** | NFL, NBA, NHL |
| **Football (Soccer)** | Premier League, UEFA Champions League |
| **Figure Skating** | ISU Figure Skating |
| **Snooker** | Every tournament on TVSportsDB |

To disable specific sports:

```yaml
settings:
  disabled_sports:
    - formula_e      # Disable Formula E
    - moto2          # Disable Moto2
    - moto3          # Disable Moto3
```

To disable all defaults and only use your explicit sports:

```yaml
settings:
  use_default_sports: false

sports:
  - id: formula1
    # ... your custom config
```

### Notifications & Autoscan

Define Discord/Slack/webhook/email/autoscan targets under `notifications.targets`. Entries can override mention mappings defined globally:

```yaml
notifications:
  mentions:
    premier_league: "<@&123456789012345678>"
    formula1: "<@&222333444555666777>"
    default: "@everyone"
  targets:
    - type: discord
      webhook_env: DISCORD_WEBHOOK_URL
      # webhook_url: ${DISCORD_WEBHOOK_URL}  # Optional inline expansion if your config templating supports it.
      mentions:
        formula1: "<@&999>"
    - type: autoscan
      url: http://autoscan:3030
      trigger: manual
      rewrite:
        - from: ${DESTINATION_DIR:-/data/destination}
          to: /mnt/unionfs/Media
```

Set `webhook_env` to the name of an environment variable (in your container/host manifest) to keep secrets out of the YAML file. Playbook resolves the value at runtime and skips the target if the variable is absent. If you already template the config file yourself you can keep using `webhook_url` with `${VAR}` syntax; both approaches continue to work.

Autoscan entries mirror the [manual trigger](https://github.com/Cloudbox/autoscan?tab=readme-ov-file#manual). Rewrites translate container paths to Plex-visible mount points. Every successful `new`/`changed` event sends the parent directory of the destination file.

**Supported target types**

- `discord` – rich embeds with optional mention overrides per webhook.
- `slack` – simple JSON payload; add your preferred text template.
- `webhook` – fully templatable JSON for custom receivers.
- `email` – SMTP transport with subject/body templates.
- `autoscan` – immediately ping Autoscan so Plex/Jellyfin rescans the destination directories.

Batching knobs (`notifications.batch_daily`, `notifications.flush_time`) apply to any target that supports rolling updates (Discord embeds today). Use `notifications.mentions` to fan out role/user mentions by sport ID (supports shell-style globs), and override them per target when one destination needs custom pings.

#### Autoscan example

```--8<-- "snippets/notifications-autoscan.md"```

Define multiple `rewrite` map entries when Autoscan lives in another container or when Plex views different mount points.

### File Watcher Settings

The watcher keeps Playbook alive and reacts to filesystem events instead of relying solely on periodic scans:

- `file_watcher.paths` defaults to `source_dir`. List additional absolute or relative paths to watch multiple download roots.
- `include` / `ignore` accept glob syntax. Common ignores: `["*.part", "*.tmp", "*.!qb"]`.
- `debounce_seconds` batches bursts of events into a single processor run. Increase it when downloaders generate rapid file-change storms.
- `reconcile_interval` performs a full scan every _N_ seconds even if the platform drops events.
- Override `WATCH_MODE=true|false` (or use `--watch` / `--no-watch`) to force the CLI into the desired mode regardless of the config.

## 2. TVSportsDB API Configuration

Playbook fetches show/season/episode metadata from TVSportsDB REST API. The defaults work for most users, but you can optionally tune cache and timeout settings under `settings.tvsportsdb`:

```yaml
settings:
  tvsportsdb:
    ttl_hours: 6     # Cache API responses for 6 hours (default: 12)
    timeout: 60      # HTTP request timeout in seconds (default: 30)
```

| Field | Description | Default |
|-------|-------------|---------|
| `ttl_hours` | How long to cache API responses before refreshing | `12` |
| `timeout` | HTTP request timeout in seconds | `30` |

This section is optional—omit it entirely to use defaults.

## 3. Sport Entries

!!! tip "Most users don't need this section"
    All supported sports are enabled by default with correct configurations. Only define sports here if you need to:

    - Override settings for a specific sport (e.g., custom quality profile)
    - Add a custom sport not in the defaults
    - Replace a default sport with different variants/slugs

Each sport links to a show in TVSportsDB via `show_slug` and defines detection filters and pattern packs:

```yaml
- id: formula1_2025
  name: Formula 1 2025
  enabled: true
  show_slug: "formula-1-2025"    # TVSportsDB show slug (REQUIRED)
  source_globs:
    - "Formula.1.*"
  source_extensions:
    - .mkv
    - .mp4
  allow_unmatched: false
  pattern_sets:
    - formula1
  season_overrides:
    Pre-Season Testing:
      season_number: 0
      round: 0
```

Key knobs:

- `show_slug` (required) references the show in TVSportsDB. Find available slugs at the API endpoint or TVSportsDB web interface.
- `enabled` toggles sports without deleting them.
- `source_globs` / `source_extensions` are coarse filters before any regex work happens.
- `link_mode`, `destination.*`, and notification overrides let you specialize behavior per sport.

**Supported file extensions**

By default, Playbook processes files with these extensions: `.mkv`, `.mp4`, `.ts`, `.m4v`, `.avi`. The `.ts` extension supports MPEG Transport Stream files commonly used in TV recordings.

> **Important:** When you set `source_extensions` on a sport, it **replaces** the defaults entirely—it does not merge with them. If you override this field, include all extensions you want to match:
>
> ```yaml
> source_extensions:
>   - .mkv
>   - .mp4
>   - .ts   # Don't forget .ts if you have transport stream files!
>   - .m4v
>   - .avi
> ```
- `team_alias_map` (optional) points to a built-in alias table (e.g., `premier_league`, `nhl`) used by the structured matcher to normalize shorthand like "Man City" or "NJD".
- `pattern_sets` pulls from `src/playbook/pattern_templates.yaml`; you can still inline `file_patterns` for overrides.

**Metadata overrides**

- `season_overrides` lets you force numbers/titles for special events (exhibitions, pre-season testing, etc.). Define these at the sport level.
- `tvsportsdb.ttl_hours` controls how aggressively Playbook refreshes API responses; lower it for rapidly changing leagues.
- `allow_unmatched: true` is useful when onboarding a new sport—you'll still see matches in the log but without warnings.

### Pattern Sets & Reuse

Pattern sets bundle curated regex/alias definitions under `src/playbook/pattern_templates.yaml`. To inspect them:

```bash
rg --context 3 "pattern_sets" src/playbook/pattern_templates.yaml
```

- Reference a bundle via `pattern_sets: ["formula1", "motoGP"]`.
- Layer sport-specific overrides by combining `pattern_sets` with inline `file_patterns`.
- Keep experimental tweaks local until they're stable, then upstream them by editing `pattern_templates.yaml`.

## 4. Pattern Matching

Inline patterns support full regex/group control:

```yaml
file_patterns:
  - regex: "(?i)^Formula\\.1\\.(?P<year>\\d{4})\\.Round(?P<round>\\d{2})\\.(?P<location>[^.]+)\\.(?P<session>[^.]+)"
    description: Canonical multi-session weekend releases
    priority: 10
    season_selector:
      mode: round
      group: round
    episode_selector:
      group: session
    session_aliases:
      Race: ["Race"]
      Sprint: ["Sprint.Race", "Sprint"]
      Qualifying: ["Qualifying", "Quali"]
      Free Practice 1: ["FP1", "Free.Practice.1"]
```

Reference table:

- `regex` must expose the capture groups consumed by selectors/templates.
- `season_selector` supports `round`, `key`, `title`, `sequential`, `date` and `location` modes plus offsets/mappings. `location` finds the round by where it is held: `places` lists, for each place name, words that the title of its round can have. A place with two rounds that year, or a round number that is lower than the round has on TVSportsDB or more than four higher, gives no match. With `location` the session must also be exactly one that the round has.
- `episode_selector` chooses which capture identifies an episode; set `allow_fallback_to_title` when a regex omits the session.
- `session_aliases` augment metadata aliases with release-specific tokens (case-insensitive).
- `priority` resolves collisions when multiple patterns match the same file.

`value_template` lets a selector compose a derived lookup key from multiple capture groups (e.g., `{date_year}-{month:0>2}-{day:0>2}` to normalize `10 11` → `2025-11-10`). The `date` selector mode uses the formatted value to locate the season containing an episode with the same `originally_available` date—perfect for leagues scheduled by calendar days rather than round numbers.

**Testing patterns quickly**

1. Drop real release names into `tests/data/pattern_samples.yaml`.
2. Run `pytest tests/test_pattern_samples.py` to confirm they map to the expected metadata.
3. Use `python -m playbook.cli --config playbook.yaml --dry-run --verbose` with `--clear-processed-cache` to reprocess the same files repeatedly during tuning.

## 5. Destination Templating

Templates receive a rich context assembled from metadata + regex captures:

| Key | Meaning |
|-----|---------|
| `sport_id`, `sport_name` | Sport metadata from the config. |
| `show_title`, `show_slug` | Display title and API slug from TVSportsDB. |
| `season_title`, `season_number`, `season_round`, `season_year` | Season context with overrides applied. |
| `episode_title`, `episode_number`, `episode_summary`, `episode_originally_available` | Episode metadata pulled from the feed. |
| `location`, `session`, `round`, … | Any capture group from the regex. |
| `source_filename`, `extension`, `relative_source` | Safe access to the original file path. |

Set per-sport or per-pattern overrides (`destination.root_template`, `destination.filename_template`) whenever a league needs special formatting.

Tips:

- Append `{suffix}` to preserve any release-group decorations that survived sanitization.
- Use conditionals in templates (Jinja syntax) for optional segments, e.g., `{% if episode_originally_available %}...{% endif %}`.
- The renderer automatically normalizes whitespace and strips forbidden path characters—keep templates readable and let Playbook worry about sanitization.
- Override `destination.season_folder_template` to group rounds (e.g., `{season_round:02} {season_title}` for touring series).

## 6. Variants & Reuse

Reuse a base sport definition across seasons or release groups:

```yaml
- id: indycar
  name: IndyCar
  pattern_sets:
    - indycar
  source_globs:
    - "IndyCar.*"
  variants:
    - year: 2024
      show_slug: "ntt-indycar-series-2024"
    - year: 2025
      show_slug: "ntt-indycar-series-2025"
    - year: 2026
      show_slug: "ntt-indycar-series-2026"
```

Each variant inherits fields from the parent, tweaks whatever is listed inside the variant block, and gets an auto-generated `id`/`name` when not explicitly set. Use variants when only the `show_slug` or alias table changes year-to-year.

### New Seasons

A sport whose seasons are separate shows on TVSportsDB does not need a new variant every year. `season_discovery` tells Playbook how those shows are named, and it uses a new one as soon as it appears:

```yaml
- id: ufc
  name: UFC
  pattern_sets:
    - ufc
  season_discovery:
    show_slug: "ufc-{year}"
  variants:
    - year: 2026
      show_slug: "ufc-2026"
```

| Key | Meaning |
|-----|---------|
| `show_slug` | The name of a season's show. `{year}` is required and becomes the suffix of the sport id (`ufc_2027`). `{previous_year}` and `{next_year}` cover shows that span two years, such as `nhl-{year}-{next_year}`. |
| `pin_year` | Set to `true` if the year in a file name is always `{year}`. The default is `false`. |

Playbook reads the list of shows once per `tvsportsdb.ttl_hours`, however many sports use it. A new season inherits everything from the last variant in the list. The built-in entries for Formula E, UFC, NFL, NBA, NHL, Premier League, Champions League and ISU Figure Skating have `season_discovery`. An entry of your own with the same `id` replaces the built-in one, and then finds new seasons only if you add the key. `season_discovery` cannot be combined with `show_slug_template`.

Playbook does not add a show that any of your sports already uses, or one that you have switched off: with `disabled_sports: [ufc_2027]`, or with an entry that has that `id` or `show_slug` and `enabled: false`.

**Which season gets a file.** The date in the name must fit the date of the event on TVSportsDB, give or take two days. With only a year in the name, the event must have been held that year. With a year and a round, both must fit. Playbook leaves the file unmatched, with the reason in the log, when:

- it fits two seasons equally well
- it has no full date, and another season of the sport could not be loaded
- it has no date or round, and the two teams meet more than once that year
- the same two teams meet twice that day, or the day before and the day after, and the name does not say who is at home (`A at B` or `A @ B` does, `A vs B` does not)

**Which game gets a file.** Both teams in the name must be the teams of the game, for every sport with games between two teams. When they meet several times within a few days, as in a playoff series, the closest date decides. If Playbook knows only one of the two team names, a sport with `season_discovery` also needs the exact date.

### Tournaments

In snooker every tournament is a show of its own on TVSportsDB, with one season per year and one episode per match. `tournaments` tells Playbook how those shows are named, and it uses every one that exists. A new tournament or a new year needs no release and no config change:

```yaml
- id: snooker
  name: Snooker
  pattern_sets:
    - snooker
  tournaments:
    show_slug: "snooker-{tournament}"
  variants:
    - id_suffix: world_championship
      name: Snooker World Championship
      show_slug: "snooker-world-championship"
```

One variant is enough, the others are found and get the settings of the first one. Give an entry of your own the id `snooker`, so that it replaces the built-in one. The pattern set `snooker` works only together with `tournaments`. Each tournament gets its own sport id, such as `snooker_uk_championship`. `disabled_sports: [snooker]` turns the built-in sport off, and `disabled_sports: [snooker_shoot_out]` a single tournament. A tournament that another sport of yours uses is left to that sport. Notification limits and mentions for `snooker` apply to each tournament.

**Which match gets a file.** The name must have the tournament, both players with their full names, the year and the round. The order does not matter, and the players can be separated by `vs`, `v` or `@`. If the round is missing, a date within two days of the match can replace it. If the round, the year and the players agree, a wrong date in the name is ignored. Playbook leaves the file unmatched when:

- TVSportsDB has no match between the two players that year, or has it in another round
- the name has only surnames
- the name has a word that Playbook cannot explain, such as the name of another tournament, `Highlights`, `Day 6` or a number after the resolution
- the file is a session or a part of a match that is one episode on TVSportsDB, or the match has one episode per session and the name does not say which
- the file holds several matches and TVSportsDB has no episode for exactly those matches

**Whole sessions.** In the Shoot Out a file is a whole session. TVSportsDB has an episode for each of them, such as `R1 - Session 3`, `R4 - All Matches` or `Quarter Finals - Semi Finals - Final - All Matches`. A name without players goes there when the year, every round and the session in it fit. Without a round, the date and the session must fit. A date on which other sessions of the tournament were played, a date more than two days off, or a session that is not an episode of its own leaves the file unmatched.

## Validation Workflow

1. Run `python -m playbook.cli validate-config --config /config/playbook.yaml --diff-sample` to catch schema errors early.
2. Add `--show-trace` if you need full Python tracebacks.
3. Commit sample configs to version control and watch the diff returned by the validator to understand exactly what deviated from `config.sample.yaml`.

Ready to operate the organizer? Continue to [Operations & Run Modes](operations.md).
