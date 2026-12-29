## [2.27.0] - 2026-12-29

### Added
- **Snooker.** Every tournament on TVSportsDB is matched, 24 today, and a new tournament or a new year is used as soon as it is there. A file is one match: the tournament, both players, the year and the round in the name must fit. A wrong date is ignored when the rest agrees. Files that hold a part of a match or something Playbook cannot explain stay unmatched. In the Shoot Out, where a file is a whole session, it goes to the episode for that session. A sport of your own can work the same way with the new key `tournaments`.
- **World Sportbike**, the class that replaced World Supersport 300 in 2026. No real release name is known yet, so the names are modelled on those of World Superbike and World Supersport: `WSPB.2026.Round02.Portugal.Race.One...`. The class skips some Superbike weekends and a release may count rounds either way, so the place in the name decides the round. A country with two rounds needs the circuit as well. If you already have an entry of your own for this class, give it the id `world_sportbike`, or add `world_sportbike` to `disabled_sports`. A pattern set of your own that is named `world_sportbike` or `snooker` needs its own `source_globs` in the sport entry.
- `season_selector` has a new mode, `location`, which finds a round by where it is held.

### Changed
- A World Superbike release with `Sportbike` in its name is no longer filed as a World Superbike session.

## [2.26.0] - 2026-12-28

### Added
- **New seasons are found on TVSportsDB.** Playbook reads which shows exist and uses a new season of Formula E, UFC, NFL, NBA, NHL, Premier League, Champions League and ISU Figure Skating as soon as it is there, without a new release or a config change. Formula E 2026-27, UFC 2027 and NHL 2026-27 are the first three. This costs one request per `tvsportsdb.ttl_hours`. Sports in your own config keep their meaning, and can use the same mechanism with the new key `season_discovery`. To leave out a season, add its id to `disabled_sports`, for example `ufc_2027`.

### Changed
- **A file goes to the season it belongs to, or stays unmatched.** The date, the year, the round and the teams in the name must now fit the event on TVSportsDB. When two seasons fit equally well, when the teams meet several times that year and the name has neither date nor round, or the other season could not be loaded, the file is left alone and the log says why. Playbook used to take the first season that matched.
- **An outage at TVSportsDB is quiet.** Playbook goes on with saved data and logs one warning when the outage starts and one line when it ends, instead of errors for every show in every run. A show that does not exist is reported once instead of every hour.
- NBA, NFL, Premier League, Champions League and figure skating no longer depend on tables with the dates of 2025-26. The dates come from TVSportsDB.

### Fixed
- **A game that TVSportsDB does not have could be filed as another one.** One known team and the right day were enough, so `Everton vs Brentford` became `Bournemouth vs Everton`. Both teams must now fit, also for leagues in your own config.
- When the same teams meet again within two days, as in a playoff series, the game with the closest date is chosen. It used to be the first one.
- `NFL.2025.12.A.vs.B` was read as 25 December 2025. The number after the year is now a round. A date without a year right before `1080p` was read as a date in the year 1080.
- `EPL.2026.01.A.vs.B`, `EPL 2026 A vs B 22 08` and `NFL ... Week NN` for the season 2026-27 were filed in 2025-26 or not at all.
- Figure skating: Grand Prix events in Finland never matched, and Grand Prix names without a country were filed under the wrong event.
- NHL teams that meet twice on one day were filed as either game. The home team now decides, when the name has it.
- A TVSportsDB response that asks Playbook to slow down (429) is treated as an outage, with one warning, and never makes it wait longer than 30 seconds at a time.
- `UFC on ESPN 43` could be taken for the 43rd event of a season.

### Security
- **`httpx` is replaced by `httpx2`**, its continuation by Pydantic, which NiceGUI already brought into the image. `httpx` has two known denial of service vulnerabilities (CVE-2026-142228 and CVE-2026-142229) and no fixed release. Playbook also stops reading a TVSportsDB response at 20 MB (the largest real one is under 1 MB) and no longer follows redirects from it, because `httpx2` alone does not prevent a small compressed response from filling the memory.
- `pymdown-extensions` 14.0.1 for the documentation build, for three known denial of service vulnerabilities. The built site is unchanged.

## [2.25.2] - 2026-12-28

### Fixed
- **Files kept their old number when only episode numbers changed on TVSportsDB.** The metadata fingerprint took a shortcut when the show document was unchanged, but that document lists its seasons without their episodes. A renumbering inside a season was therefore never noticed, and Plex showed the file as whatever event had taken over the number. The shortcut now covers every season and episode.
- **Library files whose download is gone now follow their episode too.** A metadata change removes every record of the sport so its files are processed again. For a file whose source had been deleted that lost the record, and the library file stayed on the old number for good. Such records are now kept, and the library file is renamed when the source's name matches another episode number. An existing file is never replaced, and a file that no longer matches stays where it is.

### Security
- **`orjson` is gone from the image.** `orjson` 3.13.0 has four known vulnerabilities, one of them critical, and no fixed release. NiceGUI used it to read every message from the browser, also before login, so `GUI_PASSWORD` did not protect against them. NiceGUI 4.2.0 no longer needs it. It asks for the fork `meteorjson` instead, which has three known vulnerabilities of its own without a fixed release, so that package is left out too and NiceGUI uses Python's own `json`. An installation with `pip install -r requirements.txt` still gets `meteorjson`.
- **NiceGUI 4.2.0** (was 4.0.0) also closes its own GHSA-v8r2-w4jh-4x2g, GHSA-3j25-8769-7hhq and GHSA-78p7-qr38-4v6c, and brings DOMPurify 3.5.1 and Quasar 2.35.3. No code changes were needed: every page, dialog and settings tab gave the same result in headless Chromium under 4.0.0 and 4.2.0, with no console errors or failed requests.
- **The login page could send you to another site.** Opening a link such as `https://playbook.example//evil.example` while logged out made Playbook remember `//evil.example` and go there right after a correct login. Only pages of Playbook itself are remembered now.
- **A file name could lock Playbook up completely.** 29 of the 88 built-in patterns took twice as long for every extra word such as `1080p` in a name, so one download with a long, odd name could stop both the matching and the web interface until Playbook was restarted. NBA, NHL, NFL, Premier League, Champions League, UFC, MotoGP, figure skating and WTA were affected. The patterns now have only one way to read a name. They match the same names as before, and figure skating also accepts `DD+` in a few more places. Patterns in your own config can still have this flaw.
- **Visitors who were not logged in could fill the disk.** With `GUI_PASSWORD` set, every request without a session saved a small file with the address, whatever its length. The address is now carried by the login link instead.
- Updated because the locked version had a known vulnerability, or for `markdown-it-py` and `pygments` a denial of service fix that never got an advisory: `starlette` 1.11.2, `python-multipart` 0.0.36, `urllib3` 2.8.1, `PyYAML` 6.0.5, `docutils` 0.23.2, `httpx2` and `httpcore2` 2.18.2, `markdown2` 2.5.6, `markdown-it-py` 4.4.0, `pygments` 2.21.1 and `python-dotenv` 1.2.5. Development tools: `filelock` 4.7.0, `virtualenv` 21.19.0, `platformdirs` 4.14.8, `python-discovery` 1.9.9 and `mkdocs-material` 9.8.3.
- The copy of `pip` that Python keeps in `ensurepip`, with an old `setuptools` inside, no longer ships in the image.
- CI: `github/codeql-action` 4.39.7, `softprops/action-gh-release` 3.0.6 and Trivy 0.77.0, all for known vulnerabilities. The Trivy steps no longer use `actions/cache`, whose version there bundles a vulnerable `fast-xml-parser`.

### Changed
- The security check now audits the lock files exactly as written, development tools included. It used to resolve `requirements.txt` to the newest versions, which says nothing about what the image installs, and it stopped at the first failing file. The scan of 2.25.2 therefore reported `orjson` but never reached the vulnerable `docutils` and `filelock` in the lock files.
- The lock files are installed with `--no-deps`, because NiceGUI asks for a package that is left out of them. `scripts/generate_lockfiles.sh` takes extra `pip-compile` arguments, for example `--upgrade-package docutils`.
- CI also runs the tests with the locked versions that the image ships, next to the newest ones `pyproject.toml` allows.
- `.trivyignore` and `.trivyignore.yaml` are removed. They were written for an older base image and no longer matched anything in the current one. `docs/security.md` now describes what the checks do: a known vulnerability in a locked Python package blocks the build, findings in the base image are reported.

### Known issues
- `httpx` 0.28.1 has two known denial of service vulnerabilities (CVE-2026-142228, high, and CVE-2026-142229, medium) and no fixed release. Playbook uses it only for `api.tvsportsdb.com`, so the attacker would have to control that service.
- `docutils`, `anyio` and `markdown2` (CVE-2026-118694) each have advisories without a fixed release, and so do some JavaScript libraries bundled with NiceGUI. None of them can be reached through Playbook.
- `pymdown-extensions` 13.1, used only to build the documentation, has three known denial of service vulnerabilities. The fix is in 14.0, a new major version.
- The Debian 13 base image has 53 findings rated high in Trivy, none with a fixed package. None was found to be reachable through Playbook.

## [2.25.1] - 2026-12-05

### Fixed
- **MotoGP releases from MWR's higher-quality beta were filed onto the wrong episode.** Names such as `MotoGP.2026.Round22.Spain.Valencia.Sprint.MOTOGPTV.WEB-DL.1080p.H264.English-MWR` carry a `MOTOGPTV` source tag after the session. It stayed in the session capture, and because session truncation only drops leading words, plain `Sprint` was never tried. With no session resolved, the round-number fallback read `Round22` as episode 22. Every session of a weekend, the race included, then landed on whatever sat at episode 22 (on TVSportsDB, a soft-deleted Sprint). `MOTOGPTV` is now excluded from the MotoGP DNU and MWR session captures and treated as a noise token like `F1TV`, and those files resolve to their own session.
- The round-number episode fallback no longer runs when the round already chose the season and that season holds more than one session. The round then says nothing about which session a file is, so the fallback could only mis-file it. Such a file is now reported as unmatched instead.
- Soft-deleted seasons and episodes served by the TVSportsDB API are no longer matched against. A tombstone keeps its title, so a superseded duplicate could win a match over the live row. The TVSportsDB response cache keys gain a layout version, so seasons cached before this change, which lack the deleted flag, are fetched again rather than kept alive by `304 Not Modified`.

## [2.25.0] - 2026-11-20

### Fixed
- Partial dates such as `16.11`, where the year comes from elsewhere in the filename, are now parsed with that year in place. `strptime` without a year assumes 1900, a common year, so a 29 February date never parsed. Python 3.15 goes further and rejects a day of month without a year outright (deprecated since 3.13), which would have stopped every partial-date pattern, such as Figure Skating Grand Prix releases, from resolving.
- A cached TVSportsDB entry can no longer stay fresh for longer than `tvsportsdb.ttl_hours`. Playbook only writes entries with that TTL, so an entry that expires further out was written some other way. It is now treated as expired and revalidated. On a live install, 15 hand-seeded entries for `uefa-champions-league-2026-2027` carried a one-year expiry from 30 August. They held the show at its pre-draw state, with placeholder July dates and empty matchdays, so every 2026-27 Champions League release failed with "season not found". Lowering `ttl_hours` now also takes effect on entries that are already cached.
- The file watcher now reacts to files added to a directory after that directory was moved into `source_dir` from outside it. `watchdog` 7.0.0 put no watch on a directory that arrived by a move, so a file created inside it later raised no event and waited for the next reconcile scan (`reconcile_interval`, 15 minutes by default). `watchdog` 7.1.0 fixes this upstream. Reproduced with Playbook itself: on the 2.24.0 lock file such a file was not linked within 45 seconds, and on the new one it was linked after 4.

### Changed
- CI runs the test suite on Python 3.12 and 3.14 instead of only 3.12. 3.12 is the lowest version `requires-python` allows, and 3.14 is what the Docker image runs.
- A `DeprecationWarning` raised from Playbook's own code now fails the tests. CPython deprecates behaviour a release or two before removing it, and that warning is the only notice: the partial-date bug above warned on 3.13 and 3.14 before it broke on 3.15. With this filter, the old code fails 20 tests on 3.14.
- **The GUI now runs on NiceGUI 4.0** (was 3.18.0) (#273). 4.0 removes the APIs deprecated during 3.x and updates the bundled front-end libraries, including Quasar 2.18.5 to 2.35.2. Playbook used none of the removed APIs and needed no code changes. Nothing in the test suite renders a page, so this was checked by loading every page in headless Chromium under NiceGUI 3.18, 3.19 and 4.0: the dashboard including a real "Run Now", the sports list and a sport's detail page, unmatched files, logs, all eight settings tabs, and the login flow with `GUI_PASSWORD` set. No page logged a browser console error or a failed request on any version, 3.19 raised no deprecation warnings, and the 4.0 screenshots match 3.18 apart from timestamps and paths. A shorter pass against the built image, a real run plus each top-level page, was clean as well.
- Dependency updates: `python-dateutil` 4.0.0 (#266), `watchdog` 7.1.0, `kubernetes` 37.0.3, `pydantic` 2.14.4 (#272), plus transitive updates in the lock files including `fastapi` 0.165.0, `pydantic-core` 2.50.5, `anyio` 4.16.0 and `python-multipart` 0.0.34. `pip-audit` finds no known vulnerabilities in any requirements or lock file.
  - `watchdog` 7.1.0 fixes inotify bugs in the recursive watch the file watcher puts on `source_dir`. Besides the moved-in directory case under Fixed above, watches are reconciled after an inotify queue overflow, and copying or extracting a directory tree into a watched directory no longer kills the inotify thread with a `KeyError`, which used to stop every observer in the process.
  - `python-dateutil` is not imported by Playbook itself; it is there for the `kubernetes` client, which parses timestamps with `dateutil.parser.parse`. 4.0 only tightens `isoparse`, which that client does not call.
  - NiceGUI 4 makes its own HTTP calls through `httpx2`, so the image gains `httpx2`, `httpcore2` and `truststore`. `six` is gone because `python-dateutil` 4 no longer needs it. Playbook's TVSportsDB client still uses `httpx`, which it declares directly.
- Dev dependencies: `pytest` >=9.2.0 (#264), `ruff` >=0.17.6 (#274, with the pre-commit hook pinned to match), `mkdocs-material` >=9.8.2; CI: `docker/login-action` 4.8.0 (#270), `softprops/action-gh-release` 3.0.4 (#271), `github/codeql-action` 4.39.3 (#269).

### Notes
- **Upgrading:** NiceGUI 4 raises the oldest browsers the GUI supports to Chrome or Edge 121 and Safari 17.2 (was Chrome or Edge 111 and Safari 16.4).

## [2.24.0] - 2026-11-01

### Fixed
- **Premier League fixtures from a new season were silently filed into the previous one.** The `Premier League matchweek releases` pattern read `EPL.2026.08.28.Crystal.Palace.vs.Manchester.City` as year=2026 + matchweek=08 and hardlinked it into Matchweek 8 of the 2025-26 show, picking whichever fixture in that week shared a team. The pattern now carries a negative lookahead so it can no longer swallow a `YYYY.MM.DD` release.
- **Two-legged ties resolved to the wrong leg.** The session-lookup index maps both orderings of a matchup to the same entry, so a lookup hit cannot tell the home leg from the away leg, and `select_episode` returned it without checking the date. On the real library this mis-filed 12 Champions League fixtures - `2026.03.17.Chelsea.vs.PSG` landed on the 2026-03-10 Paris Saint-Germain home leg, and so on. A lookup hit whose date contradicts the filename now re-points to the occurrence the date supports.
- Team names containing letters outside ASCII were truncated before comparison: `TEAM_PATTERN` was `[A-Za-z0-9 .&'/-]`, so "Atlético Madrid" was extracted as "tico Madrid", "Bayern München" as "nchen", and "Beşiktaş vs Porto" not at all. The truncated name then tripped the partial-overlap rejection and scored zero.
- `normalize_token` now folds Latin letters that NFD cannot decompose (ø, đ, ð, ł, ħ, ı, æ, œ, ß, þ). These were deleted outright by the combining-mark strip, so metadata "Bodø/Glimt" normalized to `bodglimt` and never matched a release named "Bodo-Glimt".
- `find_episode_across_seasons` ignored the date and returned whichever season came first, even though league teams meet home and away and players meet again at another tournament. It now skips occurrences the filename's date contradicts.
- `parse_date_from_groups` now also reads `season_year`, which several competition patterns use to name the leading YYYY of a `YYYY.MM.DD` date. Because a date also requires day and month, a genuine season label can never be read as one.
- WTA: `WTA Finals | Riyadh | ...` parsed as level=Finals, tournament=Riyadh, resolved to no season, and then fell through to the first season holding that matchup - filing the Riyadh final under the Australian Open. `level` is now the tour tier only (1000/500/250/125); the dedicated Finals pattern handles the rest.
- Added a pattern for the bare `CL - Home vs Away DD.MM.YYYY` shape, which the structured parser cannot split (it glues the prefix onto the home team as "CL - Qarabag").
- The Champions League source globs now accept the bare `CL - ` prefix. Without it the new `CL - Home vs Away DD.MM.YYYY` pattern was unreachable in production: no sport's `source_globs` accepted such a filename, so the file never reached the matcher at all.
- `_same_matchup_on_date` now returns the closest occurrence rather than the first one inside the window, since a playoff series can put three meetings within the tolerance.
- Variant `id_suffix` values are quoted. `validation.py` requires a string; default sports bypass validation, so an unquoted integer worked here but gave a confusing failure to anyone copying the shape into their own config.

### Changed
- Premier League, Champions League, NFL and NBA now offer every season's show as a match candidate instead of mapping a calendar year to one show. A season spans two calendar years, so the captured year cannot pick the right show on its own - January 2026 is the 2025 season while September 2026 is the 2026 season. Variants use `id_suffix` (the season's starting year) rather than `year`, which leaves `variant_year` unset so the date in the filename decides. Existing sport ids are unchanged, so no persisted state is orphaned. Premier League and Champions League now reach their 2026-27 shows, NFL reaches `nfl-2026`, and NBA reaches `nba-2026-2027` (published upstream on 2026-08-30; 2 duplicated fixtures out of 1204, against 411 of 2338 for the NHL equivalent).
- The structured matcher's date term is monotonic (0.40 exact, 0.30 at one day, 0.20 at two) instead of a flat 0.40 anywhere within the window, so two fixtures between the same teams a day or two apart can no longer tie on the date alone.
- The structured matcher now declines when several episodes tie at the top score and name different fixtures, instead of silently taking the first. It hands the file to the pattern loop rather than picking at random; a file no pattern claims either then surfaces as unmatched. This covers duplicated metadata (a game listed in both a pre-season and a regular-season season) and dateless filenames whose teams meet several times a season.
- An episode whose date is known and outside the tolerance is no longer accepted just because it was the only candidate. A lone candidate with an *unknown* date is still accepted.
- CI now runs the test suite, and a push to `develop` cannot build and publish an image unless it passes. Previously only ruff, docs and a security scan ran, while Renovate auto-bumped the deployed digest.
- The Docker image runs Python 3.14 instead of 3.12 (#228). Both lock files are compiled under 3.14 to match.
- Dependency updates: `nicegui` 3.18.0 (#240, #244), `kubernetes` 37.0.1 (#247), `tenacity` 9.2.1 (#246), `rapidfuzz` 3.14.6 (#233).

### Security
- **The Docker image now builds on Debian 13 (trixie) instead of bookworm.** bookworm is oldstable and carries CVEs Debian no longer backports fixes for. Trivy (HIGH/CRITICAL) on the published `develop` image found 3 CRITICAL and 77 HIGH, 8 of them fixable; the new image has 0 CRITICAL and 44 HIGH, none fixable - every remaining finding is a Debian package with no upstream fix yet (util-linux, ncurses, systemd libs, acl, perl-base). Across all severities: 376 findings down to 166.
- `curl` is no longer installed in the image. Nothing in Playbook or `entrypoint.sh` calls it, and it pulled in libcurl, krb5, openldap and sasl, which accounted for a large share of the findings.
- pip is uninstalled once the locked dependencies are in. pip vendors its own `urllib3`, `msgpack` and `setuptools`, and Trivy reads them from pip's SBOM, so the image shipped vulnerable copies of those even though the app's own versions were patched.
- Dependency refresh: `pydantic` 2.14.2, `watchdog` 7.0.0, `python-dateutil` 3.0.0, plus transitive updates including `certifi` 2026.10.23, `starlette` 1.10.0, `fastapi` 0.162.0, `multidict` 7.2.1, `oauthlib` 4.0.1 and `websockets` 17.4. `pip-audit` finds no known vulnerabilities in any requirements or lock file.
- Dev dependencies: `mkdocs-material` >=9.8.0, `ruff` >=0.17.2, `pre-commit` >=4.7.0, `setuptools` >=84.2.1; CI: `docker/login-action` 4.7.0, `github/codeql-action` 4.39.1.
- Every GitHub Action is pinned to a full commit SHA (with the version in a comment, which Dependabot keeps updated). A tag can be moved to point at different code; a SHA cannot.
- `build-and-push` now grants write permissions per job instead of to the whole workflow, so the test and scan jobs, which run third-party code via `pip install`, only get a read-only token.
- `build-and-push` now runs `pip-audit` on `requirements.lock` before publishing. The image installs that file, but the gate only audited `requirements.txt` and `requirements-dev.txt`.
- **`LOG_LEVEL=DEBUG` no longer writes webhook tokens to the log.** urllib3, which `requests` uses for Discord, Slack and generic webhooks, logs each request's full URL at DEBUG, and for a webhook that URL contains the secret token. The `urllib3` and `watchdog` loggers are now held at WARNING, as `httpx` and `httpcore` already were, so DEBUG only raises Playbook's own output. This also drops watchdog's per-inotify-event lines, which made up about a third of a DEBUG log. If you have run with DEBUG and Discord or Slack notifications enabled, rotate those webhooks: the old URLs are in your logs and anything that collected them.

### Notes
- **Upgrading:** the image moves from Debian 12 / Python 3.12 to Debian 13 / Python 3.14 and no longer ships `curl` or `pip`. A container healthcheck that calls `curl` has to change, for example to `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz')"`. Kubernetes `httpGet` probes are unaffected.
- Measured against the live library (944 files, real TVSportsDB metadata): 14 files that resolved to the wrong fixture now resolve correctly, no file changed to a wrong answer, and one file stopped matching - `NHL.2025.RS.Blue.Jackets.vs.Devils` carries no date and those teams meet four times that season, so the previous match was a one-in-four guess.
- NHL is deliberately *not* pointed at `nhl-2026-2027` yet: in that show season 0 ("Pre-Season") duplicates the entire regular season, 1403 episodes spanning 2026-09-19..2027-04-10, so 414 of 2332 fixtures exist in more than one season. Repoint it once the duplicate season is removed upstream.
- `wta-2025` does not exist and has 404'd silently for months (the API publishes this family as `wta-tour-<year>`). It is left as-is on purpose: repointing it at `wta-tour-2026` made a 2020 file match an unrelated 2026 fixture, so WTA episode selection needs tightening first.
- `tests/data/pattern_samples.yaml` silently ignored 24 filename entries (they use the key `files:` rather than `filenames:`) and every `expect_season` assertion. Both are now honoured, and a sample declaring no filenames is an error rather than a vacuous pass.

## [2.23.0] - 2026-08-28

### Fixed
- **The published Docker image was installing badly outdated dependencies.** `requirements.lock` is what the image installs (`pip install --require-hashes -r /app/requirements.lock`), but Dependabot's pip ecosystem only parses `pyproject.toml` and `.txt`/`.in` files and cannot see a `.lock` — so every merged dependency PR left the shipped artifact untouched. Both locks are regenerated, and the image now ships `nicegui` 3.16.0 (was 3.6.1), `kubernetes` 36.0.3 (was 35.0.0), `requests` 2.34.2 (was 2.32.5), `pydantic` 2.13.4 (was 2.12.5), `rich` 15.0.0 (was 14.3.1), `tenacity` 9.1.4, and `rapidfuzz` 3.14.5, plus 36 refreshed transitive packages including `fastapi` 0.141.1 (was 0.128.0), `starlette` 1.6.0 (was 0.50.0), and `uvicorn` 0.52.4 (was 0.40.0) (#225).
- Both lock files are now compiled under Python 3.12, matching the `python:3.12-slim-bookworm` runtime. `requirements.lock` had been generated under Python 3.14 and `requirements-dev.lock` under Python 3.9 — the latter below the project's own `requires-python = ">=3.12"`. Environment markers and wheel selection are resolved at compile time, so under `--require-hashes` a mismatch fails the image build outright rather than warning (#225).
- Dependabot's `target-branch: "develop"` existed only on `main` and had never been merged back into `develop`, so the next release merge would have overwritten it and sent dependency PRs to `main` again. Both branches now agree (#226).
- Dependabot review requests were never actually sent: the `reviewers:` key was set to `"@solen"`, but the field expects a bare username and the `@` prefix silently never resolved to a user. Replaced with `.github/CODEOWNERS`, where the `@` is required (#226).

### Changed
- Dependency updates: `nicegui` 3.16.0 (#206, #222), `kubernetes` 36.0.3 (#213).
- Dev dependency updates: `pytest` >=9.1.1 (#207), `ruff` >=0.16.4 (#212, #218), `setuptools` >=84.0.0 (#204, #220), `mkdocs-material` >=9.7.7 (#219), `pre-commit` >=4.6.2 (#221).
- CI: `actions/setup-python` v7 (#214), `docker/login-action` 4.6.0 (#216, #224), `github/codeql-action` 4.37.8 (#217, #223).
- Dependabot now tracks the Docker base image (`python:3.12-slim-bookworm`), which had never been offered an update (#226).
- Security scanning now covers the lock files: `requirements.lock` and `requirements-dev.lock` are in the workflow's path filters, so a lock-only change no longer slips through unscanned, and `pip-audit` runs against `requirements.lock` — the file the image actually installs (#225).

### Notes
- No application code changed in this release; `src/` is untouched. The web GUI stack did move substantially inside the image (`starlette` crosses 0.x→1.x, `rich` 14→15, `nicegui` gains ten minor versions), so a quick smoke test of the GUI after upgrading is worthwhile.
- `pip-audit` reports no known vulnerabilities in either regenerated lock.
- Nothing regenerates the locks automatically yet, so they can drift again. Tracking a follow-up to either enforce `pip-compile` in CI or rename the locks so Dependabot maintains them directly.

## [2.22.0] - 2026-07-08

### Security
- Web GUI now supports **opt-in authentication**. Set `GUI_PASSWORD` (and optionally `GUI_USERNAME`, default `admin`) to require login; all pages redirect to a login screen and `/api/*` returns 401 until authenticated. When no password is set the GUI stays unauthenticated as before, but logs a warning at startup (#209).
- The GUI session-cookie signing key is now randomized per process (or set via `GUI_STORAGE_SECRET`) instead of a hardcoded value, so session cookies can no longer be forged (#209).
- GUI settings editors no longer send stored secrets (Plex token, SMTP/autoscan passwords) to the browser. Password fields render blank; leave one blank on save to keep the existing value (#209).
- Kometa Docker trigger: the container runtime (`kometa_trigger.docker.binary`) is now restricted to `docker`, `podman`, or `nerdctl`, so a config cannot invoke an arbitrary interpreter (#209).
- Local fallback artwork: the TVSportsDB show slug is sanitized and path-contained before use, so a malicious API response cannot read files outside the assets directory (#209).
- Email notifications now verify TLS certificates on SMTP STARTTLS (#209).
- Webhook, Discord, and Slack failure logs no longer include the full webhook URL (which can contain a secret token) (#209).
- Plex metadata sync only relays `http(s)` artwork URLs to the Plex server, rejecting other schemes from the metadata source (#209).
- The container image now runs as a non-root user (#209).

### Changed
- **The web GUI now binds to `127.0.0.1` by default** (was `0.0.0.0`). The Docker image keeps `GUI_HOST=0.0.0.0` so container/Kubernetes access is unchanged; bare-metal users who expose the GUI must set `GUI_HOST` explicitly (#209).
- Removed the unused `browser-use` dependency (declared in 2.21.0 but never imported) (#209).
- `NICEGUI_STORAGE_PATH` now defaults to `<STATE_DIR>/.nicegui` in the container entrypoint so GUI storage (and login sessions) work for the non-root user (#210).

### Notes
- SMTP TLS verification may now reject internal relays that use self-signed or hostname-mismatched certificates; use a valid certificate or a trusted CA if affected.

## [2.21.0] - 2026-07-08

### Added
- Plex metadata sync: new `fallback_assets_dir` option (`integrations.plex.metadata_sync`) for local fallback artwork. When TVSportsDB has no poster/background for a show, season, or episode, Playbook uploads a matching local image (`<dir>/<show_slug>/poster.jpg`, `season-NN.jpg`, `sNNeNN.jpg`) to Plex instead of leaving the generic show poster. API artwork always takes precedence (#203, fixes #181).

### Changed
- Dependency updates: `nicegui` 3.13.0 (#200), `kubernetes` 36.0.2 (#196), `browser-use` >=0.13.1 (#199).
- Dev dependency updates: `ruff` >=0.15.16 (#197), `pip-audit` >=2.10.1 (#201).
- CI: `actions/checkout` v7 (#202).

## [2.20.3] - 2026-05-16

### Fixed
- README Docker Compose example: replaced the split `/data/source` + `/data/destination` mounts with a single `/data` mount so hardlink suggestions work out of the box (source and destination must share a filesystem).

## [2.20.2] - 2026-05-16

### Changed
- Dependency updates: `requests` 2.34.2, `pydantic` 2.13.4, `nicegui` 3.12.0 (includes upstream security fixes for `ui.restructured_text` and dynamic resource routes).
- Dev dependency updates: `ruff` >=0.15.13, `pre-commit` >=4.6.0, `pip-audit` >=2.10.0.
- CI: `docker/setup-qemu-action` v4.

### Added
- GitHub Release notes are now auto-populated from the matching `CHANGELOG.md` section on tag push.

## [2.20.1] - 2026-04-25

### Fixed
- GUI logging: `playbook.*` log records were silently dropped from the file log shortly after startup. NiceGUI's `ui.run()` triggers uvicorn's `dictConfig`, which closes every existing handler; our `mode='w'` `FileHandler` then refused to reopen and silently swallowed every subsequent record. Pass `log_config=None` to `ui.run()` so uvicorn skips `dictConfig` and our root handlers survive.

## [2.20.0] - 2026-04-25

### Added
- Multi-arch Docker images: `ghcr.io/s0len/playbook` is now published for both `linux/amd64` and `linux/arm64` (fixes #151).

### Changed
- Dependency updates: `rapidfuzz` 3.14.5, `nicegui` 3.10.0, `rich` 15.0.0, `browser-use` >=0.12.6.
- Dev dependency updates: `pytest` >=9.0.3, `pre-commit` >=4.5.1, `setuptools` >=82.0.1, `mkdocs-material` >=9.7.6.
- CI: `aquasecurity/trivy-action` 0.36.0, `softprops/action-gh-release` v3.

## [2.7.0] - 2026-02-03

### Added
- **All TVSportsDB sports enabled by default** - No configuration required! Playbook now automatically enables all 16 supported sports (26 variants including yearly versions). Just set your directories and go.
- New `use_default_sports` setting (default: `true`) - Toggle all default sports on/off
- New `disabled_sports` setting - List of sport IDs to exclude from defaults (e.g., `disabled_sports: [formula_e, moto2]`)
- Default sports registry in `pattern_templates.yaml` with all sport configurations
- Source globs automatically inherited from pattern templates - updates benefit all users immediately

### Changed
- Simplified sample config to demonstrate minimal configuration approach
- User-defined sports now override defaults (define a sport in `sports:` to replace its default)
- Pattern templates now include `default_sports` section with complete sport definitions

### Default Sports
| Category | Sports |
|----------|--------|
| Motorsport | Formula 1, Formula E, IndyCar, MotoGP, Moto2, Moto3, World Superbike, World Supersport, Isle of Man TT |
| Combat Sports | UFC |
| North American | NFL, NBA, NHL |
| Football (Soccer) | Premier League, UEFA Champions League |
| Figure Skating | Figure Skating Grand Prix |

## [2.6.1] - 2026-01-29

### Fixed
- Added UCL abbreviated format patterns for UEFA Champions League (e.g., `UCL.2026.01.28.MD8.Liverpool.vs.Qarabag.1080p50.x264.EN.TNT.mp4`)

## [2.6.0] - 2026-01-29

### Added
- **Enhanced quality scoring system** with new attributes:
  - Frame rate scoring (critical for sports: 60fps=100, 50fps=75, 30fps=25)
  - Bit depth scoring (10-bit=25, 8-bit=0)
  - Audio format scoring (Atmos=40, TrueHD=35, DTS-HD=30, DDP5.1=25)
  - Broadcaster scoring (F1TV=50, Sky=30, ESPN=30, etc.)
  - Codec scoring (x265=25, x264=0, xvid=-25)
- Quality extraction patterns for frame rate (60fps, 50fps, 1080p50, etc.)
- Quality extraction patterns for bit depth (10bit, 8bit)
- Quality extraction patterns for audio formats (Atmos, TrueHD, DTS-HD, etc.)
- Quality extraction patterns for broadcasters (F1TV, Sky, ESPN, TNT, CBS, FOX, NBC)
- GUI settings page for quality scoring configuration

### Changed
- Resolution pattern matching improved to handle embedded frame rates (e.g., "1080p50")
- Broadcaster names (CBS, FOX, NBC) no longer detected as release groups

## [1.4.2] - 2026-01-07

### ✨ New Features
- Read version from CHANGELOG.md instead of hardcoding
- Add date proximity matching and parsing functionality
- Enhance Plex metadata sync functionality with pre-sync operations
- Add library scan functionality and fuzzy search improvements
- Improve Plex sync logging and error handling
- Enhance team noise filtering and provider handling in matcher
- Introduce team alias mapping for sports configurations
- Enhance NHL and EPL matching with new patterns and team aliases
- Enhance NHL support with new patterns and metadata integration
- Enhance season and episode matching with fuzzy and partial title support
- Enhance show search functionality in PlexClient
- Improve episode display number handling in MetadataNormalizer
- Add space-separated NBA and NFL pattern support with week-based season selection
- Add fuzzy location matching using rapidfuzz
- Add round-based episode resolution fallback in matcher
- Add unlock/lock functionality for Plex poster field locking
- Add configuration option for poster locking behavior
- Integrate unlock/lock calls into metadata application
- Add mode:week support to matcher for NFL patterns

### 🐛 Bug Fixes
- Use ternary operator in validation.py (SIM108)
- Remove non-existent extract_yaml_line_numbers_from_file import
- Set docker-image-scan to report-only mode for base image CVEs
- Add CVE-2025-68973 (gnupg2) to trivy ignore list
- Use text-based .trivyignore for better compatibility
- Revert to python:3.12-slim-bookworm for security
- Use specific python:3.12-alpine3.21 base image for security
- Fix Docker build by adding bash to Alpine image
- Resolve final lint errors in cli.py
- Resolve all remaining lint errors in cli.py
- Remove duplicate function definitions breaking NBA/NFL matching
- Update metadata extraction to prioritize new URL fields
- Update fingerprint usage in Plex metadata sync to use digest
- Update search_show method to return None for unmatched results
- Fix title normalization in metadata.py to preserve acronym casing
- Update plex_client.py to override Plex title normalization
- Update plex_metadata_sync.py to handle show lookup with case preservation
- Add Issue #74 exact filenames to pattern_samples.yaml

### 🔧 Improvements
- Apply ruff formatting to validation.py
- Add get_section_display_name and group_validation_issues
- Sync rapidfuzz version in requirements.txt to match pyproject.toml (3.14.3)
- Fix lint errors in tests/*.py and src/playbook/*.py files
- Regenerate requirements.lock with updated versions
- Switch Docker base image from Debian slim to Alpine
- Restore Python 3.9 compatibility and fix scoring logic
- Enhance asset URL resolution and logging in metadata mapping
- Update playbook sample and documentation for scan_wait parameter
- Downgrade verbose logging from INFO to DEBUG level across multiple modules to reduce noise while preserving debug capability
- Downgrade routine trigger and dispatch logs to DEBUG level
- Downgrade library scan logs to DEBUG level
- Downgrade per-item and per-file logs to DEBUG level
- Downgrade metadata fetch and stale cache logs to DEBUG level
- Enhance error summary with context extraction for better troubleshooting
- Add SearchResult dataclass to capture search diagnostics
- Update error handling with enhanced show not found, season not found, and episode not found messages
- Add comprehensive unit tests for new matching and validation features
- Add integration tests for poster unlock workflow
- Extensive code refactoring and modularization of monolithic processor.py into specialized modules (file_discovery, match_handler, destination_builder, metadata_loader, post_run_triggers, trace_writer, run_summary, notifications)
- Add session lookup index optimization with cached fingerprint computation
- Implement content hash tracking for improved cache validation
- Add optional cache statistics tracking for debugging and performance monitoring
- Migrate from SHA-1 to SHA-256 for enhanced security
- Add ruff formatter and linter configuration with pre-commit hooks
- Enable automated dependency updates with Dependabot
- Add pip-audit security scanning to development workflow
- Create comprehensive lock files with SHA256 hashes for reproducible builds
- Add Rich-based validation formatter with grouping and fix suggestions
- Create SummaryTableRenderer for structured output formatting
- Add command examples and help text throughout CLI
- Create comprehensive documentation including troubleshooting guides and Docker verification tools
- Add security scanning workflow with pip-audit and Trivy integration
- Implement notification system with multiple targets (Slack, Discord, Autoscan, Webhook, Email)
- Add verbose mode for enhanced debugging with debug logging when needed

### 📚 Documentation
- Add comprehensive refactoring summary
- Update README with Run Modes & CLI section mentioning new modes
- Update documentation to describe new validation output format
- Update README.md and docs/integrations.md to fix broken metadata URLs
- Update configuration documentation to use generic 'hash' instead of 'sha1'
- Update verify_ssl comment in README.md to include certificate troubleshooting
- Create examples covering Docker mode trigger, Kubernetes integration, basic validation, diff against sample, show-trace for debugging, and CI/CD integration patterns
- Add security scanning documentation
- Extend troubleshooting docs to suggest proper certificate handling
- Update bootstrap script to use lock files with hash verification
- Add test verification status documentation

# Changelog

All notable changes to this project will be documented in this file.

The format roughly follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), with dates in `YYYY-MM-DD`.

## [Unreleased]

### ⚠️ Breaking Changes
- **Metadata source migrated from YAML to TVSportsDB REST API.** Sport configurations now use `show_slug` instead of the previous `metadata.url` / `metadata.show_key` approach. Update your config files:
  ```yaml
  # OLD (no longer supported)
  - id: formula1_2025
    metadata:
      url: https://example.com/formula1/2025.yaml
      show_key: Formula1 2025

  # NEW
  - id: formula1_2025
    show_slug: "formula-1-2025"
  ```
- The `metadata` block on sport entries is removed. Use `show_slug` to reference shows in TVSportsDB.
- Variants now require `show_slug` instead of `metadata.url`.

### Added
- **TVSportsDB API integration** - Metadata is now fetched from TVSportsDB REST API instead of static YAML files. Works out of the box with sensible defaults (12h cache TTL, 30s timeout). Optionally tune via `settings.tvsportsdb.ttl_hours` and `settings.tvsportsdb.timeout`.
- New `tvsportsdb` package (`src/playbook/tvsportsdb/`) with HTTP client, Pydantic response models, adapter layer, and TTL-based file caching.
- **Plex Metadata Sync** now fetches metadata directly from TVSportsDB API and pushes titles, summaries, posters, and backgrounds to Plex automatically.
- NHL regular-season filename patterns, metadata wiring, and docs/sample config updates powered by the new `nhl` pattern set and metadata feed.
- `SeasonSelector` now supports a `date` mode plus `value_template`, enabling calendar-date lookups that select the season containing a matching `originally_available` entry.
- Team alias mapping utilities (with an NHL map) allow matchup strings such as "Blue Jackets vs Devils" to resolve to the canonical metadata titles.
- Requirements lock files (`requirements.lock` and `requirements-dev.lock`) with SHA256 hash verification to protect against supply chain attacks. All Python dependencies now install with `pip install --require-hashes` to ensure package integrity.

### Changed
- Pattern sample tests understand `originally_available` timestamps so date-driven selectors can be exercised in CI.
- Validation schema updated: `show_slug` is now validated instead of `metadata.url`.
## [1.4.0] - 2025-12-04

### Added
- MkDocs-powered documentation is live at https://s0len.github.io/Playbook/ with deployment wiring captured in the docs release (#44, #52).
- New integrations and recipe guides cover real-world automation patterns for Playbook operators (#45, #46).

### Changed
- The troubleshooting guide was rebuilt to fit the MkDocs structure and highlight the refreshed workflows (#47).
- Operations guidance was fleshed out with day-two scenarios and runbook tips (#48).
- The developer guide now includes deeper contributor instructions and local workflows (#49).
- Configuration guidance was expanded to better explain advanced settings and templates (#50).

### Fixed
- Notification settings now separate environment variables from user configuration so overrides no longer leak across deploy targets (#51).

## [1.3.1] - 2025-11-30

### Added
- `match_file_to_episode` now accepts a `suppress_warnings` flag so sample file discovery can mute noisy logs, with processor wiring and regression tests covering the workflow.
- `_process_single_file` gains an `is_sample_file` hint to keep sample and real file processing paths aligned without duplicating detection logic.

### Changed
- Kometa triggers now execute once per processing pass rather than per batch, and the associated configuration/docs/tests were updated to reflect the simplified behavior.
- Runtime switches were consolidated: the watcher is controlled via `WATCH_MODE`, `process_all()` replaces the old `run_once`, and Docker/CLI documentation explains the new flow.
- Sports metadata guidance in `README.md` and `config/playbook.sample.yaml` uses standardized regex casing, refreshed IndyCar paths, and clearer UFC slug requirements.
- `openapi.json` was added to `.gitignore` to keep generated artifacts out of commits.

### Removed
- The `per_batch` Kometa trigger toggle was removed; existing configs must drop this key.
- Deprecated environment variables `PROCESS_INTERVAL` and `RUN_ONCE` were eliminated in favor of the clearer `WATCH_MODE`.


