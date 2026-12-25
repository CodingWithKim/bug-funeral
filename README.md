# Bug Funeral

[![Tests](https://github.com/CodingWithKim/bug-funeral/actions/workflows/test.yml/badge.svg)](https://github.com/CodingWithKim/bug-funeral/actions/workflows/test.yml)
[![Claude Code skill](https://img.shields.io/badge/Claude%20Code-skill-D97757)](#install)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)
![Eulogies: overwrought](https://img.shields.io/badge/eulogies-overwrought-ff69b4)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

You fixed the bug. Now give it a proper goodbye. **The grief is exaggerated, the cause of death is not.**

Bug Funeral is a Claude Code skill. It reads the fix, works out what really went wrong and when the bug was born, writes a eulogy, and adds a headstone to a graveyard page shared by all your projects.

![The graveyard page at night: a crematorium on a hill, statistics, and a row of hand-drawn headstones](docs/graveyard.png)

<sub>These twelve bugs are made up. Yours will be real.</sub>

## Use

| Command | What it does |
|---|---|
| `/bug-funeral` | Buries the bug fixed in the latest commit |
| `/bug-funeral a1b2c3d` | Buries the bug fixed in that commit |
| `/bug-funeral a1b2c3d state-funeral` | The same, in another style |
| `/bug-funeral graveyard` | Rebuilds the page and tells you where it is |

| Style | Tone |
|---|---|
| `crematorium` (default) | The ex who realised too late |
| `state-funeral` | Flags at half-mast, a nation in mourning |
| `straw-mat` | One sentence, then back to work. For typos |

## What a burial looks like

<img src="docs/record.png" width="560" alt="A burial record for 'The First Page Nobody Ever Saw', with its dates, epitaph, eulogy, cause of death and lesson">

## The useful part

When a fix touches a file that already has a grave, the skill checks whether the same cause has come back. If so, the new headstone reads "2nd burial", then "3rd burial", and the page names your **most haunted file**. That is probably the one to refactor.

## Install

You need [Claude Code](https://claude.com/claude-code), git, and Python 3.10 or later, available as `python3`.

Windows (PowerShell):

```powershell
git clone https://github.com/CodingWithKim/bug-funeral.git
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
Copy-Item -Recurse -Force bug-funeral\skill\bug-funeral "$HOME\.claude\skills\"
```

macOS / Linux:

```bash
git clone https://github.com/CodingWithKim/bug-funeral.git
mkdir -p ~/.claude/skills
cp -R bug-funeral/skill/bug-funeral ~/.claude/skills/
```

Then start a new conversation in a project where you have just committed a fix, and type `/bug-funeral`.

## How it works

Claude does the detective work and the writing. A small script, `bury.py`, does the bookkeeping, so the records can't be mangled by a model:

- **Honest dates.** Claude traces the faulty lines with `git blame` and is told to look past commits that only moved or reformatted them. If the birth date can't be found, the headstone says "Birth unknown".
- **Careful storage.** The script refuses missing fields, reversed dates and burying the same commit twice. It keeps a backup, and stops without touching anything if the data file is damaged.
- **An offline page.** One HTML file that loads nothing from the internet. Text from error messages is only ever shown as text, even if it contains `<script>`.
- **No blame.** The skill is told to tease the bug, never the person who wrote it.

Your graves live in `~/bug-graveyard/`, separate from the skill, so updating it won't disturb them. Set `BUG_GRAVEYARD` to use another folder. Flowers are saved only in your browser.

The skill is told to leave out passwords, tokens and customer data, but that is an instruction to Claude, not something the script enforces. Read a record before you share the page.

## Run the tests

```bash
cd skill/bug-funeral/scripts
python3 -m unittest test_bury
```

## License

[MIT](LICENSE)
