# openttd-bench

Code for [OpenTTD-Bench](https://openttd-bench.pages.dev). See blogpost for implementation details, caveats, and raw trajectory data.

## Runtime topology

The supported upstream snapshot is **PrimeIntellect-ai/verifiers commit
`540f40faab8c376b85c6afa2f872683b0ed1d4d1`**.
New runs are **Prime-only**: one server VM plus one distinct VM per agent role,
managed by the environment's `ServicesSpec`. Each agent runs as root with home
`/root` and runtime workdir `/work`; isolation is by VM, not Unix user.
The private LAN is **all-to-all**, not a firewall boundary. The server enforces
company-token authorization; each agent receives only its own token. Server/admin
secrets stay on the server. Do not expose unauthenticated services or secrets on
an agent's LAN interface.

`[env.server]` is a `vf.PrimeConfig` owning the server image/resources. Role
`runtime` configs default to `python:3.12-slim-bookworm`, 1 CPU, 2 GB RAM,
5 GB disk, workdir `/work`. The migrated game configs give the server the old
shared-box resources (4 CPU, 8 GB RAM, 20 GB disk), preserving game rules and
model/harness budgets. `env.taskset.image`, `push`, and `runtime.vm` are obsolete.
Docker multi-agent execution and same-box probes explicitly fail; no local
Docker fallback is supported. Prime VM charges apply even with OAuth inference.

## Reproduction

```sh
uv sync --extra dev --frozen                  # honors the upstream Git pin
set -a; . ./.env; set +a                       # PRIME_TEAM_ID for team billing

# Local unit tests: no provisioning or inference.
PYTHONPATH=$PWD:$PWD/harnesses .venv/bin/python -m pytest tests

# real-time 10-year game (one episode; ~3 h wall at 0.75x, ~8 h at 0.25x): the launcher sets
# the idle timeout (12 h), the per-seat output-token fuse (6M: it counts reasoning tokens) and
# PYTHONPATH. Runs on Prime Intellect sandboxes. Seats, cash, loans and speed come from the
# config's [env.taskset.params] (see openttd_bench/tasks/mixed_hogex_realtime_10y.py).
CONFIG=<config_file> scripts/run_ffa_realtime_10y.sh outputs/prime-ffa-realtime-10y-promptv2-4opus55

# follow a long run: ntfy start/heartbeat/per-episode/finish notices
.venv/bin/python scripts/watch_run.py outputs/<run> --topic <ntfy topic> --pid <run pid> --heartbeat 30 --progress outputs/progress
```

Launchers invoke `vf-run @ CONFIG --output-dir OUT --run.dir vf` through
`openttd_bench.run_with_atif`. Verifiers artifacts land in `OUT/vf`; native
captures use `OUT/raw/codex/<trace.id>` and the viewer still reads
`OUT/trajectories/index.json`. Historical agentN captures remain readable.

By default, inference is billed through Prime Intellect. Custom `claude`,
`codex-prime`, `codex-cli` (ChatGPT OAuth), and `opencode-cli` (pinned fork)
harnesses retain their existing authentication and telemetry. `opencode` now
names the upstream harness; use `opencode-cli` for the historical benchmark fork.
Other upstream harnesses, including `bash`, can use the installed `ottd` client.

### Short paid acceptance test

This provisions three Prime VMs and runs two DeepSeek V4.1 Flash 1017 agents.
It exercises connectivity and isolation, not transport-building performance.

```sh
export PYTHONPATH=$PWD:$PWD/harnesses
OUT=$PWD/outputs/multisandbox-smoke
.venv/bin/python -m openttd_bench.run_with_atif "$OUT" -- \
  .venv/bin/vf-run @ configs/prime/sandbox-smoke-deepseek-v41-flash-1017.toml \
  -n 1 -r 1 -c 1 --output-dir "$OUT" --run.dir vf \
  --env.taskset.save-dir "$OUT/saves"
.venv/bin/python scripts/verify_multisandbox_run.py "$OUT"
```

The verifier checks distinct VMs, real model/tool activity, shared final state,
scoring, saved trajectories, and provider-confirmed VM/LAN teardown.

### Configs used in blogpost

**Headline run (Opus 5.5 vs. GPT-6 Astra vs. Baseline)**:
- `configs/prime/mixed-hogex-noloans-ledger-v1-075x-s101-20261013.toml`
- `configs/prime/mixed-hogex-noloans-ledger-v1-075x-s202-20261013.toml`
- `configs/prime/mixed-hogex-noloans-ledger-v1-075x-s303-20261013.toml`

**Slow clock (same matchup at 0.25x speed, ~8 h of game)**:
- `configs/prime/mixed-hogex-noloans-ledger-v1-025x-s101-20261013.toml`

**GPT models performance over time**:
- `configs/prime/oauth-sol61-vs-hogex-codex01621-ledger-v1-075x-s101-20261015.toml`
- `configs/prime/oauth-astra-vs-hogex-codex01621-ledger-v1-075x-s101-20261015.toml # GPT-6 Astra`
- `configs/prime/oauth-sol56-vs-hogex-codex01621-ledger-v1-075x-s101-20261015.toml`
- `configs/prime/gpt55-vs-hogex-codex01621-ledger-v1-075x-s101-20261018.toml`
- `configs/prime/gpt54-vs-hogex-codex01621-ledger-v1-075x-s101-20261018.toml `


## Viewer

`viewer/` reads **only ATIF**, discovering `outputs/<run>/trajectories/index.json`.
It shows per-seat scores, independently selectable subagents, reasoning, tools,
usage and harness badges. `outputs/archived/` and symlinks are skipped;
`OUTPUTS_DIR` overrides the root. Standalone ATIF JSON files can also be dropped
onto the page. See `viewer/README.md` for tests and presentation details.

```sh
cd viewer && npm install
OUTPUTS_DIR=$PWD/../outputs npm run dev -- -p 3100 -H 127.0.0.1   # dev server, loopback only
```

Bind the viewer to `127.0.0.1` when fronting it with `tailscale serve`: tailscaled itself
listens on the tailnet address for the served port, and Node's default `::` bind collides.

## License

CC0-1.0.

OpenTTD, OpenGFX, OpenSFX, RailwAI and AAAHogEx are downloaded at build time under their own licenses (mostly GPL).
### Optional FIRS economies and infrastructure maintenance

The mixed real-time experiment accepts opt-in parameters (omitted values preserve
historical vanilla worlds and hashes):

```toml
[env.taskset.params]
infrastructure_maintenance = true

[env.taskset.params.firs]
version = "5.2.0"
economy = "temperate_basic"
```

Pinned FIRS 5.2.0 profiles: `temperate_basic`, `arctic_basic`, `tropic_basic`,
`steeltown`, `in_a_hot_country`. These select FIRS economies, not map climates;
the mixed duel remains on its temperate map. Unknown versions/economies fail closed.
The pinned ECS & FIRS vehicle compatibility set is loaded after FIRS so stock
vehicles can haul the new cargos (including universal wagon/truck options).
Archives and extracted GRFs are SHA-256 verified; exact GRF IDs, content MD5s,
parameters and engine-observed cargo tables are recorded in each world.

FIRS worlds explicitly use **manual cargo distribution**, not CargoDist. The prompt,
Python cargo constants, client docs and delivery monitors use the selected economy's
cargo IDs; startup fails if the running engine disagrees. `rail.engines` and
`road.engines` expose `refit_cargos` labels. Industry input/output and production
inspection works with the new tables. Only FIRS 5.2.0 is currently qualified; adding
another release requires pinned resources and freshly measured cargo profiles.

Maintenance uses standard OpenTTD rates, no additional base-cost multipliers, with
inflation disabled. It is an ongoing operating expense, not a construction charge.
`inspect.company().infrastructure_maintenance` reports enabled state, monthly costs
by category and their total for your company (hidden for rivals). Costs grow with
the infrastructure built; there is no fixed per-company surcharge.

Config: `configs/prime/oauth-sol61-vs-hogex-firs-maintenance-075x-s101-20261117.toml`.
Offline qualification (fresh worlds, no model inference):

```sh
.venv/bin/python scripts/verify_firs_profiles.py --install PATH_TO_OPENTTD_INSTALL \
  --out outputs/firs-qualification
```

This branch is based on pre-CargoDist `main`; its Codex code-mode companion and
missing-scenario import fixes are independent runtime repairs, not CargoDist features.
