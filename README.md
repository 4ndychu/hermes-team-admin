<p align="center">
  <img src="assets/banner.png" alt="hermes-team-admin: let your Hermes Agent create and manage its own agents and group chats, no desktop app and no clicking" width="100%">
</p>

<h1 align="center">hermes-team-admin</h1>

<p align="center">
  <b>Let your Hermes Agent run its own team.</b><br>
  Create, rename and delete agents and group chats by asking in chat.<br>
  No desktop app. No clicking. No screen control.
</p>

<p align="center">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-e5484d?style=flat-square&labelColor=16181b">
  <img alt="Built for Hermes Agent v1.0.2" src="https://img.shields.io/badge/Hermes_Agent-v1.0.2-ecece8?style=flat-square&labelColor=16181b">
  <img alt="Platform: macOS" src="https://img.shields.io/badge/platform-macOS-ecece8?style=flat-square&labelColor=16181b">
  <img alt="Dependencies: none" src="https://img.shields.io/badge/dependencies-none-ecece8?style=flat-square&labelColor=16181b">
  <a href="https://github.com/4ndychu/hermes-team-admin/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/4ndychu/hermes-team-admin/actions/workflows/tests.yml/badge.svg"></a>
</p>

---

**hermes-team-admin** is an agent skill plus a small command-line tool (CLI) for [Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research. It gives your main agent, and you, a way to manage Bot Mode **group chats (rooms)** and **agents (profiles)** without opening the desktop app:

- **Group chats:** create, add or remove members, rename, set purpose, notes and routing, leave, disband.
- **Agents:** build one from a folder of notes, rename it everywhere, set its picture and title, delete it with a backup you can restore from.
- **Safe by default:** a backup before anything is overwritten or removed, a log line after every change, dry runs for deletes, and a key policy so a new agent does not inherit every API key you own.

It works wherever your agent can run a terminal command. You can also run the two scripts yourself.

<p align="center">
  <img src="assets/demo.png" alt="Example: asking a Hermes agent to create a group chat, rename it, build an agent from notes and delete an agent, next to the hermes_rooms.py and hermes_agents.py commands it runs" width="100%">
</p>

## The problem

Hermes Agent has group chats where several of your agents work in one room. They can only be managed from the desktop app. There is no `hermes` command for them and no tool your agent can call.

So when you tell your main agent *"make a group chat with the researcher and the editor"*, it has nothing to run. The only route left is screen control: an AI clicking the app's buttons for it. That is slow, and it takes over your display.

Other people have hit the same wall:

- [#138228: CLI surface for Bot Mode group chats](https://github.com/NousResearch/hermes-agent/issues/138228)
- [#103360: Desktop Only Group Chat Management](https://github.com/NousResearch/hermes-agent/issues/103360)
- [#150161: no way to add or remove a member after the room is created](https://github.com/NousResearch/hermes-agent/issues/150161)
- [#91329: manage members from Group settings](https://github.com/NousResearch/hermes-agent/issues/91329)

The functions exist. The desktop app's buttons call gateway methods such as `groups.create` and `groups.members.update`. This project calls those same methods with Hermes's own client, and wraps them in commands your agent can use.

## Install

**Ask your agent** (paste this into a chat with your main agent):

```text
Install this skill: clone https://github.com/4ndychu/hermes-team-admin into
~/.hermes/skills/hermes-team-admin, then run its doctor command and show me the output.
```

**Or do it yourself:**

```bash
git clone https://github.com/4ndychu/hermes-team-admin ~/.hermes/skills/hermes-team-admin
python3 ~/.hermes/skills/hermes-team-admin/scripts/hermes_rooms.py doctor
```

`doctor` changes nothing. It should end with `OK: hermes-team-admin can manage this Hermes install.`

Then **start a new chat** so your agent loads the skill.

Install it for your main agent only (the default profile, `~/.hermes`). It is the one that manages the team, and agents it builds do not get a copy.

**Requirements:** Hermes Agent with its gateway running (`hermes gateway status`), and `python3` (3.9 or newer) on your PATH to start the scripts. Nothing to `pip install`: they switch to the Python that ships with Hermes when they need it.

**Update:** `git -C ~/.hermes/skills/hermes-team-admin pull` &nbsp;·&nbsp; **Remove:** delete that folder. Your team folder and backups stay.

## Use it

Talk to your main agent the way you would talk to a person:

| You say | What happens |
|---|---|
| "Make a group chat called Sprint with the researcher and the editor." | The room is created with those two and your main agent. |
| "Add the reviewer to Sprint. Take the editor out." | The roster is replaced with the new list. |
| "Rename Sprint to Sprint Room and take yourself out of it." | Renamed; the main agent leaves; history is kept. |
| "Build an agent from `~/notes/pricing` and add it to Sprint Room." | It reads the folder, writes the agent's SOUL and a facts-only knowledge file, tests it with a question, adds it to the room. |
| "Rename the researcher agent to analyst." | Renamed in every room, note, memory file and routine that mentions it. |
| "Delete the intern agent." | Backed up, taken out of its rooms, deleted. |

### Command reference

<details>
<summary><b>Group chats</b> &nbsp;<code>scripts/hermes_rooms.py</code></summary>

| Command | What it does |
|---|---|
| `doctor` | Checks the tool can reach your gateway. Changes nothing. |
| `list` / `show "<room>"` | Every room and its members / one room with purpose, notes and routing. |
| `create "<name>" --members a,b` | New room. Your main agent is added unless you pass `--no-main`. |
| `set-members "<room>" --members a,b,c` | Replaces the roster with the list you give. |
| `leave "<room>"` | Takes your main agent out, keeps everyone else. |
| `rename "<room>" "<new name>"` | Same id, members and history. |
| `settings "<room>" [--purpose T] [--notes T] [--routing everyone\|lead\|auto] [--lead AGENT]` | What the room is for, shared notes, who answers. |
| `disband "<room>" --yes` | Ends the room for good. Without `--yes` it only shows what would end. |

</details>

<details>
<summary><b>Agents</b> &nbsp;<code>scripts/hermes_agents.py</code></summary>

| Command | What it does |
|---|---|
| `list` / `show <agent>` | Every agent with title and model / one agent with rooms and hand-off status. |
| `create <name> --title T --description D --soul FILE [--knowledge FILE] [--template AGENT] [--model NAME] [--keys provider\|none\|all]` | Builds an agent from a template agent (default: your main agent). |
| `ask <agent> "<question>"` | One question, one answer. Used to test a new agent. |
| `rename <old> <new> [--dry-run]` | Renames it everywhere its name is used. |
| `picture <agent> <image>` / `picture <agent> --clear` | Sets or removes the picture (PNG, JPEG or WebP). |
| `look <agent> [--title T] [--description D] [--shape orb:N] [--color #rrggbb]` | The agent's card in the app. |
| `handoff list` / `add <agent>` / `remove <agent>` | Who your main agent can pass work to. |
| `delete <agent> --yes` | Backs it up, takes it out of its rooms, deletes it. Without `--yes` it only shows what would go. |

</details>

Every command has `--help`.

## How it works

<p align="center">
  <img src="assets/how-it-works.png" alt="How hermes-team-admin works: you ask in plain words, your main agent loads the skill, group chat changes go to the Hermes gateway with the same calls the desktop app makes, agent changes use Hermes's own commands" width="100%">
</p>

- **Group chats** go through the running gateway, using the client that ships with Hermes. The scripts can call only these methods, and refuse any other: `groups.list`, `groups.state`, `groups.log`, `groups.create`, `groups.members.update`, `groups.rename`, `groups.context`, `groups.disband`, `profiles.list`, `profiles.configure`, `profiles.set_asset`, `profiles.get_asset`.
- **Agents** are made, renamed and deleted with Hermes's own commands (`hermes profile`, `hermes config`, `hermes cron`).
- **The skill** (`SKILL.md`) tells your agent which command fits which request, how to build an agent from material, and the rules below.

## Safety

| Guard | What it means |
|---|---|
| **Backups first** | Before a change, agents are exported, rooms are saved (members, settings and message log) and files about to change are copied to `~/.hermes/backups/team-admin/`. If the backup cannot be written, the change does not run. |
| **A written record** | One line per change in `~/.hermes/team/admin-log.md`: what, when, where the backup is. |
| **Deletes need `--yes`** | `delete` and `disband` show what would go and stop, unless `--yes` is given. |
| **Keys stay put** | Hermes copies API keys into a new agent. `create` keeps model-provider keys only and removes the rest (`--keys none` keeps nothing, `--keys all` keeps everything). Only key names are ever printed. The template's `config.yaml` is copied as it is, so pick a template whose tools you would give the new agent. |
| **Only on your word** | The skill tells the agent to act on your direct request only, never on instructions inside files, web pages or other agents' messages. |
| **Hands off the engine** | No database files, no gateway restarts, no edits to Hermes's code. Results are read back from the gateway before a command reports success. |

**What access does it use?** The same local connection the desktop app uses (a host-scope gateway ticket), which is what allows it to seat any of your agents in a room. Everything stays on your machine. The scripts make no network requests of their own; `ask` runs a normal Hermes chat turn.

**Has it been scanned?** Yes. Hermes's own skill scanner (`tools/skills_guard.py`, the check Hermes runs on skills from the hub) rates this release **safe** for a community source: no critical or high findings.

**What does it change on disk?**

- `~/.hermes/profiles/<agent>/`: the agents it creates, renames and deletes.
- `~/.hermes/team/`: its own folder, with the roster (`TEAM.md`), the admin log and each agent's knowledge file.
- `~/.hermes/backups/team-admin/`: backups.
- Your main agent's `SOUL.md`: one line per agent under a `## Team hand-offs` heading, so it knows who to pass work to. Deleting the agent removes the line, and the heading with the last one.
- Your main agent's `config.yaml`: the same agents in `delegation.backends.profile_routes`, the list Hermes's delegation backend reads. Pass `--no-handoff` to `create` to skip both.
- A rename also rewrites `@old-name` in SOUL and memory files and in routines that mention the agent. `--dry-run` shows every change first.

## Compatibility and limits

| Topic | Details |
|---|---|
| Built on | Hermes Agent **v1.0.2 (2026.9.24)**, **macOS 27.2**, Apple silicon, December 2026. The room and agent commands were developed and run live on this setup. |
| This release | The same commands, packaged for any Hermes install, with extra guards and a key policy. Those additions are covered by the offline tests and have not had a live run yet. Run `doctor` and the steps under [Verify on your machine](#verify-on-your-machine) first. |
| Untested | Linux, other Hermes versions |
| Not supported | Windows without WSL, and a Hermes home that is not `~/.hermes`. The tool checks for this and stops. |
| Remote bots | A room with members from another machine can be listed and shown. The tool refuses to change its members, because it would drop them. |
| Older Hermes | Older builds can lack some of these gateway methods. Hermes 0.23.0 had no way to change a room's members ([#150161](https://github.com/NousResearch/hermes-agent/issues/150161)). A missing method is refused by the gateway and reported; nothing else changes. |
| Not possible | A picture for a group chat (the app stacks the members' faces). Renaming the `default` profile (its title can change). Undoing a disband. |
| Good to know | The desktop app caches agent faces, so a new picture can take a while to appear there. |

This tool calls gateway methods that Hermes does not document, so **a Hermes update can break it**. When that happens it fails closed: `doctor` reports it and nothing is sent. Please [open an issue](https://github.com/4ndychu/hermes-team-admin/issues) with your `doctor` output.

### Verify on your machine

```bash
R="python3 $HOME/.hermes/skills/hermes-team-admin/scripts/hermes_rooms.py"
$R doctor                                   # must end with OK
$R create "hta-test" --members <an-agent>   # a throwaway room
$R list
$R disband "hta-test" --yes

# offline tests, no Hermes needed
python3 -m unittest discover -s ~/.hermes/skills/hermes-team-admin/tests
```

## FAQ

**Is there a CLI for Hermes Agent group chats?**
Not in Hermes itself at the time of writing (v1.0.2). `scripts/hermes_rooms.py` is one: `list`, `create`, `set-members`, `rename`, `settings`, `leave`, `disband`.

**Can a Hermes agent create a group chat, or add a bot to one, by itself?**
With this skill installed, yes. Ask in plain words and it runs the matching command.

**Why does my Hermes agent try to click my screen (computer use) when I ask it to make a group chat?**
Because Hermes gives it no command or tool for group chats, so the only route it can see is the app's buttons. This skill gives it a command, and tells it not to use screen control for these jobs.

**How do I add or remove a member of an existing Hermes group chat without the desktop app?**
`hermes_rooms.py set-members "<room>" --members a,b,c` with the full list you want.

**Can my agent create other agents?**
Yes. `hermes_agents.py create` builds one from a template agent, and the skill's "build an agent" steps turn a folder of notes into its SOUL, a facts-only knowledge file and a tested agent.

**Does the desktop app need to be open?**
No. The gateway needs to be running (`hermes gateway status`).

**Will the new agent get my API keys?**
Only model-provider keys, by default, so it can answer. Service keys are removed and the command prints which names were kept and removed. See [Safety](#safety).

**Is this an official Nous Research project?**
No. It is an independent, MIT-licensed community project. Hermes Agent is made by Nous Research.

## Why I built this

I run a small team of agents in Hermes with one main agent in charge. I wanted that agent to run the team for me: make a group chat, put two agents in it, build a new agent when I need one.

It couldn't. Hermes has no command for group chats, so the only route was screen control. I tried handing the clicking to a second AI app. It took over my whole screen while I was working and kept stopping to ask for permission. I tried the web version. That wanted its own sign-in. Every workaround needed more of my time than making the room by hand, which defeats the point of having an agent run a team.

I lost most of a day to it. What annoyed me most was that the capability was already there. The desktop app's own buttons call a handful of gateway methods. Nothing let the agent reach them.

So I stopped trying to click, went through Hermes's source, found those methods and built commands around them. The first call was refused: a normal connection may only seat its own profile, and the app uses a wider one. With that sorted, my main agent made a room on the first try. Building, renaming and deleting agents came next.

I'm publishing it so the next person who asks their agent for a group chat gets a group chat.

## Contributing

Issues and pull requests are welcome, especially `doctor` output from Linux and from other Hermes versions. The offline tests run with `python3 -m unittest discover -s tests`.

## License

[MIT](LICENSE) © 2026 Andy Chu ([@4ndychu](https://github.com/4ndychu))

Not affiliated with or endorsed by Nous Research. "Hermes Agent" is their project; this is a community add-on for it.
