#!/usr/bin/env python3
"""hermes-team-admin: manage Hermes group chats (rooms) from the command line. No clicking.

Talks to the RUNNING Hermes gateway with Hermes's own client and calls only the
gateway methods in ALLOWED_METHODS below: the same calls the desktop app's
buttons make.

It never reads or writes a database file, never starts or restarts the gateway,
and changes nothing inside Hermes's own code.

Usage:
  hermes_rooms.py doctor
  hermes_rooms.py list [--json]
  hermes_rooms.py show "<room name or id>" [--json]
  hermes_rooms.py create "<name>" --members researcher,editor
  hermes_rooms.py set-members "<room name or id>" --members researcher,reviewer
  hermes_rooms.py leave "<room name or id>"
  hermes_rooms.py rename "<room name or id>" "<new name>"
  hermes_rooms.py settings "<room name or id>" [--purpose TEXT] [--notes TEXT | --notes-file FILE]
                                               [--routing everyone|lead|auto] [--lead AGENT]
  hermes_rooms.py disband "<room name or id>" --yes

Agents are profile names (see `hermes profile list`). "hermes", "main", "chief"
and "default" all mean your main agent (the default profile).
The gateway only accepts rooms of 2 to 6 members, so the main agent is added to
every roster unless you pass --no-main.
set-members replaces the whole roster with the list you give.
leave takes the main agent out of a room and keeps everyone else.
settings changes a room's purpose, shared notes and who answers (routing).
disband ends a room for good (the gateway stops its work first). It cannot be
undone, so it does nothing without --yes.

Every change is written to ~/.hermes/team/admin-log.md. Before set-members,
leave, rename, settings and disband the room (roster, settings and its message
log) is saved to ~/.hermes/backups/team-admin/rooms/. That file is a record:
the gateway has no way to load a disbanded room back in.

Project: https://github.com/4ndychu/hermes-team-admin  (MIT)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid

VERSION = "1.0.0"
TESTED_ON = "Hermes Agent v1.0.2 (2026.9.24)"
ISSUES_URL = "https://github.com/4ndychu/hermes-team-admin/issues"
HERMES_DIR = os.path.expanduser("~/.hermes")
AGENT_ROOT = os.path.join(HERMES_DIR, "hermes-agent")
# Where this tool keeps its own notes: the admin log, the team roster and each agent's knowledge file.
TEAM_DIR = os.path.abspath(os.path.expanduser(os.environ.get("HERMES_TEAM_DIR") or os.path.join(HERMES_DIR, "team")))
LOG_PATH = os.path.join(TEAM_DIR, "admin-log.md")
BACKUP_ROOT = os.path.join(HERMES_DIR, "backups", "team-admin")
ALLOWED_METHODS = frozenset({
    "groups.list", "groups.create", "groups.members.update", "groups.state", "groups.disband",
    "groups.rename", "groups.context", "groups.log",
    # used by hermes_agents.py, which shares this connection code
    "profiles.list", "profiles.configure", "profiles.set_asset", "profiles.get_asset",
})
MAIN_ALIASES = {"hermes", "main", "chief", "default"}
MIN_MEMBERS, MAX_MEMBERS = 2, 6
MAX_NAME_CHARS, MAX_PURPOSE_CHARS, MAX_NOTES_BYTES = 200, 500, 4096
ROUTING_MODES = ("everyone", "lead", "auto")
LOG_HEADER = ("# Admin log\n\nEvery change made to agents and group chats: when, what, and where the backup is.\n"
              "Written by hermes-team-admin (hermes_rooms.py and hermes_agents.py). Newest at the bottom.\n\n")


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def log_action(what: str, detail: str, backup: str | None) -> None:
    """Append one line to the admin log. Called after the change is confirmed."""
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    new = not os.path.exists(LOG_PATH)
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        if new:
            fh.write(LOG_HEADER)
        fh.write(f"- {time.strftime('%Y-%m-%d %H:%M:%S %Z')} | {what} | {detail} | "
                 f"backup: {backup or 'none (nothing was overwritten or removed)'}\n")


def _bootstrap() -> None:
    """Make Hermes's own modules importable; re-run under Hermes's Python if this one lacks them."""
    sys.path.insert(0, AGENT_ROOT)
    sys._hermes_pin_default_home = True  # same flag the `hermes` launcher sets
    try:
        import hermes_bootstrap  # noqa: F401  (adds Hermes's dependencies to sys.path)
        import websockets  # noqa: F401
        return
    except Exception:  # noqa: BLE001  (wrong Python: too old, or without Hermes's packages)
        pass
    if sys.flags.isolated:  # this already is the re-run under Hermes's own Python (the -I below)
        sys.exit("BLOCKED: Hermes's Python cannot import its own client (hermes_bootstrap/websockets).")
    launcher = shutil.which("hermes")
    if not launcher:
        sys.exit("BLOCKED: `hermes` is not on PATH, so Hermes's Python cannot be found.")
    try:
        runtime = json.loads(subprocess.run(
            [launcher, "--print-runtime-command"], capture_output=True, text=True, timeout=30, check=True).stdout)
        python = runtime[0]
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"BLOCKED: could not find Hermes's Python ({type(exc).__name__}: {exc}).")
    # sys.argv[0], not __file__: hermes_agents.py imports this module and must re-run itself.
    os.execv(python, [python, "-I", os.path.abspath(sys.argv[0]), *sys.argv[1:]])


class Gateway:
    """One connection to the running gateway. Refuses any method outside ALLOWED_METHODS."""

    def __init__(self, client):
        self._client = client

    async def call(self, method: str, **params):
        if method not in ALLOWED_METHODS:
            raise RuntimeError(f"method not allowed by this script: {method}")
        return await self._client.rpc(method, **params)


def _unsupported(exc: BaseException) -> None:
    sys.exit(f"BLOCKED: this Hermes build does not have the gateway client this tool uses ({exc}). Nothing was "
             f"sent. Tested on {TESTED_ON}. Update Hermes, or report your `hermes --version` at {ISSUES_URL}")


def require_default_home() -> None:
    """Stop unless this shell's Hermes home is HERMES_DIR (~/.hermes).

    Every file this tool touches is under HERMES_DIR. In a named agent's shell, with a custom
    HERMES_HOME, or on Windows, Hermes itself works somewhere else, so stop before any change."""
    try:
        from hermes_constants import get_hermes_home
        from hermes_cli.gateway_runtime import gateway_profile_home
    except ImportError as exc:
        _unsupported(exc)
    home = gateway_profile_home(get_hermes_home())
    try:
        same_home = os.path.samefile(str(home), HERMES_DIR)
    except OSError:
        same_home = False
    if not same_home:
        sys.exit(f"BLOCKED: this tool manages the default Hermes home ({HERMES_DIR}) and must be run by your main "
                 f"agent or from your own terminal. This shell's Hermes home is {home}. Nothing was changed.")


async def _with_gateway(work):
    try:
        from hermes_constants import get_hermes_home
        from hermes_cli.gateway_runtime import discover_gateway_endpoint, gateway_profile_home
        from tui_gateway.owner_forward import connect_owner
    except ImportError as exc:
        _unsupported(exc)
    require_default_home()

    # Discovery only reads the gateway's control socket. It never starts a gateway.
    found = discover_gateway_endpoint(gateway_profile_home(get_hermes_home()))
    if found.state != "ready" or found.endpoint is None:
        detail = f" ({found.detail})" if found.detail else ""
        sys.exit(f"BLOCKED: the Hermes gateway is not ready (state={found.state}, "
                 f"reason={found.reason_code}){detail}. Nothing was sent. This script will not start it.")
    # connect_owner dials that endpoint as-is (it never starts a gateway) with a "host" ticket:
    # the grant the desktop app holds. A profile-bound ticket may only seat its own profile, so
    # the gateway refuses to put other agents in a room with it (permission_denied).
    home = gateway_profile_home(get_hermes_home())
    async with connect_owner(home, found.endpoint, scope="host") as client:
        return await work(Gateway(client))


def run_with_gateway(work) -> None:
    """Run `work(gw)` against the gateway and turn gateway errors into one plain line."""
    try:
        from hermes_cli.gateway_client import GatewayClientError, GatewayRPCError
    except ImportError as exc:
        _unsupported(exc)
    try:
        asyncio.run(_with_gateway(work))
    except GatewayRPCError as exc:
        extra = f" data={json.dumps(exc.data)}" if exc.data else ""
        sys.exit(f"REFUSED by the gateway: {exc} (code {exc.code}){extra}")
    except GatewayClientError as exc:
        sys.exit(f"FAILED talking to the gateway: {exc}")


async def _all_rooms(gw: Gateway) -> list[dict]:
    rooms, offset = [], 0
    while True:
        page = await gw.call("groups.list", offset=offset)
        rooms.extend(page.get("rooms") or [])
        offset = page.get("next_offset")
        if offset is None:
            return rooms


def _clean_names(raw: str) -> list[str]:
    names: list[str] = []
    for part in raw.split(","):
        name = part.strip().lstrip("@").lower()
        if not name:
            continue
        name = "default" if name in MAIN_ALIASES else name
        if name not in names:
            names.append(name)
    return names


def _check_size(names: list[str]) -> None:
    if not MIN_MEMBERS <= len(names) <= MAX_MEMBERS:
        sys.exit(f"REFUSED (not sent): a room needs {MIN_MEMBERS} to {MAX_MEMBERS} members, got {len(names)}: {names}")


def _profiles(raw: str, add_main: bool) -> list[str]:
    names = _clean_names(raw)
    if add_main and "default" not in names:
        names.append("default")
    _check_size(names)
    return names


def _require_agents(profiles: list[str]) -> None:
    """Refuse a roster that names an agent with no profile folder, before anything is sent."""
    missing = [p for p in profiles if p != "default" and not os.path.isdir(os.path.join(HERMES_DIR, "profiles", p))]
    if missing:
        sys.exit(f"REFUSED (not sent): no agent named {', '.join(missing)}. See your agents with: hermes profile list")


def _remote_members(room: dict) -> list[dict]:
    """Members that are not agents on this machine (bots joined from another gateway)."""
    return [m for m in room.get("members") or [] if (m.get("target") or {}).get("kind") != "local"]


def _require_local_only(room: dict) -> None:
    """Refuse to change the roster of a room that has members from another machine: a roster built
    from local agent names would drop them."""
    other = _remote_members(room)
    if other:
        sys.exit(f"REFUSED (not sent): '{room.get('name')}' has {len(other)} member(s) that are not agents on this "
                 "machine. This tool only handles local agents and would drop them. Change this room in the desktop app.")


def _member(profile: str) -> dict:
    """One local member, in the shape the desktop app sends to groups.create."""
    return {"member_id": profile, "profile": profile,
            "handle": "hermes" if profile == "default" else profile,
            "target": {"kind": "local", "profile": profile}}


def _label(member: dict) -> str:
    return "hermes" if member.get("profile") == "default" else str(member.get("handle") or member.get("profile"))


def _print_rooms(rooms: list[dict]) -> None:
    if not rooms:
        print("No rooms.")
        return
    for room in sorted(rooms, key=lambda r: str(r.get("name", "")).lower()):
        members = ", ".join(_label(m) for m in room.get("members") or [])
        print(f"{room.get('name')}  [{len(room.get('members') or [])}]  {members}")
        print(f"    id {room.get('room_id')}  revision {room.get('revision')}")


def _find_room(rooms: list[dict], wanted: str) -> dict:
    by_id = [r for r in rooms if r.get("room_id") == wanted]
    if by_id:
        return by_id[0]
    by_name = [r for r in rooms if str(r.get("name", "")).strip().lower() == wanted.strip().lower()]
    if not by_name:
        sys.exit(f"REFUSED (not sent): no room named or with id '{wanted}'.")
    if len(by_name) > 1:
        ids = ", ".join(str(r.get("room_id")) for r in by_name)
        sys.exit(f"REFUSED (not sent): {len(by_name)} rooms are named '{wanted}'. Use the id: {ids}")
    return by_name[0]


def _local_profiles(room: dict) -> list[str]:
    return [str(m.get("profile")) for m in room.get("members") or []
            if (m.get("target") or {}).get("kind") == "local"]


async def snapshot_room(gw: Gateway, room: dict, action: str) -> str:
    """Save the room's roster, settings and message log to a file before a change. Returns the path."""
    state = await gw.call("groups.state", room_id=room["room_id"])
    events, cursor, note = [], 0, ""
    try:
        for _ in range(200):
            page = await gw.call("groups.log", room_id=room["room_id"], since_seq=cursor, limit=200)
            got = page.get("events") or []
            events.extend(got)
            cursor = page.get("cursor", cursor)
            if not page.get("has_more") or not got:
                break
        else:
            note = "message log cut off at 200 pages"
    except Exception as exc:  # noqa: BLE001  (the roster and settings are still saved)
        note = f"message log not saved: {type(exc).__name__}: {exc}"
    folder = os.path.join(BACKUP_ROOT, "rooms")
    os.makedirs(folder, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", str(room.get("name", "")).lower()).strip("-")[:40] or "room"
    path = os.path.join(folder, f"{stamp()}-{action}-{slug}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"taken_at": time.strftime("%Y-%m-%d %H:%M:%S %Z"), "before": action, "note": note,
                   "room": state.get("room"), "context": state.get("context"), "events": events}, fh, indent=2)
    return path


async def replace_members(gw: Gateway, room: dict, profiles: list[str], action: str) -> dict | None:
    """Swap a room's roster for `profiles`, keeping the stored entry of each member who stays."""
    _require_local_only(room)
    current = {m.get("profile"): m for m in room.get("members") or []
               if (m.get("target") or {}).get("kind") == "local"}
    members = [current.get(p) or _member(p) for p in profiles]
    if [m.get("member_id") for m in members] == [m.get("member_id") for m in room.get("members") or []]:
        return None
    backup = await snapshot_room(gw, room, action)
    result = await gw.call("groups.members.update", room_id=room["room_id"], event_id=str(uuid.uuid4()),
                           expected_revision=room["revision"], members=members)
    after = result["room"]
    if _local_profiles(after) != profiles:
        sys.exit(f"UNCONFIRMED: the gateway answered, but the roster is {_local_profiles(after)}, not {profiles}.")
    before = ", ".join(_label(m) for m in room.get("members") or [])
    log_action(f"room {action}", f"'{room.get('name')}' (id {room['room_id']}): {before} -> "
               + ", ".join(_label(m) for m in after.get("members") or []), backup)
    return after


async def cmd_list(gw: Gateway, args) -> None:
    rooms = await _all_rooms(gw)
    if args.json:
        print(json.dumps(rooms, indent=2))
    else:
        _print_rooms(rooms)


async def cmd_show(gw: Gateway, args) -> None:
    room = _find_room(await _all_rooms(gw), args.room)
    state = await gw.call("groups.state", room_id=room["room_id"])
    if args.json:
        print(json.dumps(state, indent=2))
        return
    _print_rooms([state.get("room") or room])
    ctx = state.get("context") or {}
    lead = ctx.get("lead_member_id") or ""
    print(f"    purpose: {ctx.get('purpose') or '(none)'}")
    print(f"    notes:   {ctx.get('notes') or '(none)'}")
    print(f"    routing: {ctx.get('routing') or 'everyone'}" + (f"  lead: {'hermes' if lead == 'default' else lead}" if lead else ""))


async def cmd_create(gw: Gateway, args) -> None:
    name = args.name.strip()
    if not name:
        sys.exit("REFUSED (not sent): the room name is empty.")
    profiles = _profiles(args.members, add_main=not args.no_hermes)
    _require_agents(profiles)
    same = [r for r in await _all_rooms(gw) if str(r.get("name", "")).strip().lower() == name.lower()]
    if same:
        sys.exit(f"REFUSED (not sent): a room named '{name}' already exists (id {same[0].get('room_id')}). "
                 "Use set-members to change who is in it.")
    result = await gw.call("groups.create", room_id=str(uuid.uuid4()), name=name,
                           members=[_member(p) for p in profiles])
    room = result["room"]
    log_action("room create", f"'{room.get('name')}' (id {room.get('room_id')}): "
               + ", ".join(_label(m) for m in room.get("members") or []), None)
    print("Created:")
    _print_rooms([room])


async def cmd_set_members(gw: Gateway, args) -> None:
    room = _find_room(await _all_rooms(gw), args.room)
    profiles = _profiles(args.members, add_main=not args.no_hermes)
    _require_agents(profiles)
    after = await replace_members(gw, room, profiles, "set-members")
    if after is None:
        print("No change: the room already has exactly these members.")
        _print_rooms([room])
        return
    print("Updated:")
    _print_rooms([after])


async def cmd_leave(gw: Gateway, args) -> None:
    room = _find_room(await _all_rooms(gw), args.room)
    current = _local_profiles(room)
    if "default" not in current:
        print("No change: the main agent is not in this room.")
        _print_rooms([room])
        return
    _require_local_only(room)
    staying = [p for p in current if p != "default"]
    if len(staying) < MIN_MEMBERS:
        sys.exit(f"REFUSED (not sent): a room needs {MIN_MEMBERS} members and only {len(staying)} would be left "
                 f"({staying}). Add an agent first, or disband the room.")
    after = await replace_members(gw, room, staying, "leave")
    print("The main agent left:")
    _print_rooms([after])


async def cmd_rename(gw: Gateway, args) -> None:
    rooms = await _all_rooms(gw)
    room = _find_room(rooms, args.room)
    new_name = args.new_name.strip()
    if not new_name or len(new_name) > MAX_NAME_CHARS:
        sys.exit(f"REFUSED (not sent): the new name must be 1 to {MAX_NAME_CHARS} characters.")
    if new_name == room.get("name"):
        print("No change: the room already has this name.")
        return
    clash = [r for r in rooms if r.get("room_id") != room["room_id"]
             and str(r.get("name", "")).strip().lower() == new_name.lower()]
    if clash:
        sys.exit(f"REFUSED (not sent): another room is already named '{new_name}' (id {clash[0].get('room_id')}).")
    backup = await snapshot_room(gw, room, "rename")
    await gw.call("groups.rename", room_id=room["room_id"], event_id=str(uuid.uuid4()), name=new_name)
    after = [r for r in await _all_rooms(gw) if r.get("room_id") == room["room_id"]]
    if not after or after[0].get("name") != new_name:
        sys.exit(f"UNCONFIRMED: the gateway answered, but the room list shows '{after[0].get('name') if after else None}'.")
    log_action("room rename", f"'{room.get('name')}' -> '{new_name}' (id {room['room_id']})", backup)
    print(f"Renamed: '{room.get('name')}' -> '{new_name}'")
    _print_rooms(after)
    print(f"Backup: {backup}")


async def cmd_settings(gw: Gateway, args) -> None:
    room = _find_room(await _all_rooms(gw), args.room)
    if args.purpose is None and args.notes is None and args.notes_file is None \
            and args.routing is None and args.lead is None:
        sys.exit("REFUSED (not sent): nothing to change. Give --purpose, --notes, --notes-file, --routing or --lead.")
    state = await gw.call("groups.state", room_id=room["room_id"])
    ctx = state.get("context") or {}
    purpose = (ctx.get("purpose") or "") if args.purpose is None else args.purpose
    if args.notes_file is not None:
        with open(os.path.expanduser(args.notes_file), encoding="utf-8") as fh:
            notes = fh.read()
    else:
        notes = (ctx.get("notes") or "") if args.notes is None else args.notes
    if len(purpose) > MAX_PURPOSE_CHARS:
        sys.exit(f"REFUSED (not sent): the purpose is {len(purpose)} characters; the limit is {MAX_PURPOSE_CHARS}.")
    if len(notes.encode("utf-8")) > MAX_NOTES_BYTES:
        sys.exit(f"REFUSED (not sent): the notes are {len(notes.encode('utf-8'))} bytes; the limit is {MAX_NOTES_BYTES}.")
    params = {"room_id": room["room_id"], "event_id": str(uuid.uuid4()), "purpose": purpose, "notes": notes}
    routing = args.routing
    if args.lead is not None:
        lead = _clean_names(args.lead)
        if len(lead) != 1 or lead[0] not in _local_profiles(room):
            sys.exit(f"REFUSED (not sent): --lead must be one agent who is in the room ({_local_profiles(room)}).")
        ids = {m.get("profile"): m.get("member_id") for m in room.get("members") or []}
        params["lead_member_id"] = ids[lead[0]]
        routing = routing or "lead"
    if routing is not None:
        if routing == "lead" and "lead_member_id" not in params and not ctx.get("lead_member_id"):
            sys.exit("REFUSED (not sent): --routing lead needs --lead AGENT.")
        params["routing"] = routing
        if routing == "lead" and "lead_member_id" not in params:
            params["lead_member_id"] = ctx.get("lead_member_id")
    backup = await snapshot_room(gw, room, "settings")
    await gw.call("groups.context", **params)
    now = (await gw.call("groups.state", room_id=room["room_id"])).get("context") or {}
    if (now.get("purpose") or "") != purpose or (now.get("notes") or "") != notes \
            or ("routing" in params and now.get("routing") != params["routing"]):
        sys.exit(f"UNCONFIRMED: the gateway answered, but the room's settings read back as {json.dumps(now)[:400]}")
    changed = [k for k in ("purpose", "notes", "routing", "lead_member_id")
               if (now.get(k) or "") != (ctx.get(k) or "")]
    log_action("room settings", f"'{room.get('name')}' (id {room['room_id']}): changed "
               + (", ".join(changed) or "nothing (same values)"), backup)
    print(f"Settings saved for '{room.get('name')}':")
    print(f"    purpose: {now.get('purpose') or '(none)'}")
    print(f"    notes:   {now.get('notes') or '(none)'}")
    print(f"    routing: {now.get('routing')}" + (f"  lead: {now.get('lead_member_id')}" if now.get("lead_member_id") else ""))
    print(f"Backup: {backup}")


async def cmd_disband(gw: Gateway, args) -> None:
    room = _find_room(await _all_rooms(gw), args.room)
    if not args.yes:
        print("NOT SENT. This would disband (permanently end) this room:")
        _print_rooms([room])
        print("Run again with --yes to do it. It cannot be undone.")
        return
    backup = await snapshot_room(gw, room, "disband")
    # Same call the desktop app's Disband button makes: room_id plus a fresh cancel_id.
    result = await gw.call("groups.disband", room_id=room["room_id"], cancel_id=str(uuid.uuid4()))
    stone = (result or {}).get("tombstone") or {}
    # A resolved call alone does not prove the room ended; only its matching tombstone does.
    if stone.get("room_id") != room["room_id"] or stone.get("disbanded_at") is None:
        sys.exit(f"UNCONFIRMED: the gateway answered without a matching tombstone: {json.dumps(result)[:400]}")
    still = [r for r in await _all_rooms(gw) if r.get("room_id") == room["room_id"]]
    if still:
        sys.exit(f"UNCONFIRMED: tombstone returned, but '{room.get('name')}' is still in the room list.")
    log_action("room disband", f"'{room.get('name')}' (id {room['room_id']}), members were "
               + ", ".join(_label(m) for m in room.get("members") or []), backup)
    print(f"Disbanded: {room.get('name')}  (id {room['room_id']}, disbanded_at {stone.get('disbanded_at')})")
    print("Checked: it is no longer in the room list.")
    print(f"Backup (a record only, it cannot be loaded back): {backup}")


async def cmd_doctor(gw: Gateway, args) -> None:
    rooms = await _all_rooms(gw)
    profiles = (await gw.call("profiles.list", include_sessions=False)).get("profiles") or []
    names = [str(p.get("name")) for p in profiles]
    print(f"hermes home:  {HERMES_DIR}")
    print("gateway:      reachable; host-scope connection accepted")
    print(f"agents:       {len(names)}" + (f" ({', '.join(names)})" if names else ""))
    print(f"group chats:  {len(rooms)}")
    print(f"team folder:  {TEAM_DIR}" + ("" if os.path.isdir(TEAM_DIR) else "  (made on the first change)"))
    print(f"backups:      {BACKUP_ROOT}")
    print("OK: hermes-team-admin can manage this Hermes install.")


def _print_environment() -> None:
    launcher = shutil.which("hermes")
    version = "not found on PATH"
    if launcher:
        try:
            lines = subprocess.run([launcher, "--version"], capture_output=True, text=True, timeout=30,
                                   stdin=subprocess.DEVNULL).stdout.strip().splitlines()
            version = lines[0].strip() if lines else "unknown"
        except Exception as exc:  # noqa: BLE001
            version = f"unknown ({type(exc).__name__})"
    print(f"hermes-team-admin {VERSION} (tested on {TESTED_ON})")
    print(f"hermes:       {version}")
    print(f"python:       {sys.version.split()[0]} on {sys.platform}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Hermes group chats (rooms) through the running gateway.")
    parser.add_argument("--version", action="version", version=f"hermes-team-admin {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="check this tool can reach your gateway; changes nothing")
    p_list = sub.add_parser("list", help="show every room and who is in it")
    p_list.add_argument("--json", action="store_true", help="print the gateway's raw answer")
    p_show = sub.add_parser("show", help="show one room with its purpose, notes and routing")
    p_show.add_argument("room", help="room name or id")
    p_show.add_argument("--json", action="store_true", help="print the gateway's raw answer")
    p_create = sub.add_parser("create", help="make a new room")
    p_create.add_argument("name")
    p_create.add_argument("--members", required=True, help="agents, comma-separated (e.g. researcher,editor)")
    p_create.add_argument("--no-main", "--no-hermes", dest="no_hermes", action="store_true",
                          help="do not add the main agent automatically")
    p_set = sub.add_parser("set-members", help="replace a room's members")
    p_set.add_argument("room", help="room name or id")
    p_set.add_argument("--members", required=True, help="the full new roster, comma-separated")
    p_set.add_argument("--no-main", "--no-hermes", dest="no_hermes", action="store_true",
                          help="do not add the main agent automatically")
    p_leave = sub.add_parser("leave", help="take the main agent out of a room, keep everyone else")
    p_leave.add_argument("room", help="room name or id")
    p_ren = sub.add_parser("rename", help="give a room a new name")
    p_ren.add_argument("room", help="room name or id")
    p_ren.add_argument("new_name")
    p_cfg = sub.add_parser("settings", help="change a room's purpose, shared notes or routing")
    p_cfg.add_argument("room", help="room name or id")
    p_cfg.add_argument("--purpose", help=f"what the room is for (up to {MAX_PURPOSE_CHARS} characters)")
    notes = p_cfg.add_mutually_exclusive_group()
    notes.add_argument("--notes", help=f"shared notes every member reads (up to {MAX_NOTES_BYTES} bytes)")
    notes.add_argument("--notes-file", help="read the shared notes from this file")
    p_cfg.add_argument("--routing", choices=ROUTING_MODES,
                       help="who answers a message with no @tag: everyone, the lead, or auto (one is picked)")
    p_cfg.add_argument("--lead", help="the agent that leads the room (sets routing to lead)")
    p_dis = sub.add_parser("disband", help="end a room for good (cannot be undone)")
    p_dis.add_argument("room", help="room name or id")
    p_dis.add_argument("--yes", action="store_true", help="really do it; without this nothing is sent")
    args = parser.parse_args()

    _bootstrap()
    if args.command == "doctor":
        _print_environment()
    command = {"doctor": cmd_doctor, "list": cmd_list, "show": cmd_show, "create": cmd_create, "set-members": cmd_set_members,
               "leave": cmd_leave, "rename": cmd_rename, "settings": cmd_settings,
               "disband": cmd_disband}[args.command]
    run_with_gateway(lambda gw: command(gw, args))


if __name__ == "__main__":
    main()
