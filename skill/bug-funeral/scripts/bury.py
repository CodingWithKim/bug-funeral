#!/usr/bin/env python3
"""Keeps the bug graveyard: validates graves, stores them, builds the page.

  bury.py similar --repo shop --files src/a.ts src/b.ts
  bury.py add < grave.json
  bury.py build

Data lives in ~/bug-graveyard (override with BUG_GRAVEYARD).
Standard library only.
"""
import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

STYLES = ("crematorium", "state-funeral", "straw-mat")
TEXT_FIELDS = ("name", "died", "cause", "killer", "repo", "epitaph", "eulogy", "lesson")
NULLABLE_FIELDS = ("born", "last_words")
REQUIRED = TEXT_FIELDS + NULLABLE_FIELDS + ("files",)
OPTIONAL = ("style", "rises_from")
EPITAPH_MAX_WORDS = 20
EULOGY_WORDS = (50, 120)
STRAW_MAT_MAX_WORDS = 30


class BurialError(Exception):
    """A problem worth one plain sentence to the user."""


# ---------- storage ----------

def graveyard_dir():
    custom = os.environ.get("BUG_GRAVEYARD")
    return Path(custom).expanduser() if custom else Path.home() / "bug-graveyard"


def write_atomic(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def locked(folder):
    """Stop two sessions from burying at once and losing one of the graves."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / ".lock", "a+b") as f:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            except OSError:
                raise BurialError("Another burial is in progress; try again in a moment.")
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
            yield


def load(folder):
    path = folder / "graves.json"
    if not path.exists():
        return []
    try:
        graves = json.loads(path.read_bytes().decode("utf-8-sig"))
        if not isinstance(graves, list):
            raise BurialError("the top level is not a list")
        ids = set()
        for grave in graves:
            check_shape(grave, stored=True)
            if grave["id"] in ids:
                raise BurialError(f"id {grave['id']} appears twice")
            ids.add(grave["id"])
    except (ValueError, BurialError) as e:
        raise BurialError(
            f"{path} is damaged ({e}); nothing was changed. "
            f"Fix it by hand or restore {path.name}.bak."
        )
    return graves


# ---------- validation ----------

def parse_date(value, field):
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value, re.ASCII):
        with contextlib.suppress(ValueError):
            return date.fromisoformat(value)
    raise BurialError(f'"{field}" must be a real date written as YYYY-MM-DD.')


def check_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise BurialError(f'"{field}" must be non-empty text.')
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise BurialError(f'"{field}" contains broken Unicode.')


def check_shape(grave, stored=False):
    """Types and dates: what the page needs in order to render a grave at all."""
    if not isinstance(grave, dict):
        raise BurialError("A grave must be a JSON object.")
    needed = REQUIRED + (OPTIONAL + ("id",) if stored else ())
    missing = [f for f in needed if f not in grave]
    if missing:
        raise BurialError(f"Missing field: {', '.join(missing)}.")
    unknown = sorted(set(grave) - set(REQUIRED + OPTIONAL + (("id",) if stored else ())))
    if unknown:
        raise BurialError(f"Unknown field: {', '.join(unknown)}.")

    for field in TEXT_FIELDS + (("id",) if stored else ()):
        check_text(grave[field], field)
    for field in NULLABLE_FIELDS + ("rises_from",):
        if grave.get(field) is not None:
            check_text(grave[field], field)
    files = grave["files"]
    if not isinstance(files, list) or not files:
        raise BurialError('"files" must be a non-empty list of paths.')
    for f in files:
        check_text(f, "files")
    if grave.get("style", STYLES[0]) not in STYLES:
        raise BurialError(f'"style" must be one of: {", ".join(STYLES)}.')
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", grave["killer"]):
        raise BurialError('"killer" must be a commit hash of at least 7 characters.')

    died = parse_date(grave["died"], "died")
    if grave["born"] is not None and parse_date(grave["born"], "born") > died:
        raise BurialError(
            f"Dates are reversed: born {grave['born']}, but died {grave['died']}."
        )


def normalize_files(files):
    cleaned = (re.sub(r"^(\./)+", "", f.strip().replace("\\", "/")) for f in files)
    return list(dict.fromkeys(cleaned))


def words(text):
    return len(text.split())


def check_wording(grave):
    count = words(grave["epitaph"])
    if count > EPITAPH_MAX_WORDS:
        raise BurialError(f"The epitaph has {count} words; the limit is {EPITAPH_MAX_WORDS}.")
    count = words(grave["eulogy"])
    if grave["style"] == "straw-mat":
        if count > STRAW_MAT_MAX_WORDS:
            raise BurialError(
                f"A straw-mat eulogy is one sentence of at most {STRAW_MAT_MAX_WORDS} words; "
                f"this has {count}."
            )
    elif not EULOGY_WORDS[0] <= count <= EULOGY_WORDS[1]:
        low, high = EULOGY_WORDS
        raise BurialError(f"The eulogy has {count} words; it needs {low} to {high}.")


def prepare(raw, graves):
    """Turn raw input into a grave that is safe to store, or raise."""
    check_shape(raw)
    grave = {f: raw[f].strip() if isinstance(raw[f], str) else raw[f] for f in REQUIRED}
    grave["killer"] = grave["killer"].lower()
    grave["files"] = normalize_files(grave["files"])
    grave["style"] = raw.get("style", STYLES[0])
    grave["rises_from"] = raw.get("rises_from")
    check_wording(grave)

    for old in graves:
        a, b = old["killer"], grave["killer"]
        # Short hashes come in different lengths, so compare by prefix.
        if old["repo"] == grave["repo"] and (a.startswith(b) or b.startswith(a)):
            raise BurialError(
                f'Commit {b} in {grave["repo"]} already has a grave: "{old["name"]}" ({old["id"]}).'
            )

    if grave["rises_from"] is not None:
        old = next((g for g in graves if g["id"] == grave["rises_from"]), None)
        if old is None:
            raise BurialError(f'"rises_from" points to {grave["rises_from"]}, which does not exist.')
        if old["repo"] != grave["repo"]:
            raise BurialError('"rises_from" points to a grave in a different repo.')
        if old["died"] > grave["died"]:
            raise BurialError(
                f'"rises_from" points to a bug that died later ({old["died"]}) than this one.'
            )
        later = next((g for g in graves if g["rises_from"] == old["id"]), None)
        if later:
            raise BurialError(
                f'{old["id"]} has already risen once; point "rises_from" at {later["id"]} instead.'
            )

    seed = f"{grave['repo']}\n{grave['killer']}".encode("utf-8")
    return {"id": hashlib.sha256(seed).hexdigest()[:10], **grave}


# ---------- derived facts ----------

def lifespan(grave):
    if grave["born"] is None:
        return None
    return (date.fromisoformat(grave["died"]) - date.fromisoformat(grave["born"])).days


def past_lives(grave, by_id):
    """Ids of earlier burials, newest first. Survives hand-edited loops."""
    seen = []
    previous = grave["rises_from"]
    while previous in by_id and previous not in seen and previous != grave["id"]:
        seen.append(previous)
        previous = by_id[previous]["rises_from"]
    return seen


def summarize(graves):
    by_id = {g["id"]: g for g in graves}
    aged = [(lifespan(g), g["id"]) for g in graves if g["born"] is not None]
    risen = Counter()
    for g in graves:
        old = by_id.get(g["rises_from"])
        if old:
            # Blame the files both burials share; after a rename there may be none.
            shared = set(g["files"]) & set(old["files"])
            for f in shared or g["files"]:
                risen[g["repo"], f] += 1
    # Ties break alphabetically so the page is the same on every build.
    top = min(risen.items(), key=lambda kv: (-kv[1], kv[0])) if risen else None
    return {
        "total": len(graves),
        "average_days": round(sum(d for d, _ in aged) / len(aged), 1) if aged else None,
        "oldest_id": max(aged, key=lambda pair: pair[0])[1] if aged else None,
        "most_risen": {"repo": top[0][0], "file": top[0][1], "times": top[1]} if top else None,
    }


# ---------- page ----------

def render(graves):
    by_id = {g["id"]: g for g in graves}
    data = {
        "stats": summarize(graves),
        "graves": [
            {**g, "days": lifespan(g), "past": past_lives(g, by_id)} for g in graves
        ],
    }
    # The page only ever inserts this through textContent. Escaping <, > and &
    # here keeps a "</script>" in some error message from ending the data block.
    blob = json.dumps(data, ensure_ascii=False)
    for char in "<>&":
        blob = blob.replace(char, f"\\u{ord(char):04x}")
    return PAGE.replace("__GRAVES__", blob, 1)


def write_page(folder, page):
    path = folder / "index.html"
    write_atomic(path, page.encode("utf-8"))
    return path


# ---------- commands ----------

def cmd_similar(args):
    folder = graveyard_dir()
    graves = load(folder)
    by_id = {g["id"]: g for g in graves}
    wanted = set(normalize_files(args.files))
    risen_to = {g["rises_from"]: g["id"] for g in graves if g["rises_from"]}
    matches = [
        {
            "id": g["id"],
            "name": g["name"],
            "cause": g["cause"],
            "lesson": g["lesson"],
            "died": g["died"],
            "killer": g["killer"],
            "shared_files": sorted(wanted & set(g["files"])),
            "burial_number": len(past_lives(g, by_id)) + 1,
            "already_risen_as": risen_to.get(g["id"]),
        }
        for g in graves
        if g["repo"] == args.repo and wanted & set(g["files"])
    ]
    matches.sort(key=lambda m: m["died"], reverse=True)
    print(json.dumps(matches, ensure_ascii=False, indent=2))


def cmd_add(_args):
    try:
        raw = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    except ValueError as e:
        raise BurialError(f"The input is not valid UTF-8 JSON ({e}).")
    folder = graveyard_dir()
    check_shape(raw)  # fail before creating any folder
    with locked(folder):
        graves = load(folder)
        grave = prepare(raw, graves)
        graves.append(grave)
        page = render(graves)
        path = folder / "graves.json"
        if path.exists():
            write_atomic(folder / "graves.json.bak", path.read_bytes())
        write_atomic(path, (json.dumps(graves, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        try:
            page_path = write_page(folder, page)
        except OSError as e:
            raise BurialError(
                f"{grave['id']} was buried, but the page could not be written ({e}); "
                'run "build", not "add", to retry.'
            )
    number = len(past_lives(grave, {g["id"]: g for g in graves})) + 1
    print(f"Buried {grave['id']} (burial no. {number}).")
    print(f"Graveyard: {page_path}")


def cmd_build(_args):
    folder = graveyard_dir()
    with locked(folder):
        page_path = write_page(folder, render(load(folder)))
    print(f"Graveyard: {page_path}")


def main(argv=None):
    # Windows consoles and pipes often default to a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Keep the bug graveyard.")
    sub = parser.add_subparsers(dest="command", required=True)
    similar = sub.add_parser("similar", help="list old graves that share files")
    similar.add_argument("--repo", required=True)
    similar.add_argument("--files", required=True, nargs="+")
    similar.set_defaults(run=cmd_similar)
    sub.add_parser("add", help="bury one grave read from stdin").set_defaults(run=cmd_add)
    sub.add_parser("build", help="rebuild the page").set_defaults(run=cmd_build)
    args = parser.parse_args(argv)
    try:
        args.run(args)
    except BurialError as e:
        print(e, file=sys.stderr)
        return 1
    except OSError as e:
        print(f"Could not read or write the graveyard: {e}", file=sys.stderr)
        return 1
    return 0


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>Bug Graveyard</title>
<style>
:root {
  color-scheme: dark;
  --sky: #0e1c22;
  --dusk: #24403f;
  --ground: #14211c;
  --hill: #1a2d29;
  --grass: #6d8a5c;
  --bone: #ece6d4;
  --mist: #a9b8ae;
  --ember: #f28a4b;
  --marigold: #f6b73c;
  --paper: #ebe4d0;
  --ink: #1d2623;
  --ink-soft: #4c5751;
  --serif: "Palatino Linotype", Palatino, "Book Antiqua", "URW Palladio L", Georgia, serif;
  --mono: Consolas, "SF Mono", Menlo, "DejaVu Sans Mono", monospace;
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
html { background: var(--ground); }
body { margin: 0; color: var(--bone); font: 1.0625rem/1.55 var(--serif); }
button, select { font: inherit; color: inherit; }
button { cursor: pointer; }
:focus-visible { outline: 3px solid var(--marigold); outline-offset: 3px; }
.wrap { width: min(1180px, 100% - 2.5rem); margin-inline: auto; }

.sky { position: relative; overflow: hidden; background: linear-gradient(var(--sky), var(--dusk)); }
.sky .wrap { position: relative; z-index: 1; padding: 3.5rem 0 11rem; }
h1 { margin: 0; font-size: clamp(2.6rem, 7vw, 5rem); line-height: 1; font-weight: 400; letter-spacing: -.02em; }
.sky p { margin: 1rem 0 0; max-width: 26rem; color: #c9d3c8; font-size: 1.15rem; }
.scene { position: absolute; right: 0; bottom: -1px; width: max(100%, 1200px); height: 340px; }
.smoke { animation: drift 9s ease-in-out infinite alternate; transform-origin: 912px 130px; }
@keyframes drift { to { transform: skewX(-9deg) translateX(8px); } }

.stats { display: grid; grid-template-columns: .6fr 1fr 1.6fr 1.8fr; gap: 1.5rem 2.5rem; margin-block: .75rem 0; }
.stats div { min-width: 0; }
.stats dt { color: var(--mist); font-size: .95rem; }
.stats dd { margin: .1rem 0 0; font-size: 1.35rem; line-height: 1.25; overflow-wrap: anywhere; }
.stats dd small { display: block; margin-top: .2rem; color: var(--mist); font-size: .95rem; }
.stats button { padding: 0; border: 0; background: none; text-align: left; text-decoration: underline; text-decoration-color: var(--ember); text-underline-offset: .2em; }
.clamp { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; }

.tools { display: flex; flex-wrap: wrap; align-items: end; gap: 1rem 1.5rem; margin-block: 2.5rem 1rem; }
.tools label { display: grid; gap: .25rem; color: var(--mist); font-size: .95rem; min-width: 0; }
.tools select { max-width: 100%; min-height: 2.75rem; padding: .4rem .7rem; color: var(--bone); background: var(--hill); border: 1px solid #58706a; border-radius: 3px; font-size: 1rem; }
.tools output { margin-left: auto; color: var(--mist); }

.graves { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(210px, 50%), 1fr)); row-gap: 1.5rem; margin: 0; padding: 0 0 4rem; list-style: none; }
.plot { position: relative; min-width: 0; }
.turf { position: absolute; inset: auto 0 0; width: 100%; height: 34px; pointer-events: none; }
.stone { position: relative; display: block; width: min(210px, 100% - 10px); aspect-ratio: 220 / 270; margin: 0 auto 14px; padding: 0; border: 0; background: none; color: var(--ink); }
.stone > svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; }
.stone .face { transition: filter .2s; }
.stone:hover .face { filter: brightness(1.12); }
.carving { position: absolute; inset: 21% 15% 15%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: .4rem; text-align: center; }
.carving b { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 4; overflow: hidden; max-width: 100%; font-size: 1.12rem; line-height: 1.2; overflow-wrap: anywhere; text-shadow: 0 1px 0 #ffffff55; }
.carving b.long { font-size: .95rem; -webkit-line-clamp: 5; }
.carving span { font-size: .84rem; line-height: 1.3; }
.carving .again { padding: 0 .4rem; color: #7d2411; border: 1.5px solid; border-radius: 2px; font-weight: 700; transform: rotate(-3deg); }
.flowers { min-height: 1.5rem; margin: 0; padding-bottom: 38px; text-align: center; color: var(--marigold); font-size: .9rem; }
.plot .flowers { position: absolute; inset: 100% 0 auto; padding: 0; }
.plot { margin-bottom: 1.6rem; }
.empty { margin: 4rem auto 7rem; max-width: 30rem; text-align: center; font-size: 1.4rem; line-height: 1.45; }

dialog { width: min(660px, 100% - 1.5rem); max-height: calc(100dvh - 2rem); padding: 0; border: 0; border-radius: 3px; color: var(--ink); background: var(--paper); box-shadow: 0 20px 70px #000a; }
dialog::backdrop { background: #081013cc; }
.record { padding: clamp(1.4rem, 5vw, 2.6rem); }
.record h2 { margin: 0; font-size: clamp(1.6rem, 5vw, 2.2rem); line-height: 1.12; font-weight: 400; overflow-wrap: anywhere; }
.record .life { margin: .6rem 0 0; color: var(--ink-soft); }
.record .epitaph { margin: 1.5rem 0; font-size: 1.3rem; line-height: 1.4; font-style: italic; }
.record p, .record dd { overflow-wrap: anywhere; white-space: pre-line; }
.record dl { margin: 1.75rem 0 0; }
.record dt { margin-top: 1.1rem; font-weight: 700; }
.record dd { margin: .15rem 0 0; }
.record code, .record pre { font: .9rem/1.5 var(--mono); overflow-wrap: anywhere; }
.record pre { margin: .3rem 0 0; padding: .7rem .9rem; white-space: pre-wrap; background: #d9d1ba; max-height: 14rem; overflow: auto; }
.record dd code { display: block; }
.record dd button { display: block; min-height: 2rem; padding: 0; border: 0; background: none; text-align: left; text-decoration: underline; }
.record :focus-visible, dialog :focus-visible { outline-color: #a33a16; }
#dead:focus-visible { outline: none; }
.acts { position: sticky; bottom: 0; display: flex; flex-wrap: wrap; gap: .75rem; padding: 1rem clamp(1.4rem, 5vw, 2.6rem); background: var(--paper); border-top: 1px solid #b9b19a; }
.acts button { min-height: 2.75rem; padding: .4rem 1.1rem; border: 1px solid var(--ink); border-radius: 3px; background: none; }
.acts .give { background: var(--ink); color: var(--bone); }
.acts button:hover { box-shadow: 0 0 0 1px var(--ink); }

@media (max-width: 760px) {
  .stats { grid-template-columns: 2fr 3fr; }
  .stats .wide { grid-column: 1 / -1; }
  .sky .wrap { padding: 2.25rem 0 13rem; }
  .scene { width: max(100%, 720px); height: 204px; }
  .tools label { flex: 1 1 9rem; }
  .tools select { width: 100%; }
  .tools output { margin: 0; width: 100%; }
}
@media (max-width: 480px) {
  .carving { inset: 20% 12% 13%; gap: .25rem; }
  .carving b { font-size: 1rem; }
  .carving b.long { font-size: .84rem; }
  .carving span { font-size: .78rem; }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation: none !important; transition: none !important; }
}
</style>
</head>
<body>
<header class="sky">
  <svg class="scene" viewBox="0 0 1200 340" preserveAspectRatio="xMaxYMax slice" aria-hidden="true">
    <path d="M1046 62c12-9 31-9 42 2 12 12 12 31 1 43-11 11-30 13-43 3 17 1 29-9 30-24 1-13-11-25-30-24z" fill="#ece6d4"/>
    <g fill="#ece6d4"><circle cx="640" cy="70" r="1.6"/><circle cx="742" cy="38" r="1.2"/><circle cx="1150" cy="150" r="1.5"/><circle cx="985" cy="40" r="1.4"/><circle cx="560" cy="140" r="1.1"/><circle cx="820" cy="96" r="1.3"/></g>
    <path d="M0 262c120-34 214-20 330-32 150-16 246 20 390-6 130-24 292-30 480 8v110H0z" fill="#1f3835"/>
    <g class="smoke" fill="none" stroke="#a9b8ae" stroke-linecap="round" opacity=".55">
      <path d="M912 128c-16-20 14-32 0-52-13-19 12-30 3-52" stroke-width="7"/>
      <path d="M919 126c-6-17 17-27 7-45-9-17 15-25 9-41" stroke-width="3"/>
    </g>
    <g fill="#0c1719">
      <path d="M901 134l25-1 5 122-36 1z"/><path d="M896 128l35-1 1 9-36 1z"/>
      <path d="M826 208l58-30 61 29 1 66-119 2z"/><path d="M940 226l78-1 2 48-80 1z"/>
    </g>
    <g fill="#f28a4b"><path d="M872 272l1-31c1-15 23-16 24 0l1 31z"/><path d="M958 238l13-1 1 14-14 1zM986 237l13 1-1 13-13 1z" opacity=".75"/></g>
    <path d="M0 296c96-22 180-10 292-16 128-7 208 14 338 2 142-13 210-20 330-14 92 4 160 0 240 10v62H0z" fill="#14211c"/>
    <g fill="none" stroke="#6d8a5c" stroke-width="2" stroke-linecap="round" opacity=".7"><path d="M770 275l-4-13M775 275l1-16M781 275l6-12M1062 270l-5-12M1067 270l1-15M1073 270l5-10M560 287l-4-12M565 287l2-14"/></g>
  </svg>
  <div class="wrap">
    <h1>Bug Graveyard</h1>
    <p>They were features once, briefly, to someone.</p>
  </div>
</header>
<main class="wrap">
  <noscript><p>The headstones are drawn with JavaScript. Turn it on to visit.</p></noscript>
  <dl class="stats" id="stats"></dl>
  <div class="tools" id="tools" hidden>
    <label>Project <select id="repo"></select></label>
    <label>Order
      <select id="order">
        <option value="newest">Newest grave</option>
        <option value="oldest">Oldest grave</option>
        <option value="longest">Longest life</option>
        <option value="shortest">Shortest life</option>
      </select>
    </label>
    <output id="shown"></output>
  </div>
  <ul class="graves" id="graves"></ul>
</main>
<dialog id="dialog" aria-labelledby="dead">
  <div class="record" id="record"></div>
  <div class="acts">
    <button class="give" id="give" type="button">Leave a flower</button>
    <button id="close" type="button">Close</button>
  </div>
</dialog>
<script type="application/json" id="data">__GRAVES__</script>
<script>
"use strict";
const { stats, graves } = JSON.parse(document.getElementById("data").textContent);
const byId = new Map(graves.map(g => [g.id, g]));
const $ = id => document.getElementById(id);

// Every piece of grave data goes through here as text, never as markup.
function el(tag, props, ...kids) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  node.append(...kids.filter(k => k != null));
  return node;
}
function svg(tag, attrs, ...kids) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  node.append(...kids);
  return node;
}

const plural = (n, word) => `${n.toLocaleString("en")} ${word}${n === 1 ? "" : "s"}`;
const age = d => d === null ? "Lifespan unknown" : d === 0 ? "Less than a day" : plural(d, "day");
const ordinal = n => {
  const rest = n % 100;
  return n + (rest > 10 && rest < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th");
};

/* Flowers, kept in this browser only */
const STORE = "bug-graveyard-flowers";
let flowers = {};
try { flowers = JSON.parse(localStorage.getItem(STORE)) || {}; } catch {}
const flowerCount = id => Number.isInteger(flowers[id]) && flowers[id] > 0 ? flowers[id] : 0;
function leaveFlower(id) {
  flowers[id] = flowerCount(id) + 1;
  try { localStorage.setItem(STORE, JSON.stringify(flowers)); } catch {}
}

/* Headstones: everything random is seeded by the id, so a grave never changes */
function seeded(id) {
  let h = 2166136261;
  for (const c of id) h = Math.imul(h ^ c.codePointAt(0), 16777619);
  return () => {
    h = h + 0x6D2B79F5 | 0;
    let t = Math.imul(h ^ h >>> 15, 1 | h);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
    return ((t ^ t >>> 14) >>> 0) / 4294967296;
  };
}
const line = (x1, y1, x2, y2, n) => Array.from({ length: n }, (_, i) =>
  [x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n]);
const arc = (cx, cy, rx, ry, from, to, n) => Array.from({ length: n }, (_, i) => {
  const a = (from + (to - from) * i / n) * Math.PI / 180;
  return [cx + rx * Math.cos(a), cy + ry * Math.sin(a)];
});
const SHAPES = [
  () => [...line(18, 262, 16, 92, 9), ...arc(110, 92, 94, 82, 180, 360, 16), ...line(204, 92, 202, 262, 9), [202, 262]],
  () => [...line(20, 262, 18, 104, 8), ...arc(196, 104, 178, 100, 180, 241, 9), [110, 15], [110, 15], ...arc(24, 104, 178, 100, 304, 360, 8), ...line(202, 104, 200, 262, 8), [200, 262]],
  () => [...line(16, 262, 15, 66, 10), ...line(15, 66, 44, 64, 2), ...line(44, 64, 46, 44, 2), ...arc(110, 44, 64, 34, 180, 360, 12), ...line(174, 44, 176, 64, 2), ...line(176, 64, 205, 66, 2), ...line(205, 66, 204, 262, 10), [204, 262]],
];
const STONES = ["#9ba69c", "#b0ad9c", "#8fa0a0", "#a69f92"];

function sketch(points, rnd, wobble) {
  const p = points.map(([x, y]) => [x + (rnd() - .5) * wobble, y + (rnd() - .5) * wobble]);
  let d = `M${p[0][0].toFixed(1)} ${p[0][1].toFixed(1)}`;
  for (let i = 1; i < p.length - 1; i++) {
    const mx = (p[i][0] + p[i + 1][0]) / 2, my = (p[i][1] + p[i + 1][1]) / 2;
    d += `Q${p[i][0].toFixed(1)} ${p[i][1].toFixed(1)} ${mx.toFixed(1)} ${my.toFixed(1)}`;
  }
  const last = p[p.length - 1];
  return d + `L${last[0].toFixed(1)} ${last[1].toFixed(1)}`;
}

function drawStone(id) {
  const rnd = seeded(id);
  const outline = SHAPES[Math.floor(rnd() * SHAPES.length)]();
  const fill = STONES[Math.floor(rnd() * STONES.length)];
  const art = svg("svg", { viewBox: "0 0 220 270", "aria-hidden": "true" });
  const face = svg("g", { class: "face" });
  face.append(
    svg("path", { d: sketch(outline, rnd, 3) + "Z", fill: "#50605a", transform: "translate(7 3)" }),
    svg("path", { d: sketch(outline, rnd, 3) + "Z", fill }),
  );
  const pen = { fill: "none", stroke: "#1d2623", "stroke-linecap": "round" };
  face.append(
    svg("path", { ...pen, d: sketch(outline, rnd, 3.5), "stroke-width": 2.4 }),
    svg("path", { ...pen, d: sketch(outline, rnd, 6), "stroke-width": .9, opacity: .6 }),
  );
  let hatch = "";
  for (let i = 0; i < 9; i++) {
    const y = 150 + i * 11 + rnd() * 5;
    hatch += `M${(198 - rnd() * 3).toFixed(1)} ${y.toFixed(1)}l${(-9 - rnd() * 11).toFixed(1)} ${(7 + rnd() * 4).toFixed(1)}`;
  }
  face.append(svg("path", { ...pen, d: hatch, "stroke-width": 1.1, opacity: .5 }));
  if (rnd() < .5) {
    const left = rnd() < .5, x = left ? 17 : 203, dir = left ? 1 : -1, y = 110 + rnd() * 30;
    face.append(svg("path", { ...pen, "stroke-width": 1.5,
      d: `M${x} ${y}l${9 * dir} ${6 + rnd() * 4}l${-2 * dir} 9l${8 * dir} ${8 + rnd() * 6}l${-3 * dir} 8` }));
  }
  const mossy = rnd() < .5 ? [22, 1] : [198, -1];
  for (let i = 0; i < 8; i++) {
    const r = 9 - i * .8 + rnd() * 3;
    face.append(svg("ellipse", { cx: mossy[0] + mossy[1] * i * 8, cy: 262, rx: r + 2, ry: r * (1.5 - i * .1), fill: "#5a7547" }));
  }
  art.append(face, svg("g", { class: "bouquet" }));
  return art;
}

function drawFlowers(plot, id) {
  const count = flowerCount(id), rnd = seeded("flowers" + id);
  const bouquet = plot.querySelector(".bouquet");
  bouquet.replaceChildren();
  for (let i = 0; i < Math.min(count, 14); i++) {
    const x = 110 + (i % 2 ? 1 : -1) * (6 + Math.ceil(i / 2) * 12) + rnd() * 6;
    const y = 244 + rnd() * 12;
    const bloom = svg("g", {});
    bloom.append(svg("path", { d: `M${x} ${y}q${rnd() * 8 - 4} 12 0 24`, stroke: "#55703f", "stroke-width": 2.5, fill: "none" }));
    for (let p = 0; p < 5; p++) {
      const a = p * 1.257 + rnd() * .3;
      bloom.append(svg("circle", { cx: x + Math.cos(a) * 4.6, cy: y + Math.sin(a) * 4.6, r: 4, fill: i % 3 ? "#f6b73c" : "#f28a4b" }));
    }
    bloom.append(svg("circle", { cx: x, cy: y, r: 2.6, fill: "#7d2411" }));
    bouquet.append(bloom);
  }
  plot.querySelector(".flowers").textContent = count ? plural(count, "flower") : "";
}

function drawTurf(id) {
  const rnd = seeded("turf" + id);
  let blades = "";
  for (let i = 0; i < 26; i++) {
    const x = rnd() * 220;
    blades += `M${x.toFixed(1)} 19l${(rnd() * 8 - 4).toFixed(1)} ${(-5 - rnd() * 11).toFixed(1)}`;
  }
  const mid = () => (18 + rnd() * 4 - 2).toFixed(1);
  // Both ends sit at y=18 so neighbouring plots join into one line of ground.
  return svg("svg", { class: "turf", viewBox: "0 0 220 34", preserveAspectRatio: "none", "aria-hidden": "true" },
    svg("path", { d: `M0 18Q55 ${mid()} 110 18T220 18V34H0Z`, fill: "#14211c" }),
    svg("path", { d: `M0 18Q55 ${mid()} 110 18T220 18${blades}`, fill: "none", stroke: "#6d8a5c", "stroke-width": 1.7, "stroke-linecap": "round" }));
}

// Let long identifiers wrap between words instead of in the middle of one.
const breakable = text => text.split(/(?<=[a-z])(?=[A-Z])|(?<=[._\/])/)
  .flatMap((part, i) => i ? [el("wbr"), part] : [part]);

const plots = new Map();
function makePlot(g) {
  const nth = g.past.length + 1;
  const stone = el("button", { type: "button", className: "stone", onclick: () => open(g.id) },
    drawStone(g.id),
    el("span", { className: "carving" },
      el("b", { className: g.name.length > 38 ? "long" : "" }, ...breakable(g.name)),
      el("span", {}, g.born ? `${g.born} to ` : "Birth unknown, ", el("br"), g.born ? g.died : `d. ${g.died}`),
      nth > 1 ? el("span", { className: "again" }, `${ordinal(nth)} burial`) : null));
  const plot = el("li", { className: "plot" }, stone, drawTurf(g.id), el("p", { className: "flowers" }));
  drawFlowers(plot, g.id);
  return plot;
}

/* The burial record */
let current = null;
function open(id) {
  const g = byId.get(id);
  current = id;
  const fact = (label, ...body) => [el("dt", {}, label), el("dd", {}, ...body)];
  const nth = g.past.length + 1;
  const facts = el("dl", {}, ...fact("Cause of death", g.cause));
  if (g.last_words) facts.append(...fact("Last words", el("pre", { tabIndex: 0 }, g.last_words)));
  facts.append(...fact("So it doesn't happen again", g.lesson));
  if (g.past.length) facts.append(...fact("Buried before as", ...g.past.map(old =>
    el("button", { type: "button", onclick: () => open(old) }, `${byId.get(old).name} (${byId.get(old).died})`))));
  facts.append(
    ...fact("Killed by", el("code", {}, `${g.killer} in ${g.repo}`)),
    ...fact("Scene of death", ...g.files.map(f => el("code", {}, f))));
  $("record").replaceChildren(
    el("h2", { id: "dead", tabIndex: -1 }, g.name),
    el("p", { className: "life" },
      `${g.born ? `Born ${g.born}` : "Birth date unknown"}, died ${g.died}.` +
      (g.days === null ? "" : ` Lived ${age(g.days).toLowerCase()}.`) +
      (nth > 1 ? ` This is its ${ordinal(nth)} burial.` : "")),
    el("p", { className: "epitaph" }, g.epitaph),
    el("p", {}, g.eulogy),
    facts);
  showGive();
  if (!$("dialog").open) $("dialog").showModal();
  $("dialog").scrollTop = 0;
  $("dead").focus({ preventScroll: true });
}
function showGive() {
  const n = flowerCount(current);
  $("give").textContent = n ? `Leave a flower (${n.toLocaleString("en")})` : "Leave a flower";
}
$("give").onclick = () => { leaveFlower(current); showGive(); drawFlowers(plots.get(current), current); };
$("close").onclick = () => $("dialog").close();
$("dialog").onclick = e => { if (e.target === $("dialog")) $("dialog").close(); };

/* Numbers, filter, order */
function showStats() {
  const row = (label, value, note, wide) => el("div", { className: wide ? "wide" : "" },
    el("dt", {}, label), el("dd", {}, value, note ? el("small", {}, note) : null));
  const oldest = byId.get(stats.oldest_id), risen = stats.most_risen;
  $("stats").append(
    row("Graves", stats.total.toLocaleString("en")),
    row("Average lifespan", stats.average_days === null ? "Unknown" : plural(stats.average_days, "day")),
    row("Longest-lived", oldest
      ? el("button", { type: "button", onclick: () => open(oldest.id) }, el("span", { className: "clamp" }, oldest.name))
      : "Unknown", oldest ? age(oldest.days) : null, true),
    row("Most haunted file", risen ? risen.file : "None yet",
      risen ? `${risen.repo}, risen ${plural(risen.times, "time")}` : null, true));
}

const ORDERS = {
  newest: (a, b) => b.died.localeCompare(a.died),
  oldest: (a, b) => a.died.localeCompare(b.died),
  longest: (a, b) => (b.days ?? -1) - (a.days ?? -1),
  shortest: (a, b) => (a.days ?? Infinity) === (b.days ?? Infinity) ? 0 : (a.days ?? Infinity) - (b.days ?? Infinity),
};
function show() {
  const repo = $("repo").selectedIndex > 0 ? $("repo").value : null;
  const list = graves.filter(g => repo === null || g.repo === repo).sort(ORDERS[$("order").value]);
  $("graves").replaceChildren(...list.map(g => plots.get(g.id)));
  $("shown").textContent = plural(list.length, "grave");
}

if (graves.length) {
  for (const g of graves) plots.set(g.id, makePlot(g));
  $("repo").append(el("option", { value: "" }, "All projects"),
    ...[...new Set(graves.map(g => g.repo))].sort().map(r => el("option", { value: r }, r)));
  $("repo").onchange = $("order").onchange = show;
  $("tools").hidden = false;
  showStats();
  show();
} else {
  $("graves").replaceWith(el("p", { className: "empty" },
    "No one is buried here. It's not that there are no bugs. We just haven't found them yet."));
}
</script>
</body>
</html>
"""


if __name__ == "__main__":
    sys.exit(main())
