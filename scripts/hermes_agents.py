#!/usr/bin/env python3
"""hermes-team-admin: manage Hermes agents (profiles) from the command line. No clicking.

Uses only Hermes's own commands (`hermes profile ...`, `hermes config ...`,
`hermes cron ...`) and the RUNNING gateway through Hermes's own client
(profiles.list, profiles.configure, profiles.set_asset, profiles.get_asset and
the groups.* methods in hermes_rooms.py). It never reads or writes a database
file, never starts or restarts the gateway, and changes nothing inside Hermes's
own code.

Usage:
  hermes_agents.py list
  hermes_agents.py show <agent>
  hermes_agents.py create <name> --title "T" --description "D" --soul FILE [--knowledge FILE]
                          [--template AGENT] [--model NAME] [--effort low|medium|high]
                          [--keys provider|none|all] [--keep-keys NAME,NAME]
                          [--skills a,b] [--memory FILE] [--cwd DIR] [--job TEXT] [--works-in TEXT]
                          [--handoff "line for the main agent's SOUL.md"] [--no-handoff]
  hermes_agents.py ask <agent> "<question>"
  hermes_agents.py rename <old> <new> [--title "T"] [--keep-folder] [--dry-run]
  hermes_agents.py picture <agent> <image file>      |  picture <agent> --clear
  hermes_agents.py look <agent> [--title T] [--description D] [--shape orb:N[:inv]] [--color #rrggbb]
  hermes_agents.py handoff list | add <agent> [--description D] [--line TEXT] | remove <agent>
  hermes_agents.py delete <agent> --yes [--keep-folder]

Every change is backed up first under ~/.hermes/backups/team-admin/agents/<time>-<action>/
and written to ~/.hermes/team/admin-log.md.

Keys: Hermes copies the API keys of the agent a new one is made from. `create`
then keeps only model-provider keys (so the new agent can answer) and removes
the rest. It prints key NAMES only, never a value. `--keys none` keeps nothing;
`--keys all` keeps everything Hermes copied.

Project: https://github.com/4ndychu/hermes-team-admin  (MIT)
"""
from __future__ import annotations

import argparse
import base64
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermes_rooms as rooms  # noqa: E402  (shared gateway connection, admin log, room helpers)

HERMES_DIR = rooms.HERMES_DIR
TEAM_DIR = rooms.TEAM_DIR
TEAM_FILE = os.path.join(TEAM_DIR, "TEAM.md")
TEAM_TABLE_HEAD = ["| Agent | Job | Model | Works in |", "|---|---|---|---|"]
TEAM_HEADER = ("# Team\n\nOne row per agent. Kept up to date by hermes-team-admin.\n\n"
               + "\n".join(TEAM_TABLE_HEAD) + "\n")
MAIN_SOUL = os.path.join(HERMES_DIR, "SOUL.md")
ROUTES_KEY = "delegation.backends.profile_routes.profiles"
HANDOFF_HEAD = "## Team hand-offs"  # heading this tool keeps its lines under in the main agent's SOUL.md
SKILL_NAME = "hermes-team-admin"    # this skill: stays with the main agent, never copied into a new agent
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SECRET_DIRS = ("credentials", "mcp-tokens")
SECRET_FILES = ("auth.json",)
KEY_POLICIES = ("provider", "none", "all")
# Model-provider credentials: what a new agent needs in order to answer at all. Under the default key
# policy ("provider") every other key a clone brings (service keys, tool keys, webhooks) is removed.
# Cloud-account keys such as AWS_* are left out on purpose: name them with --keep-keys if you need them.
PROVIDER_KEY_NAMES = frozenset("""
AI_GATEWAY_API_KEY AI_GATEWAY_BASE_URL ALIBABA_CODING_PLAN_API_KEY ALIBABA_CODING_PLAN_BASE_URL
ANTHROPIC_API_KEY ANTHROPIC_BASE_URL ANTHROPIC_TOKEN ARCEEAI_API_KEY ARCEE_BASE_URL
AZURE_FOUNDRY_API_KEY AZURE_FOUNDRY_BASE_URL AZURE_OPENAI_API_KEY AZURE_OPENAI_ENDPOINT BEDROCK_BASE_URL
CEREBRAS_API_KEY CLAUDE_CODE_OAUTH_TOKEN COHERE_API_KEY COMMANDCODE_API_KEY COMMANDCODE_BASE_URL
COPILOT_GITHUB_TOKEN DASHSCOPE_API_KEY DASHSCOPE_BASE_URL DEEPINFRA_API_KEY DEEPINFRA_BASE_URL
DEEPSEEK_API_KEY DEEPSEEK_BASE_URL FIREWORKS_API_KEY GEMINI_API_KEY GLM_API_KEY GLM_BASE_URL
GMI_API_KEY GMI_BASE_URL GOOGLE_API_KEY GROQ_API_KEY HERMES_QWEN_BASE_URL HF_BASE_URL HF_TOKEN
KILOCODE_API_KEY KILOCODE_BASE_URL KIMI_API_KEY KIMI_BASE_URL KIMI_CN_API_KEY KIMI_CODING_API_KEY
LM_API_KEY LM_BASE_URL MINIMAX_API_KEY MINIMAX_BASE_URL MINIMAX_CN_API_KEY MINIMAX_CN_BASE_URL
MISTRAL_API_KEY NEBIUS_API_KEY NEBIUS_BASE_URL NEBIUS_TOKEN_FACTORY_API_KEY NOUS_API_KEY NOVITA_API_KEY
NOVITA_BASE_URL NVIDIA_API_KEY NVIDIA_BASE_URL OLLAMA_API_KEY OLLAMA_BASE_URL OPENAI_API_KEY
OPENAI_BASE_URL OPENCODE_GO_API_KEY OPENCODE_GO_BASE_URL OPENCODE_ZEN_API_KEY OPENCODE_ZEN_BASE_URL
OPENROUTER_API_KEY OPENROUTER_BASE_URL PERPLEXITY_API_KEY STEPFUN_API_KEY STEPFUN_BASE_URL
TOGETHER_API_KEY TOKENHUB_API_KEY TOKENHUB_BASE_URL TOKENPLAN_API_KEY TOKENPLAN_BASE_URL
UPSTAGE_API_KEY UPSTAGE_BASE_URL XAI_API_KEY XAI_BASE_URL XIAOMI_API_KEY XIAOMI_BASE_URL
ZAI_API_KEY ZAI_BASE_URL
""".split())
MAX_AVATAR_BYTES = 2_000_000
STEPS: list[str] = []


def done(text: str) -> None:
    STEPS.append(text)
    print(f"  ok: {text}")


def profile_dir(name: str) -> str:
    return HERMES_DIR if name == "default" else os.path.join(HERMES_DIR, "profiles", name)


def agent_exists(name: str) -> bool:
    return name == "default" or os.path.isdir(profile_dir(name))


def hermes(*args: str, profile: str | None = None, timeout: int = 600, check: bool = True) -> str:
    """Run one `hermes` command and return what it printed."""
    launcher = shutil.which("hermes")
    if not launcher:
        sys.exit("BLOCKED: `hermes` is not on PATH.")
    cmd = [launcher] + (["-p", profile] if profile else []) + list(args)
    res = subprocess.run(cmd, cwd=os.path.expanduser("~"), capture_output=True, text=True, timeout=timeout,
                         stdin=subprocess.DEVNULL)
    out = (res.stdout or "") + (res.stderr or "")
    if check and res.returncode != 0:
        sys.exit(f"FAILED: `hermes {' '.join(cmd[1:])}` exited {res.returncode}:\n{out.strip()[-1500:]}")
    return out


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    if os.path.exists(path):
        shutil.copymode(path, tmp)
    os.replace(tmp, path)


def new_backup_dir(action: str) -> str:
    path = os.path.join(rooms.BACKUP_ROOT, "agents", f"{rooms.stamp()}-{action}")
    os.makedirs(path, exist_ok=True)
    return path


def keep_copy(path: str, bdir: str) -> None:
    """Copy one file into the backup folder (named after its path under ~/.hermes)."""
    if not os.path.isfile(path):
        return
    rel = os.path.relpath(path, HERMES_DIR).replace(os.sep, "__")
    target = os.path.join(bdir, "files", rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if not os.path.exists(target):
        shutil.copy2(path, target)


def env_key_names(path: str) -> list[str]:
    """Names (never values) of the KEY=value lines in a .env file."""
    if not os.path.isfile(path):
        return []
    return [m.group(1) for line in read(path).splitlines()
            if (m := re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line))]


def _first(out: str) -> str:
    """First line of what a `hermes config get` printed."""
    lines = out.strip().splitlines()
    return lines[0].strip() if lines else ""


def _quote_left_open(value: str) -> str | None:
    """The quote character a KEY=value line leaves open (a multi-line value), else None."""
    value = value.strip()
    if value[:1] not in ("'", '"'):
        return None
    return None if re.search(rf"(?<!\\){value[0]}", value[1:]) else value[0]


def scrub_env(path: str, policy: str, keep_extra: set[str]) -> tuple[list[str], list[str]]:
    """Apply the key policy to a NEW agent's .env. Returns (kept names, removed names); never a value.

    provider: keep model-provider keys and the names in keep_extra, remove everything else.
    none:     keep only the names in keep_extra.
    all:      leave the file as Hermes wrote it.
    """
    if policy == "all" or not os.path.isfile(path):
        return env_key_names(path), []
    allowed = (PROVIDER_KEY_NAMES if policy == "provider" else frozenset()) | keep_extra
    kept, removed, out = [], [], []
    open_quote, keeping = None, True
    for line in read(path).split("\n"):
        if open_quote:  # inside a multi-line quoted value: follow the key it belongs to
            if keeping:
                out.append(line)
            if re.search(rf"(?<!\\){open_quote}", line):
                open_quote = None
            continue
        match = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", line)
        if not match:
            out.append(line)
            continue
        keeping = match.group(1) in allowed
        (kept if keeping else removed).append(match.group(1))
        if keeping:
            out.append(line)
        open_quote = _quote_left_open(match.group(2))
    write(path, "\n".join(out))
    return kept, removed


# ── gateway helpers ───────────────────────────────────────────────────────────────────────────

def gateway(work):
    """Run one piece of async work against the gateway and return its result."""
    box = {}

    async def runner(gw):
        box["value"] = await work(gw)

    rooms.run_with_gateway(runner)
    return box.get("value")


async def _profile_rows(gw) -> list[dict]:
    return (await gw.call("profiles.list", include_sessions=False)).get("profiles") or []


async def _bot_meta(gw, name: str) -> dict:
    row = next((r for r in await _profile_rows(gw) if r.get("name") == name), None)
    if row is None:
        sys.exit(f"REFUSED (not sent): the gateway does not list an agent named '{name}'.")
    meta = (row.get("ui_meta") or {}).get("hermes-bots")
    return dict(meta) if isinstance(meta, dict) else {}


async def _set_bot_meta(gw, name: str, changes: dict, description: str | None = None,
                        drop: tuple[str, ...] = ()) -> dict:
    """Merge `changes` into the agent's app card (ui_meta 'hermes-bots') and read it back."""
    meta = await _bot_meta(gw, name)
    meta.update(changes)
    for key in ("image", "chat", "pet") + tuple(drop):  # picture data never rides ui_meta; it goes through set_asset
        meta.pop(key, None)
    params = {"name": name, "ui_meta": {"hermes-bots": meta}}
    if description is not None:
        params["description"] = description
    await gw.call("profiles.configure", **params)
    now = await _bot_meta(gw, name)
    wrong = [k for k, v in changes.items() if now.get(k) != v]
    if wrong:
        sys.exit(f"UNCONFIRMED: the gateway answered, but these fields did not stick for '{name}': {wrong}")
    return now


# ── text sweeps ───────────────────────────────────────────────────────────────────────────────

def sweep_files() -> list[str]:
    """Every text file that can name an agent: team notes, SOUL files and memory."""
    patterns = [os.path.join(TEAM_DIR, "*.md"), MAIN_SOUL,
                os.path.join(HERMES_DIR, "profiles", "*", "SOUL.md"),
                os.path.join(HERMES_DIR, "memories", "*.md"),
                os.path.join(HERMES_DIR, "profiles", "*", "memories", "*.md")]
    found: list[str] = []
    for pattern in patterns:
        for path in sorted(glob.glob(pattern, recursive=True)):
            if os.path.isfile(path) and path != rooms.LOG_PATH and path not in found:
                found.append(path)
    return found


def rename_rules(old: str, new: str, move_folder: bool) -> list[tuple[re.Pattern, str]]:
    o = re.escape(old)
    rules = [(re.compile(rf"(?<![\w@.-])@{o}(?![\w-])"), f"@{new}"),
             (re.compile(rf"(profiles/){o}(?![\w.-])"), rf"\g<1>{new}"),
             (re.compile(rf"((?:-p|--profile)[ =]){o}(?![\w.-])"), rf"\g<1>{new}")]
    if move_folder:
        rules.append((re.compile(rf"({re.escape(os.path.basename(TEAM_DIR))}/){o}(?![\w.-])"), rf"\g<1>{new}"))
    return rules


def apply_rules(text: str, rules) -> tuple[str, int]:
    count = 0
    for pattern, repl in rules:
        text, n = pattern.subn(repl, text)
        count += n
    return text, count


def bare_mentions(name: str, limit: int = 30) -> list[str]:
    """Lines that still say the name as a plain word (not @name, not a path). For a human read."""
    pattern = re.compile(rf"(?<![\w@/.-]){re.escape(name)}(?![\w-])", re.IGNORECASE)
    hits: list[str] = []
    for path in sweep_files():
        for i, line in enumerate(read(path).splitlines(), 1):
            if pattern.search(line):
                hits.append(f"{path.replace(os.path.expanduser('~'), '~')}:{i}: {line.strip()[:110]}")
                if len(hits) >= limit:
                    return hits
    return hits


def cron_files() -> list[tuple[str, str]]:
    """(profile, jobs.json path) for the main agent and every agent that has routines."""
    found = [("default", os.path.join(HERMES_DIR, "cron", "jobs.json"))]
    for path in sorted(glob.glob(os.path.join(HERMES_DIR, "profiles", "*", "cron", "jobs.json"))):
        found.append((path.split(os.sep)[-3], path))
    return [(p, f) for p, f in found if os.path.isfile(f)]


def cron_changes(rules, old_new: tuple[str, str] | None = None) -> list[dict]:
    """Routines whose name or prompt names the agent. Read-only: edits go through `hermes cron edit`."""
    changes = []
    for profile, path in cron_files():
        try:
            data = json.loads(read(path))
        except (OSError, ValueError):
            continue
        for job in (data.get("jobs") if isinstance(data, dict) else data) or []:
            prompt, n1 = apply_rules(str(job.get("prompt") or ""), rules)
            name, n2 = apply_rules(str(job.get("name") or ""), rules)
            # Where the routine posts: bot-chat:<agent> or room:<id>@<agent>.
            deliver = job.get("deliver")
            new_deliver = None
            if isinstance(deliver, str) and old_new:
                old, new = old_new
                if deliver == f"bot-chat:{old}":
                    new_deliver = f"bot-chat:{new}"
                elif deliver.startswith("room:") and deliver.endswith(f"@{old}"):
                    new_deliver = deliver[: -len(old)] + new
            if n1 or n2 or new_deliver:
                changes.append({"profile": profile, "id": job.get("id"), "label": job.get("name"),
                                "prompt": prompt if n1 else None, "name": name if n2 else None,
                                "deliver": new_deliver})
    return changes


# ── roster file, main agent's SOUL, hand-off list ────────────────────────────────────────────────────

def _cell(text) -> str:
    """One table cell: no pipes or line breaks, so a description cannot break the roster table."""
    return str(text).replace("|", "/").replace("\n", " ").strip()


def team_add_row(row: str) -> None:
    """Add one row to the roster (TEAM.md), making the file or its table if they are missing."""
    text = read(TEAM_FILE) if os.path.isfile(TEAM_FILE) else TEAM_HEADER
    lines = text.rstrip("\n").split("\n")
    table = [i for i, line in enumerate(lines) if line.startswith("|")]
    if not table:
        lines += ["", *TEAM_TABLE_HEAD]
        table = [len(lines) - 2]
    last = table[0]
    while last + 1 < len(lines) and lines[last + 1].startswith("|"):
        last += 1
    lines.insert(last + 1, row)
    write(TEAM_FILE, "\n".join(lines) + "\n")


def team_remove_row(name: str) -> int:
    if not os.path.isfile(TEAM_FILE):
        return 0
    lines = read(TEAM_FILE).split("\n")
    kept = [line for line in lines if not (line.startswith("|") and f"(@{name})" in line)]
    if len(kept) != len(lines):
        write(TEAM_FILE, "\n".join(kept))
    return len(lines) - len(kept)


def team_retitle(name: str, title: str) -> int:
    """Change the label in the agent's roster row: | Old Title (@name) | -> | New Title (@name) |."""
    if not os.path.isfile(TEAM_FILE):
        return 0
    text = read(TEAM_FILE)
    new_text, n = re.subn(rf"(?m)^\| [^|\n]*? \(@{re.escape(name)}\) \|",
                          lambda m: f"| {_cell(title)} (@{name}) |", text)
    if n:
        write(TEAM_FILE, new_text)
    return n


def soul_add_handoff(line: str) -> None:
    """Add one hand-off line to the main agent's SOUL.md, under HANDOFF_HEAD (made at the end if missing)."""
    text = read(MAIN_SOUL) if os.path.isfile(MAIN_SOUL) else ""
    bullet = f"- {line.strip()}"
    lines = text.split("\n")
    head = next((i for i, row in enumerate(lines) if row.strip() == HANDOFF_HEAD), None)
    if head is None:
        gap = "" if not text.strip() else ("\n" if text.endswith("\n") else "\n\n")
        write(MAIN_SOUL, (text if text.strip() else "") + gap + f"{HANDOFF_HEAD}\n\n{bullet}\n")
        return
    end = head + 1
    while end < len(lines) and not lines[end].startswith("#"):
        end += 1
    last = end - 1
    while last > head and not lines[last].strip():
        last -= 1
    lines[last + 1:last + 1] = ["", bullet] if last == head else [bullet]
    write(MAIN_SOUL, "\n".join(lines))


def soul_remove_handoff(name: str) -> int:
    """Remove the main agent's hand-off lines that name only this agent. Lines naming several agents stay.
    When that empties the HANDOFF_HEAD section, the heading goes too, so the file reads as it did before."""
    if not os.path.isfile(MAIN_SOUL):
        return 0
    lines = read(MAIN_SOUL).split("\n")
    kept, removed = [], 0
    for i, line in enumerate(lines):
        tags = set(re.findall(r"(?<![\w@.-])@([a-z0-9_-]+)", line))
        if line.lstrip().startswith("- ") and tags == {name}:
            removed += 1
            blank_above = bool(kept) and not kept[-1].strip()
            blank_below = i + 1 < len(lines) and not lines[i + 1].strip()
            if blank_above and blank_below:
                kept.pop()  # do not leave two blank lines where the line was
            continue
        kept.append(line)
    if not removed:
        return 0
    head = next((i for i, row in enumerate(kept) if row.strip() == HANDOFF_HEAD), None)
    if head is not None:
        end = head + 1
        while end < len(kept) and not kept[end].strip():
            end += 1
        if end == len(kept) or kept[end].startswith("#"):  # nothing left under the heading
            del kept[head:end]
    write(MAIN_SOUL, "\n".join(kept))
    return removed


def _routes_read(profile: str) -> list[dict] | None:
    """The hand-off list in one agent's config.yaml. [] when it is not set, None when it cannot be read."""
    out = hermes("config", "get", "--json", ROUTES_KEY, profile=profile, check=False)
    start = out.find("[")
    if start < 0:
        return []
    try:
        value = json.JSONDecoder().raw_decode(out[start:])[0]
    except ValueError:
        return None
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else None


def routes_get() -> list[dict]:
    value = _routes_read("default")
    if value is None:
        sys.exit(f"FAILED: could not read the hand-off list from config ({ROUTES_KEY}).")
    return value


def routes_set(entries: list[dict], bdir: str) -> None:
    keep_copy(os.path.join(HERMES_DIR, "config.yaml"), bdir)
    hermes("config", "set", ROUTES_KEY, json.dumps(entries), profile="default")
    if [e.get("name") for e in routes_get()] != [e.get("name") for e in entries]:
        sys.exit("UNCONFIRMED: the hand-off list in config.yaml does not read back as written.")


# ── commands ──────────────────────────────────────────────────────────────────────────────────

def models() -> dict[str, str]:
    """Agent name -> model, read from `hermes profile list`."""
    found = {}
    for line in hermes("profile", "list", profile="default", check=False).splitlines():
        parts = line.replace("◆", " ").split()
        if len(parts) >= 3 and NAME_RE.match(parts[0]) and parts[2] in ("running", "stopped", "—", "-"):
            found[parts[0]] = parts[1]
    return found


def cmd_list(args) -> None:
    rows = gateway(_profile_rows)
    model = models()
    for row in rows:
        meta = (row.get("ui_meta") or {}).get("hermes-bots") or {}
        print(f"{row.get('name'):<14} {str(meta.get('title') or ''):<20} model {model.get(row.get('name'), '?'):<18} "
              f"picture {'yes' if row.get('has_avatar') else 'no'}")


def cmd_show(args) -> None:
    name = _agent(args.agent)
    row = next((r for r in gateway(_profile_rows) if r.get("name") == name), None)
    if row is None:
        sys.exit(f"The gateway does not list an agent named '{name}'.")
    meta = (row.get("ui_meta") or {}).get("hermes-bots") or {}
    print(f"name:        {name}")
    print(f"title:       {meta.get('title') or '(none)'}")
    print(f"description: {row.get('description') or '(none)'}")
    print(f"model:       {models().get(name, '?')}")
    print(f"picture:     {'uploaded file' if row.get('has_avatar') else 'no file'}; "
          f"shape {meta.get('shape') or '(default)'}, colour {meta.get('color') or '(default)'}, "
          f"kind {meta.get('imageKind') or '(default)'}")
    print(f"folder:      {profile_dir(name)}")
    in_rooms = [r.get("name") for r in gateway(rooms._all_rooms) if name in rooms._local_profiles(r)]
    print(f"rooms:       {', '.join(in_rooms) or '(none)'}")
    print(f"hand-off:    {'on the list' if any(e.get('name') == name for e in routes_get()) else 'not on the list'}")


def _agent(raw: str) -> str:
    name = raw.strip().lstrip("@").lower()
    name = "default" if name in rooms.MAIN_ALIASES else name
    if not agent_exists(name):
        sys.exit(f"REFUSED: there is no agent named '{name}'.")
    return name


def cmd_create(args) -> None:
    name = args.name.strip().lstrip("@").lower()
    if not NAME_RE.match(name) or name in rooms.MAIN_ALIASES:
        sys.exit(f"REFUSED: '{name}' is not a usable agent name (lowercase letters, numbers, - and _).")
    if agent_exists(name):
        sys.exit(f"REFUSED: an agent named '{name}' already exists.")
    for path in (args.soul, args.knowledge, args.memory):
        if path and (not os.path.isfile(os.path.expanduser(path)) or not read(os.path.expanduser(path)).strip()):
            sys.exit(f"REFUSED: {path} is missing or empty.")
    soul_src = os.path.expanduser(args.soul)
    know_src = os.path.expanduser(args.knowledge) if args.knowledge else None
    template = (args.template or "default").strip().lstrip("@").lower()
    template = "default" if template in rooms.MAIN_ALIASES else template
    if not agent_exists(template):
        sys.exit(f"REFUSED: template agent '{template}' does not exist. See: hermes_agents.py list")
    keep_extra = {k.strip() for k in (args.keep_keys or "").split(",") if k.strip()}
    if template != "default" and args.keys != "all":
        # A named agent's own logins would be copied with it. The main agent's are shared, not copied.
        held = [p for p in SECRET_FILES + SECRET_DIRS if os.path.lexists(os.path.join(profile_dir(template), p))]
        if held:
            sys.exit(f"REFUSED: template '{template}' has logins of its own ({', '.join(held)}) and a copy would "
                     "carry them. Use another template, or pass --keys all to accept the copy.")
    library = {os.path.basename(os.path.dirname(p)): os.path.dirname(p)
               for p in glob.glob(os.path.join(HERMES_DIR, "skills", "**", "SKILL.md"), recursive=True)}
    skills = [s.strip() for s in (args.skills or "").split(",") if s.strip()]
    missing = [s for s in skills if s not in library]
    if missing:
        sys.exit(f"REFUSED: these skills are not in ~/.hermes/skills: {missing}")
    know_dir = os.path.join(TEAM_DIR, name)
    know_path = os.path.join(know_dir, "knowledge.md")
    if know_src and os.path.exists(know_path):
        sys.exit(f"REFUSED: {know_path} already exists. Move it away first.")

    bdir = new_backup_dir(f"create-{name}")
    for path in (TEAM_FILE, MAIN_SOUL):
        keep_copy(path, bdir)
    print(f"Creating agent '{name}' from template '{template}' (backup folder {bdir})")

    # Run the create AS the template agent (-p <template> ... --clone). Hermes copies API keys from the
    # profile the command is launched from, so this keeps the copy to the template's own keys.
    hermes("profile", "create", name, "--clone", "--no-alias",
           "--description", args.description, profile=template)
    pdir = profile_dir(name)
    if not os.path.isdir(pdir):
        sys.exit(f"FAILED: `hermes profile create` returned, but {pdir} does not exist.")
    done(f"profile created at {pdir}")

    # Key policy. Hermes itself leaves messaging-bot tokens out of a copy; this decides the rest.
    env_path = os.path.join(pdir, ".env")
    kept, removed = scrub_env(env_path, args.keys, keep_extra)
    if args.keys == "all":
        stray, extra = [], []
    else:
        allowed = (PROVIDER_KEY_NAMES if args.keys == "provider" else frozenset()) | keep_extra
        stray = [k for k in env_key_names(env_path) if k not in allowed]
        extra = [p for p in SECRET_FILES + SECRET_DIRS if os.path.lexists(os.path.join(pdir, p))]
    if stray or extra:
        # The profile is seconds old and holds nothing but the copy: remove it so no secret stays behind.
        hermes("profile", "delete", "-y", name, profile="default", check=False)
        gone = not os.path.isdir(pdir)
        rooms.log_action("agent create STOPPED", f"@{name}: the copy held secrets that --keys {args.keys} "
                         f"does not allow (.env key names: {stray}; files: {extra}); profile "
                         f"{'deleted again' if gone else 'NOT deleted, remove it by hand'}", bdir)
        sys.exit(f"STOPPED: the copy held secrets that --keys {args.keys} does not allow "
                 f"(.env key names: {stray}; files: {extra}). "
                 + ("It was deleted again. Nothing else was set up." if gone
                    else f"Deleting it FAILED: remove {pdir} now."))
    done(f"keys, policy '{args.keys}' (names only): kept {', '.join(kept) or 'none'}; "
         f"removed {', '.join(removed) or 'none'}")

    # What a copy of the main agent must not carry: this skill (only the main agent manages the team)
    # and the main agent's own hand-off list.
    for skill_md in glob.glob(os.path.join(pdir, "skills", "**", "SKILL.md"), recursive=True):
        folder = os.path.dirname(skill_md)
        if not os.path.isdir(folder):
            continue
        if os.path.basename(folder) == SKILL_NAME or re.search(rf"(?m)^name:\s*{SKILL_NAME}\s*$", read(skill_md)[:600]):
            shutil.rmtree(folder)
            done(f"left out of the new agent: the {SKILL_NAME} skill")
    if _routes_read(name):
        hermes("config", "set", ROUTES_KEY, "[]", profile=name, check=False)
        if _routes_read(name):
            print(f"  note: the new agent still carries the template's hand-off list; clear {ROUTES_KEY} in its config.yaml")
        else:
            done("left out of the new agent: the template's hand-off list")

    home = os.path.expanduser("~")
    write(os.path.join(pdir, "SOUL.md"), read(soul_src).rstrip("\n") + "\n")
    done("SOUL.md written")
    os.makedirs(know_dir, exist_ok=True)
    shown = know_path.replace(home, "~")
    if know_src:
        write(know_path, read(know_src).rstrip("\n") + "\n")
        done(f"knowledge file written to {shown}")
    if args.memory:
        memory = read(os.path.expanduser(args.memory)).rstrip("\n") + "\n"
    else:
        notes = []
        if know_src:
            notes.append(f"START HERE: your facts are in {shown}. Read it before you answer. It holds facts only. "
                         "Anything it lists as unknown is unknown: say so, never guess.")
        notes.append(f"Team: you are @{name}. The main agent (@hermes) hands you work. "
                     f"Team roster: {TEAM_FILE.replace(home, '~')}.")
        memory = "\n§\n".join(notes) + "\n"
    write(os.path.join(pdir, "memories", "MEMORY.md"), memory)
    done("memory written" + (" (points at the knowledge file)" if know_src and not args.memory else ""))

    cwd = os.path.abspath(os.path.expanduser(args.cwd)) if args.cwd else know_dir
    if args.model:
        hermes("config", "set", "model.default", args.model, profile=name)
    effort = args.effort
    if effort:
        out = hermes("config", "set", "agent.reasoning_effort", effort, profile=name, check=False)
        if "✓" not in out:
            hermes("config", "set", "--force", "agent.reasoning_effort", effort, profile=name)
    hermes("config", "set", "terminal.cwd", cwd, profile=name)
    got = _first(hermes("config", "get", "model.default", profile=name, check=False))
    provider = _first(hermes("config", "get", "model.provider", profile=name, check=False))
    if args.model and got != args.model:
        sys.exit(f"UNCONFIRMED: model.default reads back as '{got}', not '{args.model}'.")
    done(f"model {got or '(not set)'} on provider {provider or '(not set)'}"
         + (f", effort {effort}" if effort else " (effort as in the template)") + f", works in {cwd}")

    # Page reading (web_extract): with no backend set it fails. Give the agent the main agent's setting.
    main_web = _first(hermes("config", "get", "web.extract_backend", profile="default", check=False))
    agent_web = _first(hermes("config", "get", "web.extract_backend", profile=name, check=False))
    if re.fullmatch(r"[a-z0-9_-]+", main_web or "") and agent_web != main_web:
        hermes("config", "set", "web.extract_backend", main_web, profile=name)
        agent_web = _first(hermes("config", "get", "web.extract_backend", profile=name, check=False))
    done("page reading backend: "
         + (agent_web if re.fullmatch(r"[a-z0-9_-]+", agent_web or "") else "none set (same as the main agent)"))

    added = []
    for skill in skills:
        rel = os.path.relpath(library[skill], os.path.join(HERMES_DIR, "skills"))
        target = os.path.join(pdir, "skills", rel)
        if not os.path.exists(target):
            shutil.copytree(library[skill], target)
            added.append(skill)
    total = len(glob.glob(os.path.join(pdir, "skills", "**", "SKILL.md"), recursive=True))
    done(f"skills: {total} in the agent (the template's set"
         + (f" plus {', '.join(added)}" if added else "") + ")")

    async def card(gw):
        return await _set_bot_meta(gw, name, {"title": args.title, "description": args.description,
                                              "created": int(time.time() * 1000)}, description=args.description)
    gateway(card)
    done(f"app card set: title '{args.title}' and description")

    label = (got or "?") + (f", {effort} effort" if effort else "")
    works_in = args.works_in or f"`{cwd.replace(home, '~')}`"
    team_add_row(f"| {_cell(args.title)} (@{name}) | {_cell(args.job or args.description)} | {_cell(label)} | "
                 f"{_cell(works_in)} |")
    done(f"row added to the roster ({TEAM_FILE.replace(home, '~')})")

    if not args.no_handoff:
        entries = [e for e in routes_get() if e.get("name") != name]
        entries.append({"name": name, "description": args.description})
        routes_set(entries, bdir)
        line = args.handoff or f"{args.title} work goes to @{name}."
        if f"@{name}" not in line:
            line += f" (@{name})"
        soul_add_handoff(line)
        done("hand-off: added to the delegation list in config.yaml and to the main agent's SOUL.md")

    rooms.log_action("agent create", f"@{name} ('{args.title}', {label}, template {template}, keys '{args.keys}'); "
                     + (f"knowledge {shown}; " if know_src else "")
                     + ("on the hand-off list" if not args.no_handoff else "not on the hand-off list"), bdir)
    print(f"Created @{name}. Test it: hermes_agents.py ask {name} \"<a question it should be able to answer>\"")
    print(f"Backup: {bdir}")


def cmd_ask(args) -> None:
    name = _agent(args.agent)
    out = hermes("chat", "-Q", "-q", args.question, profile=name, timeout=900)
    print(out.strip())


def cmd_rename(args) -> None:
    old = _agent(args.old)
    new = args.new.strip().lstrip("@").lower()
    if old == "default":
        sys.exit("REFUSED: the main agent's profile is 'default' and cannot be renamed. Its title can: look default --title.")
    if not NAME_RE.match(new) or new in rooms.MAIN_ALIASES:
        sys.exit(f"REFUSED: '{new}' is not a usable agent name (lowercase letters and numbers).")
    if agent_exists(new):
        sys.exit(f"REFUSED: an agent named '{new}' already exists.")
    old_folder, new_folder = os.path.join(TEAM_DIR, old), os.path.join(TEAM_DIR, new)
    move_folder = os.path.isdir(old_folder) and not args.keep_folder
    if move_folder and os.path.exists(new_folder):
        sys.exit(f"REFUSED: {new_folder} already exists. Move it away, or pass --keep-folder.")
    rules = rename_rules(old, new, move_folder)

    in_rooms = [r for r in gateway(rooms._all_rooms) if old in rooms._local_profiles(r)]
    mixed = [r.get("name") for r in in_rooms if rooms._remote_members(r)]
    if mixed:
        sys.exit(f"REFUSED (nothing changed): these rooms have members from another machine, which this tool "
                 f"cannot keep when it rewrites a roster: {mixed}. Take @{old} out of them in the desktop app first.")
    plan = [(p, n) for p in sweep_files() if (n := apply_rules(read(p), rules)[1])]
    jobs = cron_changes(rules, (old, new))
    routes = routes_get()
    on_list = any(e.get("name") == old for e in routes)

    if args.dry_run:
        print(f"DRY RUN, nothing changed. Renaming @{old} to @{new} would:")
        print(f"  run: hermes profile rename {old} {new}")
        print(f"  rooms to update: {[r.get('name') for r in in_rooms] or 'none'}")
        print(f"  move folder {old_folder} -> {new_folder}: {'yes' if move_folder else 'no'}")
        for path, n in plan:
            print(f"  {n:>3} change(s) in {path.replace(os.path.expanduser('~'), '~')}")
        for job in jobs:
            print(f"  routine {job['id']} ({job['label']}) in profile {job['profile']}: "
                  + ", ".join(k for k in ("name", "prompt", "deliver") if job[k] is not None))
        print(f"  hand-off list in config.yaml: {'rename the entry' if on_list else 'not on the list'}")
        for hit in bare_mentions(old):
            print(f"  plain-word mention left for a human read: {hit}")
        return

    bdir = new_backup_dir(f"rename-{old}-to-{new}")
    print(f"Renaming @{old} to @{new} (backup folder {bdir})")
    hermes("profile", "export", "-o", os.path.join(bdir, f"{old}.tar.gz"), old, profile="default")
    for path, _ in plan:
        keep_copy(path, bdir)
    for _, path in cron_files():
        keep_copy(path, bdir)
    keep_copy(os.path.join(HERMES_DIR, "config.yaml"), bdir)
    done("backup taken: whole agent exported, plus every file about to change")

    out = hermes("profile", "rename", old, new, profile="default")
    if not os.path.isdir(profile_dir(new)) or os.path.isdir(profile_dir(old)):
        sys.exit(f"FAILED: `hermes profile rename` returned but the folders are wrong:\n{out.strip()[-800:]}")
    done(f"hermes profile rename {old} {new}")
    for line in out.splitlines():
        if "⚠" in line:
            print(f"  note from Hermes: {line.strip()}")

    async def fix_rooms(gw):
        fixed = []
        for room in await rooms._all_rooms(gw):
            roster = rooms._local_profiles(room)
            if old not in roster:
                continue
            await rooms.replace_members(gw, room, [new if p == old else p for p in roster], "rename-agent")
            fixed.append(str(room.get("name")))
        left = [r.get("name") for r in await rooms._all_rooms(gw) if old in rooms._local_profiles(r)]
        if left:
            sys.exit(f"UNCONFIRMED: these rooms still list @{old}: {left}")
        return fixed
    fixed = gateway(fix_rooms)
    done(f"rooms: {('updated ' + ', '.join(fixed)) if fixed else 'none needed a change'}")

    if move_folder:
        shutil.move(old_folder, new_folder)
        done(f"folder moved: {old_folder} -> {new_folder}")
        # The agent's own working folder setting is a path in its config, not text in a notes file.
        cwd = hermes("config", "get", "terminal.cwd", profile=new, check=False).strip().splitlines()
        cwd = cwd[0].strip() if cwd else ""
        if cwd == old_folder or cwd.startswith(old_folder + os.sep):
            hermes("config", "set", "terminal.cwd", new_folder + cwd[len(old_folder):], profile=new)
            done(f"the agent's working folder setting now points at {new_folder + cwd[len(old_folder):]}")
    plan = [(p, n) for p in sweep_files() if (n := apply_rules(read(p), rules)[1])]
    for path, _ in plan:
        keep_copy(path, bdir)
        write(path, apply_rules(read(path), rules)[0])
    done(f"text updated in {len(plan)} file(s): " + (", ".join(
        f"{os.path.relpath(p, HERMES_DIR)} ({n})" for p, n in plan) or "none"))

    edited = []
    for job in cron_changes(rules, (old, new)):
        extra = (["--prompt", job["prompt"]] if job["prompt"] is not None else []) \
            + (["--name", job["name"]] if job["name"] is not None else []) \
            + (["--deliver", job["deliver"]] if job["deliver"] is not None else [])
        hermes("cron", "edit", str(job["id"]), *extra, profile=job["profile"])
        edited.append(f"{job['id']} ({job['profile']})")
    if cron_changes(rules, (old, new)):
        sys.exit(f"UNCONFIRMED: some routines still name @{old} after `hermes cron edit`.")
    done(f"routines: {('edited ' + ', '.join(edited)) if edited else 'none named it'} "
         "(the agent's own routines moved with its folder)")

    if on_list:
        routes_set([dict(e, name=new) if e.get("name") == old else e for e in routes_get()], bdir)
        done("hand-off list in config.yaml: entry renamed")
    else:
        done("hand-off list in config.yaml: it was not on the list")
    if args.title:
        gateway(lambda gw: _set_bot_meta(gw, new, {"title": args.title}))
        relabelled = team_retitle(new, args.title)
        done(f"app title set to '{args.title}'" + (" and the TEAM.md row relabelled" if relabelled else
                                                    " (no TEAM.md row to relabel)"))

    rooms.log_action("agent rename", f"@{old} -> @{new}; rooms {fixed or 'none'}; {len(plan)} file(s); "
                     f"routines {edited or 'none'}; hand-off list {'renamed' if on_list else 'n/a'}", bdir)
    print(f"Renamed @{old} to @{new}.")
    hits = bare_mentions(old)
    if hits:
        print(f"Still says '{old}' as a plain word (read these and fix by hand where it means the agent):")
        for hit in hits:
            print(f"  {hit}")
    print(f"Backup: {bdir}")


def _png_size(blob: bytes) -> tuple[int, int]:
    """Width and height of a PNG, read from its header. (0, 0) for anything else."""
    if blob[:8] == b"\x89PNG\r\n\x1a\n" and blob[12:16] == b"IHDR":
        return int.from_bytes(blob[16:20], "big"), int.from_bytes(blob[20:24], "big")
    return (0, 0)


def _resize_png(src: str, dst: str, exact: int | None = None, longest: int | None = None) -> bool:
    """Write a re-sized PNG copy of `src` to `dst` with macOS's sips, else Pillow. False if neither exists."""
    if shutil.which("sips"):
        size_args = ["-z", str(exact), str(exact)] if exact else ["-Z", str(longest)]
        subprocess.run(["sips", *size_args, "-s", "format", "png", src, "--out", dst],
                       capture_output=True, text=True, timeout=120, check=True)
        return True
    try:
        from PIL import Image  # optional: only used where sips does not exist
    except ImportError:
        return False
    with Image.open(src) as img:
        img = img.convert("RGBA")
        if exact:
            img = img.resize((exact, exact))
        else:
            img.thumbnail((longest, longest))
        img.save(dst, format="PNG")
    return True


def cmd_picture(args) -> None:
    name = _agent(args.agent)
    bdir = new_backup_dir(f"picture-{name}")
    for old_file in glob.glob(os.path.join(profile_dir(name), "assets", "avatar.*")):
        keep_copy(old_file, bdir)
    keep_copy(os.path.join(profile_dir(name), "profile.yaml"), bdir)
    if args.clear:
        async def clear(gw):
            await gw.call("profiles.set_asset", name=name, asset="avatar", clear=True)
            if (await _bot_meta(gw, name)).get("imageKind") == "photo":
                await _set_bot_meta(gw, name, {}, drop=("imageKind",))
            return await gw.call("profiles.get_asset", name=name, asset="avatar")
        if (gateway(clear) or {}).get("found"):
            sys.exit("UNCONFIRMED: the gateway still returns a picture after the clear.")
        rooms.log_action("agent picture", f"@{name}: picture file removed", bdir)
        print(f"Picture file removed for @{name}. The app falls back to its shape and colour.\nBackup: {bdir}")
        return
    if not args.image:
        sys.exit("REFUSED: give an image file, or --clear.")
    src = os.path.expanduser(args.image)
    if not os.path.isfile(src):
        sys.exit(f"REFUSED: {src} is not a file.")
    with open(src, "rb") as fh:
        blob = fh.read()
    kind = ("png" if blob[:8] == b"\x89PNG\r\n\x1a\n" else "jpeg" if blob[:3] == b"\xff\xd8\xff"
            else "webp" if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP" else None)
    if kind is None:
        sys.exit("REFUSED (not sent): the gateway only takes PNG, JPEG or WebP pictures.")
    note = ""
    # The app treats a 160x160 PNG as its own auto-made face and ignores it, and the gateway caps a
    # picture at 2 MB. Re-size a copy in either case (256x256, or 512 on the long side); the original
    # file is untouched.
    tiny_face = kind == "png" and _png_size(blob) == (160, 160)
    if tiny_face or len(blob) > MAX_AVATAR_BYTES:
        tmp = os.path.join(bdir, "resized.png")
        if not _resize_png(src, tmp, exact=256 if tiny_face else None, longest=None if tiny_face else 512):
            sys.exit("REFUSED (not sent): this picture needs re-sizing (160x160 is ignored by the app, and the "
                     "limit is 2 MB) and neither macOS `sips` nor Pillow is available. Re-size it and try again.")
        with open(tmp, "rb") as fh:
            blob = fh.read()
        note = " (re-sized copy, {}x{} PNG)".format(*_png_size(blob))
        if len(blob) > MAX_AVATAR_BYTES:
            sys.exit("REFUSED (not sent): the picture is still over 2 MB after re-sizing.")

    async def upload(gw):
        await gw.call("profiles.set_asset", name=name, asset="avatar", data=base64.b64encode(blob).decode("ascii"))
        asset = await gw.call("profiles.get_asset", name=name, asset="avatar")
        await _set_bot_meta(gw, name, {"imageKind": "photo", "custom": True})
        return asset
    asset = gateway(upload) or {}
    if not asset.get("found") or int(asset.get("size") or 0) != len(blob):
        sys.exit(f"UNCONFIRMED: the gateway read back size {asset.get('size')}, expected {len(blob)}.")
    rooms.log_action("agent picture", f"@{name}: picture set from {src}{note}, {len(blob)} bytes", bdir)
    print(f"Picture set for @{name}{note}: {len(blob)} bytes, read back from the gateway.")
    print("The desktop app keeps a local copy of a face it already has, so it may show the old one "
          "until that copy is refreshed in the app.")
    print(f"Backup: {bdir}")


def cmd_look(args) -> None:
    name = _agent(args.agent)
    changes: dict = {}
    if args.title is not None:
        changes["title"] = args.title
    if args.description is not None:
        changes["description"] = args.description
    if args.shape is not None:
        if not re.match(r"^orb:\d{1,3}(:inv)?$", args.shape):
            sys.exit("REFUSED: --shape looks like orb:46 or orb:46:inv (a face number from 0 to 255).")
        changes.update(shape=args.shape, imageKind="shape", custom=True)
    if args.color is not None:
        if not re.match(r"^#[0-9a-fA-F]{6}$", args.color):
            sys.exit("REFUSED: --color looks like #a33f00.")
        changes.update(color=args.color, custom=True)
    if not changes:
        sys.exit("REFUSED: nothing to change. Give --title, --description, --shape or --color.")
    bdir = new_backup_dir(f"look-{name}")
    keep_copy(os.path.join(profile_dir(name), "profile.yaml"), bdir)
    gateway(lambda gw: _set_bot_meta(gw, name, changes, description=args.description))
    if args.title is not None:
        keep_copy(TEAM_FILE, bdir)
        team_retitle(name, args.title)
    rooms.log_action("agent look", f"@{name}: set {', '.join(sorted(changes))}", bdir)
    print(f"Saved for @{name}: " + ", ".join(f"{k}={v}" for k, v in sorted(changes.items())))
    print(f"Backup: {bdir}")


def cmd_handoff(args) -> None:
    entries = routes_get()
    if args.action == "list":
        for e in entries:
            print(f"@{e.get('name')}: {e.get('description')}")
        return
    if not args.agent:
        sys.exit("REFUSED: name the agent.")
    name = _agent(args.agent)
    bdir = new_backup_dir(f"handoff-{args.action}-{name}")
    keep_copy(MAIN_SOUL, bdir)
    if args.action == "add":
        desc = args.description
        if desc is None:
            desc = next((r.get("description") for r in gateway(_profile_rows) if r.get("name") == name), "") or ""
        routes_set([e for e in entries if e.get("name") != name] + [{"name": name, "description": desc}], bdir)
        if args.line:
            soul_add_handoff(args.line if f"@{name}" in args.line else f"{args.line} (@{name})")
        rooms.log_action("hand-off add", f"@{name} added to the delegation list"
                         + (" and the main agent's SOUL.md" if args.line else ""), bdir)
        print(f"@{name} is on the hand-off list. New chats can pass it work.")
    else:
        routes_set([e for e in entries if e.get("name") != name], bdir)
        removed = soul_remove_handoff(name)
        rooms.log_action("hand-off remove", f"@{name} removed from the delegation list; "
                         f"{removed} line(s) removed from the main agent's SOUL.md", bdir)
        print(f"@{name} is off the hand-off list ({removed} line(s) removed from the main agent's SOUL.md).")
    print(f"Backup: {bdir}")


def cmd_delete(args) -> None:
    name = _agent(args.agent)
    if name == "default":
        sys.exit("REFUSED: the main agent cannot be deleted.")
    all_rooms = gateway(rooms._all_rooms)
    in_rooms = [r for r in all_rooms if name in rooms._local_profiles(r)]
    too_small = [r.get("name") for r in in_rooms
                 if len([p for p in rooms._local_profiles(r) if p != name]) < rooms.MIN_MEMBERS]
    if too_small:
        sys.exit(f"REFUSED (nothing changed): removing @{name} would leave these rooms under "
                 f"{rooms.MIN_MEMBERS} members: {too_small}. Disband them or add an agent first.")
    mixed = [r.get("name") for r in in_rooms if rooms._remote_members(r)]
    if mixed:
        sys.exit(f"REFUSED (nothing changed): these rooms have members from another machine, which this tool "
                 f"cannot keep when it rewrites a roster: {mixed}. Take @{name} out of them in the desktop app first.")
    if not args.yes:
        print(f"NOT DONE. This would delete agent '{name}':")
        print(f"  its folder {profile_dir(name)} (the whole agent is exported to a backup first)")
        print(f"  group chats it would be taken out of: {[r.get('name') for r in in_rooms] or 'none'}")
        print("  its roster row, its hand-off entry and its own line in the main agent's SOUL.md")
        print("Run again with --yes to do it.")
        return
    bdir = new_backup_dir(f"delete-{name}")
    print(f"Deleting agent '{name}' (backup folder {bdir})")
    archive = os.path.join(bdir, f"{name}.tar.gz")
    hermes("profile", "export", "-o", archive, name, profile="default")
    if not os.path.isfile(archive) or os.path.getsize(archive) == 0:
        sys.exit("STOPPED (nothing deleted): the export of the agent did not produce a file.")
    for path in (TEAM_FILE, MAIN_SOUL, os.path.join(HERMES_DIR, "config.yaml")):
        keep_copy(path, bdir)
    done(f"backup taken: {archive} (restore with: hermes profile import {archive})")

    async def leave_rooms(gw):
        left = []
        for room in await rooms._all_rooms(gw):
            roster = rooms._local_profiles(room)
            if name in roster:
                await rooms.replace_members(gw, room, [p for p in roster if p != name], "remove-agent")
                left.append(str(room.get("name")))
        return left
    left = gateway(leave_rooms)
    done(f"rooms: {('removed from ' + ', '.join(left)) if left else 'it was in none'}")

    out = hermes("profile", "delete", "-y", name, profile="default")
    if os.path.isdir(profile_dir(name)):
        sys.exit(f"FAILED: `hermes profile delete` returned but the folder is still there:\n{out.strip()[-800:]}")
    done(f"hermes profile delete -y {name}")
    for line in out.splitlines():
        if "⚠" in line:
            print(f"  note from Hermes: {line.strip()}")

    folder = os.path.join(TEAM_DIR, name)
    if os.path.isdir(folder) and not args.keep_folder:
        shutil.move(folder, os.path.join(bdir, "team-folder"))
        done(f"its folder {folder} moved into the backup")
    rows = team_remove_row(name)
    lines = soul_remove_handoff(name)
    entries = routes_get()
    if any(e.get("name") == name for e in entries):
        routes_set([e for e in entries if e.get("name") != name], bdir)
    done(f"removed {rows} row(s) from TEAM.md, {lines} line(s) from the main agent's SOUL.md, "
         "and its entry on the hand-off list")
    rooms.log_action("agent delete", f"@{name}; rooms left: {left or 'none'}; team rows {rows}; "
                     f"SOUL lines {lines}", bdir)
    print(f"Deleted @{name}.")
    hits = bare_mentions(name) + [h for h in bare_mentions("@" + name) if h not in bare_mentions(name)]
    if hits:
        print(f"Still mentions '{name}' (read these and fix by hand):")
        for hit in hits:
            print(f"  {hit}")
    print(f"Backup: {bdir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Hermes agents through Hermes's own commands and gateway.")
    parser.add_argument("--version", action="version", version=f"hermes-team-admin {rooms.VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="every agent, its title, model and whether it has a picture")
    p = sub.add_parser("show", help="one agent in detail")
    p.add_argument("agent")
    p = sub.add_parser("create", help="build a new agent from a SOUL file and a knowledge file")
    p.add_argument("name")
    p.add_argument("--title", required=True, help="name shown in the app")
    p.add_argument("--description", required=True, help="one or two sentences: what it does and never does")
    p.add_argument("--soul", required=True, help="file with the agent's SOUL.md text")
    p.add_argument("--knowledge", help="file with the facts taken from the material (optional)")
    p.add_argument("--memory", help="file with the agent's MEMORY.md text (default: a pointer to the knowledge file)")
    p.add_argument("--template", help="existing agent to copy config, plugins and skills from (default: your main agent)")
    p.add_argument("--model", help="model name to set (default: the template's model)")
    p.add_argument("--effort", choices=["low", "medium", "high"])
    p.add_argument("--keys", choices=KEY_POLICIES, default="provider",
                   help="which copied API keys the new agent keeps: provider (model keys only, default), none, all")
    p.add_argument("--keep-keys", help="extra key NAMES to keep, comma-separated (e.g. AWS_ACCESS_KEY_ID)")
    p.add_argument("--skills", help="extra skills from ~/.hermes/skills to add, comma-separated")
    p.add_argument("--cwd", help="folder the agent works in (default ~/.hermes/team/<name>)")
    p.add_argument("--job", help="text for the Job column in the roster (default: the description)")
    p.add_argument("--works-in", help="text for the Works in column in the roster")
    p.add_argument("--handoff", help="the line to add to the main agent's SOUL.md")
    p.add_argument("--no-handoff", action="store_true", help="do not put it on the main agent's hand-off list")
    p = sub.add_parser("ask", help="ask an agent one question and print its answer")
    p.add_argument("agent")
    p.add_argument("question")
    p = sub.add_parser("rename", help="rename an agent everywhere its name is used")
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--title", help="also change the name shown in the app")
    p.add_argument("--keep-folder", action="store_true", help="leave ~/.hermes/team/<old>/ where it is")
    p.add_argument("--dry-run", action="store_true", help="show what would change; change nothing")
    p = sub.add_parser("picture", help="set or remove an agent's picture")
    p.add_argument("agent")
    p.add_argument("image", nargs="?")
    p.add_argument("--clear", action="store_true")
    p = sub.add_parser("look", help="set an agent's title, description, face shape or colour in the app")
    p.add_argument("agent")
    p.add_argument("--title")
    p.add_argument("--description")
    p.add_argument("--shape")
    p.add_argument("--color")
    p = sub.add_parser("handoff", help="show or change the main agent's hand-off list")
    p.add_argument("action", choices=["list", "add", "remove"])
    p.add_argument("agent", nargs="?")
    p.add_argument("--description")
    p.add_argument("--line", help="line to add to the main agent's SOUL.md")
    p = sub.add_parser("delete", help="delete an agent (backed up first)")
    p.add_argument("agent")
    p.add_argument("--yes", action="store_true", help="really do it; without this it only shows what would go")
    p.add_argument("--keep-folder", action="store_true", help="leave ~/.hermes/team/<name>/ where it is")
    args = parser.parse_args()

    rooms._bootstrap()
    rooms.require_default_home()
    command = {"list": cmd_list, "show": cmd_show, "create": cmd_create, "ask": cmd_ask, "rename": cmd_rename,
               "picture": cmd_picture, "look": cmd_look, "handoff": cmd_handoff, "delete": cmd_delete}[args.command]
    try:
        command(args)
    except SystemExit as exc:
        if exc.code not in (None, 0) and STEPS:
            print("Stopped part-way. Already done before the stop:", file=sys.stderr)
            for step in STEPS:
                print(f"  - {step}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
