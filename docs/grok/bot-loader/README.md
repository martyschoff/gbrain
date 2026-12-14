# Bot knowledge loader

**Say to your agent:** *"Install the nightly bot-knowledge loader from this checkout, keep the real bot list in the local config, and do not push those pages to a git remote."*

The loader reads text from folders you list in a local config, writes one markdown page per file onto the share, and imports the pages that changed. The repo ships placeholders only (`bot-a`, `bot-b`, `fin-bot`). The real bot list, share path, and any extra folders live in `~/.gbrain/bot-loader/config.json`, which is never committed. The list can be any length. Nothing in the loader assumes a fixed number of bots. Nightly drops from more than one account are a separate list of roots; see [multi-account export](multi-account-export.md).

Hosted GBrain is at [gbrain.io](https://gbrain.io/cli?ref=agents-md). This loader is the self-hosted path for a brain that already runs on the machine.

## Install or upgrade

Upgrade is this same block after `git pull` on this branch. It runs in a subshell. The first check is the hostname guard. It copies the example config only when `~/.gbrain/bot-loader/config.json` is missing, and it never replaces an existing config with the example. It resolves `gbrain` with `command -v gbrain`, otherwise `~/.bun/bin/gbrain`, writes that absolute path into `gbrain_bin`, and stops if neither exists. When the config still contains `bot-a`, `bot-b`, `fin-bot`, `__SET_ME__`, or an unconfirmed example share root (`~/mnt/netfs`, including a path whose realpath is that directory), the block skips the immediate run and prints `edit <config path>, then rerun this block`.

```bash
(
#!/bin/bash
# Hostname guard first. A mismatch refuses the install.
# The expected hostname is one untracked line in ~/.gbrain/serve/host.env:
#   GBRAIN_EXPECTED_HOST=<MAC_HOSTNAME>
set -euo pipefail

HOST_ENV="${HOME}/.gbrain/serve/host.env"
if [ ! -f "$HOST_ENV" ]; then
  echo "refusing: missing ${HOST_ENV}. Create it with one line: GBRAIN_EXPECTED_HOST=<MAC_HOSTNAME>" >&2
  exit 1
fi

expected=""
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    ''|'#'*) continue ;;
    GBRAIN_EXPECTED_HOST=*) expected=${line#GBRAIN_EXPECTED_HOST=} ;;
  esac
done < "$HOST_ENV"
case "$expected" in
  \"*\") expected=${expected#\"}; expected=${expected%\"} ;;
  \'*\') expected=${expected#\'}; expected=${expected%\'} ;;
esac
if [ -z "$expected" ]; then
  echo "refusing: GBRAIN_EXPECTED_HOST is missing from ${HOST_ENV}" >&2
  exit 1
fi

host=$(hostname -s)
if [ "$host" != "$expected" ]; then
  echo "refusing: this machine does not match GBRAIN_EXPECTED_HOST in ${HOST_ENV}" >&2
  exit 1
fi

if [ -n "${GBRAIN_REPO:-}" ]; then
  REPO=$GBRAIN_REPO
elif [ -f "$0" ] && [ "$(basename "$0")" = "install.sh" ]; then
  REPO=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
else
  REPO="${HOME}/personalgrok/gbrain"
fi

CFG="${HOME}/.gbrain/bot-loader/config.json"
if [ ! -f "$CFG" ]; then
  mkdir -p "${HOME}/.gbrain/bot-loader"
  cp "$REPO/docs/grok/bot-loader/config.example.json" "$CFG"
  chmod 600 "$CFG"
fi

SHARE=$(python3 -c 'import json,os,sys
c=json.load(open(sys.argv[1], encoding="utf-8"))
p=c["share_root"]
print(os.path.expanduser(p) if isinstance(p, str) and p.startswith("~") else p)' "$CFG")
if [ -z "$SHARE" ] || [ ! -d "$SHARE" ]; then
  echo "bot-loader: share root is not a mounted filesystem; nothing else was changed" >&2
  exit 1
fi
dev=$(stat -L -c %d "$SHARE" 2>/dev/null || stat -L -f %d "$SHARE")
parent=$(stat -L -c %d "$(dirname "$SHARE")" 2>/dev/null || stat -L -f %d "$(dirname "$SHARE")")
if [ "$dev" = "$parent" ]; then
  echo "bot-loader: share root is not a mounted filesystem; nothing else was changed" >&2
  exit 1
fi

GBRAIN_BIN=""
if command -v gbrain >/dev/null 2>&1; then
  GBRAIN_BIN=$(command -v gbrain)
elif [ -x "${HOME}/.bun/bin/gbrain" ]; then
  GBRAIN_BIN="${HOME}/.bun/bin/gbrain"
fi
if [ -z "$GBRAIN_BIN" ]; then
  echo "refusing: gbrain was not found with command -v or at ${HOME}/.bun/bin/gbrain" >&2
  exit 1
fi
GBRAIN_BIN=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$GBRAIN_BIN")
case "$GBRAIN_BIN" in
  /*) ;;
  *) echo "refusing: resolved gbrain path is not absolute (${GBRAIN_BIN})" >&2; exit 1 ;;
esac
if [ ! -x "$GBRAIN_BIN" ]; then
  echo "refusing: gbrain is not executable at ${GBRAIN_BIN}" >&2
  exit 1
fi
python3 - "$CFG" "$GBRAIN_BIN" <<'PY'
import os, re, sys
path, binary = sys.argv[1], sys.argv[2]
text = open(path, encoding="utf-8").read()
if re.search(r'"gbrain_bin"\s*:', text):
    text2, _ = re.subn(r'("gbrain_bin"\s*:\s*")[^"]*"', lambda m: m.group(1) + binary + '"', text, count=1)
else:
    text2 = text.replace("{", '{\n  "gbrain_bin": "%s",' % binary, 1)
if text2 != text:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
PY

BUN="${HOME}/.bun/bin/bun"
if [ ! -x "$BUN" ]; then
  echo "refusing: bun is not executable at ${BUN}" >&2
  exit 1
fi
export PATH="${HOME}/.bun/bin:${PATH}"

FIN="${SHARE}/personalgrok/gbrain/finance"
if [ -e "${FIN}/.git" ]; then
  echo "refusing: finance directory has git metadata; not registering it" >&2
  exit 1
fi
mkdir -p "$FIN"
set +e
add_out=$("$GBRAIN_BIN" sources add finance --path "$FIN" --name finance --no-federated --force --json 2>&1)
add_status=$?
set -e
if [ "$add_status" -ne 0 ]; then
  case "$add_out" in
    *"already registered"*|*"already exists"*) ;;
    *) printf '%s\n' "$add_out" >&2; exit 1 ;;
  esac
fi

AGENT="${HOME}/Library/LaunchAgents"
mkdir -p "$AGENT" "${HOME}/Library/Logs"
RENDERED="${AGENT}/com.gbrain.bot-loader.plist"
LOADER_PATH="${HOME}/.bun/bin:/usr/bin:/bin:/usr/sbin:/sbin"
sed \
  -e "s|__BUN__|${BUN}|g" \
  -e "s|__REPO__|${REPO}|g" \
  -e "s|__HOME__|${HOME}|g" \
  -e "s|__PATH__|${LOADER_PATH}|g" \
  "$REPO/scripts/bot-loader/com.gbrain.bot-loader.plist" > "$RENDERED"
if grep -q '__' "$RENDERED"; then
  echo "refusing: rendered plist still has placeholders" >&2
  exit 1
fi
plutil -lint "$RENDERED"
uid=$(id -u)
launchctl bootout "gui/${uid}/com.gbrain.bot-loader" || true
launchctl bootstrap "gui/${uid}" "$RENDERED"
example_share=0
if python3 - "$CFG" "$HOME" <<'PY'
import json, os, sys
path, home = sys.argv[1], sys.argv[2]
cfg = json.load(open(path, encoding="utf-8"))
if cfg.get("share_root_confirmed") is True:
    sys.exit(1)
share = cfg.get("share_root")
if not isinstance(share, str):
    sys.exit(1)
expanded = os.path.abspath(os.path.expanduser(share))
example = os.path.abspath(os.path.join(home, "mnt/netfs"))
same = False
if os.path.exists(expanded) and os.path.exists(example):
    same = os.path.realpath(expanded) == os.path.realpath(example)
if share == "~/mnt/netfs" or expanded == example or same:
    sys.exit(0)
sys.exit(1)
PY
then
  example_share=1
fi
if grep -q '__SET_ME__' "$CFG" || grep -Eq '"bot-a"|"bot-b"|"fin-bot"' "$CFG" || [ "$example_share" -eq 1 ]; then
  echo "edit ${CFG}, then rerun this block"
  exit 0
fi
"$BUN" "$REPO/scripts/bot-loader/cli.ts" --config "$CFG"
)
```

## Verify

```bash
bash "$HOME/personalgrok/gbrain/scripts/bot-loader/verify.sh"
```

That runs the hostname guard first, then prints `PASS` or `FAIL` for the launchd job, a successful status file newer than 36 hours, an empty `git -C <finance> remote` (or no `.git`), and stuck pendings. `FAIL stuck pending` means the status file contains `WARN stuck pending`. It prints the count lines and exits non-zero if any check failed. A host mismatch leaves `bot-loader: skipped: wrong host` in the status file, so the status check fails.

## Uninstall

```bash
bash "$HOME/personalgrok/gbrain/scripts/bot-loader/uninstall.sh"
```

Uninstall removes the LaunchAgent plist. It leaves `~/.gbrain/bot-loader` and the pages on the share in place.

## macOS privacy

A LaunchAgent runs `bun` outside your terminal. To read an SMB share, the binary's real path needs Full Disk Access, including Network Volumes. Print that path and add it in System Settings:

```bash
realpath "$HOME/.bun/bin/bun"
```

## What a run does

For each bot in the local config, in each group:

1. Read the bot's input folders. Missing optional folders, a missing `_box-export` directory, and a stale flat `EXPORTED_AT` stamp (older than `box_export_max_age_hours`, default 36) are warnings. A per-bot drop (each bot folder has `manifest.json`, and there is no top-level `EXPORTED_AT`) does not warn that the stamp is missing. The run still reads the other folders and exits 0. The only hard stop before any write is a share root that is missing or not a real mount (its device id matches its parent). A hostname mismatch logs, writes `bot-loader: skipped: wrong host` plus a `WARN` line into the status file (`summary_path`), and exits 0. Example placeholders (`bot-a`, `bot-b`, `fin-bot`, `__SET_ME__`) and a non-absolute `gbrain_bin` refuse the run with a non-zero exit. A second overlapping run exits non-zero on the lock file. A lock whose pid is dead is taken over.
2. Keep `.md`, `.txt`, `.json`, and the group's extension list, under `max_bytes` (default 1 MiB). `.csv` is on the finance group's default list and becomes a markdown table. Data rows stop at `csv_max_rows` (default 500) with a truncation note. Images, audio, video, archives, and database files (`.db`, `.sqlite`, `-wal`, `-shm`) are skipped even if a group lists them. Directories named `audit`, `audits`, `audit-logs`, or `automations` are not entered. Sources are not modified, moved, or deleted.
3. Skip a whole file when its name or its contents match `scripts/bot-loader/secret-patterns.json` (the same list the box-export helper loads). Names include `config.env`, `*.env`, `.envrc`, `id_ed25519*`, `id_ecdsa*`, `id_dsa*`, `*.p12`, `*.pfx`, `*-key.json`, `service-account*.json`, `credentials*.json`, `.netrc`, `.npmrc`, and `.pypirc`, plus the older `.env*`, `*token*`, `*secret*`, `*credential*`, `*.pem`, `*.key`, `auth.json`, and `id_rsa*` names. Contents include `sk-ant-`, `sk-proj-`, `github_pat_`, `gh[opsu]_`, `glpat-`, `xox[a-z]-` (including `xoxb`, `xoxp`, `xoxs`, `xoxa`, `xoxe`, and `xoxr`), AWS secret keys, JWTs, every PEM private key, Slack and Discord webhook URLs, and `aws_secret_access_key` or `password=` lines. A match is omitted. It is not redacted into a page. The summary counts those skips and does not print the contents.
4. Render a page with gbrain frontmatter and stage it outside the source directory. The slug is the path under the source. `origin_relpath` is the path relative to the share (or `external/...` when an input is outside it) and `origin_sha256` is the sha256 of the source bytes. The loader does not write `target_root` first. `gbrain put` writes `target_root/<slug>.md` itself.
5. Update `~/.gbrain/bot-loader/state.json` (atomic replace, mode 0600) after each successful put, including the page revision gbrain returned. A crash keeps those revisions. A matching sha256 that is already in the brain is not rewritten and not imported. A later put of a changed page sends that revision as `--expected-revision`. A put that omits the revision on a page that already exists (`revision_required`) or a put the brain refuses as `revision_conflict` reads the current revision once with `gbrain get <slug> --source <source> --body none --json` (metadata only, so a page of any size returns `revision` in a small reply) and retries once. A `queue_capacity` refusal is retried up to 4 times with exponential backoff (2 s, 4 s, 8 s, 16 s); if it persists, the summary carries an `ALERT writer queue` line. Before the first put to a source the loader reads `gbrain sources writer status --source <source> --json`; a blocked head, 50 or more outstanding writes, or an outstanding-request cap near its limit stops puts to that source for the run with an `ALERT writer queue` warning and a failed run, so a stuck head does not pile up. A revision that still does not match warns, skips that page, and counts it as a failure. The loader does not pass `--force`. A put that exits 10 is pending: the run stays successful, the page is not counted, and the next run retries it. The manifest counts those attempts. After 3 attempts the summary warns `WARN stuck pending <count>`, and verify fails that check. Retries continue. Any other non-zero put is a failure, is not counted, and adds one `WARN put failed <slug> (...)` line with the exit, a timeout, or a kill, plus a redacted code. A manifest entry whose source file is gone, or whose bot is no longer in the config, is reported as `orphaned <bot> <count>`, left on disk, and excluded from the counts. An unindexed regular file is moved aside only when this origin's manifest entry says the loader wrote that path and no in-brain entry shares it. The file goes to `loader-held` (mode 0700) next to the state file, and the put is retried. A cross-device move copies the bytes without following a symlink, checks them, and removes the source path only after the check. A mismatch deletes the copy and leaves the original. A symlink, a directory, a stranger file, or a path another in-brain entry owns is left in place. The loader does not run `gbrain sync` and does not pass `--working-tree`. A gbrain child that runs longer than 120 seconds is killed, the put counts as failed, and the loader lock is released.

A group with `fail_closed` true is checked as a whole before any page is written. Personal and finance omit the flag and keep the warn-and-continue path above, including a stale top-level `EXPORTED_AT` (`WARN box-export stale`). A fail-closed group that fails a check writes nothing for that group, adds one `SKIP <source>: ...` line, and leaves `bot-loader: ok` unchanged. Other groups still run. Empty `bots` skips with `no bots named` and does not register the source. The summary lines are `no bots named`, `input missing`, `box-export stale` (business), `feed stale` (hermes), `unsigned`, `hash mismatch`, `oversized`, `empty after allowlist`, `denied path in manifest`, `secret-bearing`, `finance-data`, `wrong source`, `partial copy`, `source not created`, and `route`.

A group whose `source` is `finance` can only use a target directory named `finance`. Targets of different sources cannot contain each other. Bots have no source field of their own, so a finance input cannot be written into `personal`.

## How pages reach gbrain while serve is running

PGLite is single-writer. `com.gbrain.serve` holds `~/.gbrain/brain.pglite`, and a second process that opens that directory fails with `live_serve`. This loader never opens that directory and never passes `--no-delegate`.

Changed pages are imported with:

```bash
gbrain put <slug> --source <source> --file <page> --expected-revision <revision> --json
```

`gbrain put` with `--file` returns from `runSharedOperation` in `src/cli/main.ts` at the `put_page` branch (line 560) into `runPutFile` in `src/cli/commands/append.ts`. `pageWriteCaller` there (lines 85-93) calls `maybeDelegateLocalOperation` for `put_page` before `connect()`. The resident serve performs the write. A new source is registered with `gbrain sources add <id> --path <dir> --no-federated --force --json` and no `--url`. That command is `source_add` through `maybeDelegateLocalAdministration` in `src/commands/sources-lifecycle.ts` (admin IPC) before `getEngine()`, so it does not call `connectEngine` while serve holds the lock. `--force` is what registers a plain directory. The loader calls it only when the manifest has not yet recorded that source. The loader never publishes the checkout.

The loader does not run `gbrain sync`. A full sync can pull a git remote, import other files, and soft-delete pages the loader did not write. Recovery only moves the one manifest-owned file described above. `--working-tree` is not used.

`gbrain stats` and `gbrain list` call `connectEngine`. The loader never runs them, including while serve holds the PGLite lock, so it makes no attempt that would open the database. Per-source lines are labeled `via=pages written by the loader (manifest)`. While serve holds the lock the summary also says `WARN live brain totals are unavailable while serve runs`. A failed put is not counted. Exit 10 is pending and is not counted.

The admin token at `~/.gbrain/serve/admin-token` is the owner bootstrap credential for `/admin` and `gbrain mcp admin`. It is not an MCP bearer, and this loader does not read it.

## Personal source and git

`scripts/grok-shared-brain/step4-sources.sh` runs `git init` in the personal source directory and commits a README with a repo-local identity. It does not add a remote and it does not publish the checkout. Whether an origin was added later is local state and is not in this repo. The loader never commits and never pushes, so bot pages it writes stay uncommitted working-tree files. A later `gbrain sync` without `--working-tree` will not import those uncommitted files; the loader's own `gbrain put` is what indexes them. Do not point a checkout publisher at the bot folders.

The finance source is a plain directory (`sources add --force`, no remote). A group with `forbid_git` true is checked, when `.git` exists, with `git -C <target> remote`. Empty output means the directory has no remotes and the group is written. Any remote, or a check that cannot be run, refuses that group with a clear error. A group with `forbid_git` false is not checked. The finance example sets `forbid_git` true, so a remote there does not write its pages into `personal` or into `finance`, and the run exits non-zero.

## Config schema

`docs/grok/bot-loader/config.example.json` is the shape. `<share>` is replaced with `share_root`. `~` is the home directory.

| Field | Meaning |
| --- | --- |
| `share_root` | Mount that must be a real filesystem mount. An unconfirmed example share root (`~/mnt/netfs`, including a path whose realpath is that directory) refuses the run unless `share_root_confirmed` is true. |
| `state_path` | Manifest. Default `~/.gbrain/bot-loader/state.json`. |
| `summary_path` | Last summary. Default `~/.gbrain/bot-loader/last-summary.txt`. |
| `lock_path` | Overlap lock. Default `~/.gbrain/bot-loader/run.lock`. |
| `host_env` | File with `GBRAIN_EXPECTED_HOST=<MAC_HOSTNAME>`. Default `~/.gbrain/serve/host.env`. |
| `share_root_confirmed` | Set true only after the share root is the real mount. Without it, the example share root is a placeholder. |
| `gbrain_bin` | Absolute path used for `put` and `sources add`. The loader refuses a relative value. Install writes the resolved path. The example value `gbrain` is not absolute. |
| `max_bytes` | Per-file cap. Default 1048576. |
| `csv_max_rows` | Data rows kept from a CSV. Default 500. |
| `box_export_max_age_hours` | Stamp age before a warning. Default 36. |
| `box_export_dir` | Directory whose `EXPORTED_AT` is checked. Default `<share>/personalgrok/gbrain/_box-export`. |
| `groups[].source` | gbrain source id. The only destination for that group's bots. |
| `groups[].target_root` | Directory registered as that source. Finance must be named `finance`. |
| `groups[].extensions` | Allowlist. Omitted personal groups use `.md .txt .json .yaml .yml`. Omitted finance groups also use `.csv`. |
| `groups[].ensure_source` | Create the source when it is missing. Default true for `finance`. |
| `groups[].forbid_git` | When true, run the remote check above. Default true for `finance`. When false, git metadata is not a reason to skip the group. |
| `groups[].bots[].id` | Placeholder or real id. Lowercase slug. One subfolder under the target. |
| `groups[].bots[].inputs[]` | `{ "path", "required", "role"? }`. `required` false warns and continues when the folder is missing. `required` true also warns and continues: an unmounted share root is the hard failure. `role` is `box-export` or `local-feed`. Omitted `inputs` on a warn-and-continue bot means `<share>/personalgrok/<bot>` and `<share>/personalgrok/gbrain/_box-export/<bot>`. A fail-closed bot must list a non-empty `inputs` array, and every path must sit inside that group's `stamp_root`. An input inside another input of the same bot is covered by the parent walk. |
| `groups[].fail_closed` | Default false. True runs the whole-group checks. Only `business` (account `businessgrok`) and `hermes` (account `hermes`) are accepted. |
| `groups[].account` | Required when `fail_closed` is true. Compared to `MANIFEST.json`. Not written into page frontmatter. |
| `groups[].stamp_root` | Required when `fail_closed` is true. The only directory those checks read. It must not be the top-level personal `box_export_dir`. A basename `_box-export.in` or ending in `.bak` is a partial copy and is not read. |
| `groups[].box_export_dir` | Optional per group. Business requires it and it must be the same directory as `stamp_root`. Hermes must omit it. |
| `export_roots[]` | Optional. Each entry is `{ "account", "path", "source", "target_root", "ensure_source"? }`. `path` is an account root named `_box-export` or `_box-export-<account>`. The loader discovers every bot folder under it. This is not a fail-closed `stamp_root`. See [multi-account export](multi-account-export.md). |

## Box export helper

`scripts/bot-loader/box-export.py` runs on the Linux host with Python 3.9's standard library. The config path is the only required argument. `--account` is required and must be a lowercase slug with no spaces. `--out` is the account root and defaults to `~/.gbrain/box-export`. Point it at `<EXPORT-ROOT>/_box-export` or `<EXPORT-ROOT>/_box-export-<ACCOUNT>`. `--dry-run` prints counts and writes nothing. Each real run builds a new tree in a temp directory and swaps it into place, so every bot folder is replaced wholesale. There is no dated subfolder and no tree-level `MANIFEST.json`. The v2 tree writes a root `EXPORTED_AT` (America/New_York offset or Z; `Date.parse` handles both).

For each bot it writes `manifest.json`, `profile.json`, `memory.md` (one dated section per fact), `routines.md` (name, schedule, prompt), plus `skills/<skill>.md` and `notes/` when those sources exist. `manifest.json` records the bot name, bot id, account, an `America/New_York` export time, and the size and sha256 of every other file. Sources are not modified. Tokens, keys, passwords, `.env` files, holdings, account numbers, email addresses, street addresses, and phone numbers are left out. The same secret list as the loader applies, plus `scripts/bot-loader/export-deny.json`.

```bash
python3 scripts/bot-loader/box-export.py docs/grok/bot-loader/box-export.example.json --account account-a --dry-run
```

Copying that directory onto the share is a separate job and is not part of this checkout. The default layout is the per-bot drop above. `--fail-closed` together with `--source <slug>` writes the other contract the fail-closed readers still expect: a tree-level `EXPORTED_AT` and `MANIFEST.json`. `--source` without `--fail-closed` is refused. An export drop whose `exported_at` is outside `box_export_max_age_hours` (default 36, either direction) is skipped with `stale`.

### Entity pages

The nightly export script writes gbrain entity pages at the account root, organizing them into folders by type: bots/, machines/, models/, routines/, repos/. Each page is generated from structured data sources including bot profile.json (name, title as role, description) and routines.json (name and schedule only), export config's summary_hosts (label becomes machine page, model becomes model page with host links), and project map (repo pages with project links). Links between entities are stored as frontmatter fields: bot routines, model host, repo project. Unknown facts are omitted rather than guessed, with trip, vehicle, rental, game, subscription, storage, study and family person pages skipped entirely. Profile-only bots—those listed in the config key entity_profile_only_bots or whose profile title/description mentions finance terms—receive pages with name and role only, excluding description and routines. Privacy filtering ensures all page content passes the export's secret-line filter plus additional rules for IP addresses, tailnet names and birth dates, with any remaining violations preventing page creation. The --dry-run option outputs "dry-run entities ..." counts for preview purposes.

### Public project pages

Opt-in: set `"public_projects": true` (bundled `scripts/bot-loader/public-sources.json`) or a path string in the export config. Pages are written under `public/<group>/` (groups kidbooks, games, dev, travel, fleet) with `visibility: "world"` frontmatter, so they ingest as world-visible. The source roots are not committed: set `GBRAIN_PUBLIC_ROOT_WORKSPACE` and `GBRAIN_PUBLIC_ROOT_PERSONALGROK` (an unset root is logged as `public missing_root`). The JSON config is the audit surface: `sources[]` include globs are the allowlist; `deny_paths` (matched against the path under the base, the path with the base prefix, and the file name), `deny_page_content` (drops the whole page), `deny_line_content` (drops matching lines), `deny_groups` and the limits are the denylist; a source may carry its own `max_dropped_lines`. A built-in baseline in `public_infra.py` is merged into every config and cannot be emptied: it excludes finance-feeds paths and topics and any directory whose `profile.json`/`manifest.json` title or role is CFO or finance, redacts drive, UNC and box paths, URLs with ports, `host:port`, private hostnames, MAC, token query values, IBAN and VIN (short machine names stay on purpose), and drops SMB/share notes and port inventories. Paths that contain spaces are redacted as one `<path>` (a space continues the path only when the next word holds another separator), and port numbers written in words (`port 11500`, `ports 11436-42`, lists joined by `or`/`and`), short `host:port` forms (`host:80`, `host:22`, backticked `` `:22` ``), lowercase forward-slash drive paths (`i:/...`) and `//server/share` UNC forms are redacted too. When a `GBRAIN_PUBLIC_ROOT_*` root is unset the fleet models file is skipped as well, reported as `fleet_source: missing_root` and counted in `public missing_root sources=N`; the plan page is still written from the checked-in `fleet` config. Every line also goes through `line_drop.apply_line_drop` and the PR #16 privacy filter. A page that trips a topic rule, loses more than `max_dropped_lines` lines, fails the recheck or exceeds a cap is dropped and logged as `public dropped <path> rule=<label>` (the page text is never logged); after staging, `scan_tree` plus `public_infra.scan_tree` re-check the staged `public/` tree and exit 7 on any hit. Fleet pages come from the fleet models file (machine names and model ids only) plus the checked-in `fleet` config section. `python3 scripts/bot-loader/public_sources.py --audit` lists the scope; `--dry-run` prints the counts; `--out <scratch>` writes the pages for review; `box-export.py ... --dry-run` prints `dry-run public ...` lines.

### Per-bot staging and partial publish

box-export.py builds into a sibling staging directory `<out>.staging`. Each bot folder is written atomically (per-file temp then rename, then per-folder rename) as soon as that bot's chat map calls finish. A full run swaps staging into `<out>` in one step, keeps one previous tree in `<out>.bak`, and removes a stale `<out>.partial`.

If a run stops early (hard-stop deadline, SIGTERM, or an exception), finished bots are never lost. By default `<out>` is left untouched and finished bots are kept unpublished in `<out>.partial`. SIGTERM during the chat build stage stops the run this way; after the build stage SIGTERM terminates the process normally.

With `--ship-partial` the exporter publishes a partial tree. Finished bots come from staging. Every other bot folder and account-level entry is carried forward unchanged from the previous `<out>`. A new EXPORTED_AT is written. A root PARTIAL.json is created with fields: version, partial (true), reason, account, stamp, completed[], carried[], missing[], carried_entries[]. The secret scan runs on the composed tree first. Exit code is 6. The run log records status stopped, reason partial_shipped. If the partial publish itself fails, the exporter prints "partial publish failed (<class>)", keeps finished bots unpublished in `<out>.partial`, logs status failed reason partial_ship_failed, and exits 8. If `--ship-partial` is given but nothing can be published (no finished bot, or the secret scan refuses the tree), the message says "partial publish refused: ..." and the previous `<out>` stays.

A leftover `<out>.staging` from a killed run is moved to `<out>.partial` only if it holds at least one finished bot folder; an empty leftover is deleted and an older `<out>.partial` is kept.

### Figurines source (text only)

An optional config key `figurines` enables text export from a file share. Values are box-only; never commit real ones. Placeholder example: a JSON object with enabled true, source "smb", host "fileserver.example", share "share", path "designs", username "svc-user", password_env "SMB_PASSWORD_VAR", protocol "SMB3", timeout_s, extensions, max_depth, max_file_bytes, max_total_bytes, max_files. For tests, use source "local" with a root directory.

The exporter lists the share read-only with smbclient (cd, ls, get only). An auth file with mode 0600 is created and removed per call. Only .md, .txt, and .json files are exported per design folder into `out/figurines/<design>/...`, plus `figurines/manifest.json`. Other extensions are skipped. Files over the size cap, names that fail the name rules, non-UTF-8 or NUL files, and secret file names are skipped. Every kept file goes through `line_drop.apply_line_drop`. The staged tree goes through the normal `scan_tree` check.

If the share is unreachable, times out, smbclient is missing, or a file cannot be read, the source counts as unavailable, the previous `out/figurines` is carried forward, and the run continues. Error messages never include the host, share, or auth-file path.

`--dry-run` does not contact the SMB share. With an smb figurines source it prints "dry-run figurines: skipped (smb source is read only in a real run)"; a local source is still read.

### Follow-up required before enabling figurines or --ship-partial

The publisher (personalgrok gbrain-box-export/publish-box-export.sh) must be changed first. Its zip allowlist rejects figurines/ and PARTIAL.json (it already rejects the entity dirs bots/ and repos/ today), so it fails closed and keeps the previous release. Separately, a partial zip fails the publisher's 900 s clock_skew check because carried-forward bots keep their old manifest exported_at while the top-level EXPORTED_AT is new, even if PARTIAL.json were allowlisted. Ship the publisher change first, then enable figurines/--ship-partial.

## Nightly agent

`scripts/bot-loader/com.gbrain.bot-loader.plist` is the template. The install block renders `__BUN__`, `__REPO__`, `__HOME__`, and `__PATH__` (`~/.bun/bin:/usr/bin:/bin:/usr/sbin:/sbin` with the home directory expanded), sets `WorkingDirectory` to the repo, refuses leftover `__` placeholders, runs `plutil -lint`, then `launchctl bootout` and `launchctl bootstrap`. The calendar interval is 03:30 local. Logs are `~/Library/Logs/com.gbrain.bot-loader.log` and `~/Library/Logs/com.gbrain.bot-loader.err`.
