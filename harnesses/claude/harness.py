"""Pinned Claude Code CLI, run as root in an isolated agent VM via the proxy."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
from pathlib import Path, PurePosixPath

from pydantic import Field
from verifiers.v1 import ModelContext, Runtime, Trace
from verifiers.v1.harnesses.node import NODE_BIN_DIR, ensure_node

from openttd_seat import SeatConfig, SeatHarness, SeatPaths
from openttd_seat.store import claude_session_summary
from openttd_seat.seat import CAPTURE_TIMEOUT
from codex_cli.harvest import CAPTURE, harvest

CLAUDE_CAPTURE = CAPTURE.replace(
    '(".codex/sessions", ".codex/archived_sessions")', '(".claude/projects",)'
).replace('home / ".codex"', 'home / ".claude"').replace('codex-exec.jsonl', 'claude-exec.jsonl')


def allowed_claude_capture(name: str) -> bool:
    p = PurePosixPath(name)
    return (not p.is_absolute() and ".." not in p.parts and str(p) == name
            and (name == "claude-exec.jsonl" or (
                len(p.parts) >= 3 and p.parts[:2] == (".claude", "projects") and p.suffix == ".jsonl")))

CLAUDE_DIR = "/opt/claude-code"
CLAUDE_BIN_DIR = f"{CLAUDE_DIR}/node_modules/.bin"

INSTALL = f"""\
set -e
export PATH="{NODE_BIN_DIR}:$PATH"
mkdir -p {CLAUDE_DIR}
if [ -f {CLAUDE_DIR}/.ready ] && [ "$(cat {CLAUDE_DIR}/.ready)" = "$CLAUDE_CODE_VERSION" ]; then exit 0; fi
rm -f {CLAUDE_DIR}/.ready
npm install --prefix {CLAUDE_DIR} --no-audit --no-fund --omit=dev "@anthropic-ai/claude-code@$CLAUDE_CODE_VERSION" >/dev/null
echo "$CLAUDE_CODE_VERSION" > {CLAUDE_DIR}/.ready
"""


class ClaudeHarnessConfig(SeatConfig):
    version: str = Field(default="2.1.232", pattern=r"^[A-Za-z0-9._+-]+$")
    """Claude Code release to install, pinned (same default as verifiers' built-in)."""
    auth_mode: str = Field(default="proxy", pattern=r"^(proxy|subscription)$")
    auth_file: str = "~/.claude/.credentials.json"
    """Host Claude Code OAuth store. Only used with auth_mode=subscription."""


class ClaudeHarness(SeatHarness[ClaudeHarnessConfig]):
    APPENDS_SYSTEM_PROMPT = True

    async def setup(self, runtime: Runtime) -> None:
        await ensure_node(runtime)
        result = await runtime.run(
            ["sh", "-c", INSTALL], {**self.config.resolved_env, "CLAUDE_CODE_VERSION": self.config.version}
        )
        if result.exit_code != 0:
            raise RuntimeError(f"claude-code install failed: {(result.stderr or result.stdout).strip()[-800:]}")

    def seat_env(self, ctx: ModelContext, paths: SeatPaths, endpoint: str, secret: str) -> dict[str, str]:
        if self.config.auth_mode == "subscription":
            return {
                # Prime catalog uses dotted versions; native Anthropic IDs use hyphens.
                "ANTHROPIC_MODEL": ctx.model.rpartition("/")[2].replace(".", "-"),
                "CLAUDE_CONFIG_DIR": f"{paths.home}/.claude",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "DISABLE_AUTOUPDATER": "1",
                "IS_SANDBOX": "1",
            }
        return {
            # The proxy serves the Anthropic dialect at <endpoint minus /v1>/v1/messages.
            "ANTHROPIC_BASE_URL": endpoint.rstrip("/").removesuffix("/v1"),
            "ANTHROPIC_API_KEY": secret,
            "ANTHROPIC_MODEL": ctx.model,
            "CLAUDE_CONFIG_DIR": f"{paths.home}/.claude",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1",
            "IS_SANDBOX": "1",
        }

    def seat_files(self, ctx: ModelContext, paths: SeatPaths, endpoint: str, secret: str) -> dict[str, bytes]:
        if self.config.auth_mode == "subscription":
            auth = Path(self.config.auth_file).expanduser().read_bytes()
            oauth = json.loads(auth).get("claudeAiOauth") or {}
            if not oauth.get("accessToken") or "user:inference" not in oauth.get("scopes", []):
                raise ValueError("Claude subscription requires a Claude Code OAuth login with user:inference")
            # Official account OAuth also supports organizational subscriptions.
            # Model/seat entitlement still has to pass the real provider preflight.
            if oauth.get("subscriptionType") not in ("pro", "max", "ultra", "team", "enterprise"):
                raise ValueError("Claude subscription requires a Pro, Max, Ultra, Team or Enterprise plan")
            return {
                f"{paths.home}/.claude/.credentials.json": auth,
                f"{paths.home}/.claude.json": json.dumps({"hasCompletedOnboarding": True}).encode(),
            }
        # An existing config dir skips the first-run onboarding.
        return {f"{paths.home}/.claude/.keep": b""}

    def seat_script(self, paths: SeatPaths) -> str:
        # Non-interactive: the whole task prompt is the first user turn, permissions are
        # bounded by the isolated VM; it contains no other agent's material.
        prefix = ""
        if self.config.auth_mode == "subscription":
            prefix = (
                "unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL "
                "CLAUDE_CODE_OAUTH_TOKEN CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_VERTEX CLAUDE_CODE_USE_FOUNDRY; "
                f"chmod 700 {shlex.quote(paths.home + '/.claude')}; "
                f"chmod 600 {shlex.quote(paths.home + '/.claude/.credentials.json')}; "
            )
        return (
            prefix + f'export PATH="{CLAUDE_BIN_DIR}:{NODE_BIN_DIR}:$PATH"; '
            f"cd {shlex.quote(paths.workdir)} && cat {shlex.quote(paths.prompt_file)} | "
            f"claude -p --dangerously-skip-permissions --output-format text 2>&1"
        )

    async def session_summary(self, runtime: Runtime, paths: SeatPaths) -> dict:
        return await claude_session_summary(runtime, paths.home)

    async def cleanup(self, trace: Trace, runtime: Runtime) -> None:
        await super().cleanup(trace, runtime)
        if self.config.auth_mode != "subscription":
            return
        summary = trace.info["harness_session"]
        if "native_capture_to" in summary:
            return
        base = Path(os.environ.get("OPENTTD_RUN_DIR", "outputs")) / "raw" / "claude"
        try:
            summary["native_capture_to"] = await asyncio.wait_for(
                harvest(runtime, self.paths_for(runtime).home, trace.id, base,
                        capture=CLAUDE_CAPTURE, allowed=allowed_claude_capture), CAPTURE_TIMEOUT)
        except Exception as exc:
            summary["harvest_error"] = f"native capture failed ({type(exc).__name__})"


__all__ = ["ClaudeHarness", "ClaudeHarnessConfig"]
