#!/usr/bin/env python3
"""Same on every platform: an app's feature list, and the checks on it (docs/services/same-on-every-platform.md).

Each app keeps `features.json` in the folder above its phone folders (gameshelf: slate/features.json; Carefully: the
repository's top). It records, for each thing a person can see or do, whether each platform has it, is behind, differs on
purpose, or doesn't have it because it belongs elsewhere. This file has no imports beyond Python's own, because app
repositories carry a copy of it for their pull-request check.

    features.py check [LIST...]                    every list in the repository is valid (or the ones named)
    features.py behind PLATFORM [LIST...]          what is behind on web, ios or android, and for how long
    features.py pr --base SHA --head SHA           the pull-request check (the PR's description comes from $PR_BODY)
    features.py install                            copy this file, vocabulary.json and the workflow into this repository
    features.py init APP [--web PATH ...]          a starting list for APP from its ServiceHouse record, then install
    features.py vocabulary                         (ServiceHouse only) rewrite vocabulary.json from the catalog

The pull-request check fails when a PR changes a platform's paths without changing that app's feature list, unless the
description has a line starting "Same on every platform:" saying nothing a person sees changed. It also runs the list's
`rules_check` commands (each game's "has the app drifted from the website" check) from the repository's top.
"""
import argparse, datetime, json, os, posixpath, re, shutil, subprocess, sys

PLATFORMS = ("web", "ios", "android")
STATES = {"has": (), "behind": ("since",), "differs": ("why", "decided"), "not-here": ("why",), "wanted": ()}
NAME = "features.json"
SKIP = "same on every platform:"
COPY = ".github/servicehouse/features.py"
VOCAB_COPY = ".github/servicehouse/vocabulary.json"
WORKFLOW = ".github/workflows/same-on-every-platform.yml"
VOCABULARY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vocabulary.json")

# Closed lists (docs/services/wanted.md section 3). Anything else is refused, so every app's list reads the same way. The
# keys lists used before 2026-12-10 stay allowed: a row's note, an entry's since, pr, why, decided, note and how (That Would
# Be Yes: where a person finds it on that platform), and the list's app and note.
TOP_KEYS = ("paths", "rules_check", "features", "app", "note", "audiences")
ROW_KEYS = ("id", "what") + PLATFORMS + ("service", "need", "asked", "when", "for", "uses", "note")
ENTRY_KEYS = ("state", "why", "since", "pr", "decided", "note", "how")
ASKED_KEYS = ("by", "why", "date")
ASKED_BY = ("david", "customer", "session", "servicehouse")
WHEN = ("now", "next", "later")
AUDIENCE_KEYS = ("name", "platforms", "mostly")
MOSTLY = {"web-computer": ("web",), "web-phone": ("web",), "phone-app": ("ios", "android")}
APP_ONLY = "app-only"
PROPOSED = re.compile(r"proposed:[a-z0-9][a-z0-9-]*")
ID = re.compile(r"[a-z0-9][a-z0-9-]*")
RULES_TIMEOUT = 120  # seconds for one rules_check command; each game's took 1 second or less on 2026-12-10
PLATFORM_NAMES = {"web": "the website", "ios": "iPhone", "android": "Android"}


class Problem(Exception):
    pass


def load_vocabulary(path=VOCABULARY):
    """ServiceHouse's names (docs/services/wanted.md section 4): {"services", "candidates", "capabilities"}, or None when the
    file isn't beside this checker. Installed beside it in each app's repository, so the check needs no network."""
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def make_vocabulary(top):
    """The vocabulary, from a servicehouse checkout at `top`: the menu's ids, the candidates' ids and the support catalog's
    capability ids. `features.py vocabulary` writes it; only ServiceHouse changes these names."""
    with open(os.path.join(top, "catalog", "services.json")) as fh:
        menu = json.load(fh)
    with open(os.path.join(top, "tools", "support", "capabilities.json")) as fh:
        caps = json.load(fh)
    return {"note": "Written by ServiceHouse's features.py vocabulary from catalog/services.json and "
                    "tools/support/capabilities.json (docs/services/wanted.md). Don't edit: install copies it.",
            "services": sorted(x["id"] for x in menu["services"]),
            "candidates": sorted(x["id"] for x in menu["candidates"]),
            "capabilities": sorted(caps["capabilities"]),
            # One line per name, so choosing a tag needs no trip to ServiceHouse's catalog (ArtistOpp's pilot, 2026-12-11).
            "meanings": _meanings(menu, caps)}


def _meanings(menu, caps):
    """One line per name. A name in more than one list gets every meaning, each labeled: "calendar" is a service and a
    capability, and the capability's line once replaced the service's (2026-12-11)."""
    found = {}
    for x in menu["services"]:
        found.setdefault(x["id"], []).append(("as a service tag", f"{x['name']}: {x['gives']}"))
    for x in menu["candidates"]:
        found.setdefault(x["id"], []).append(("as a service tag", f"{x['name']} (an idea, not designed yet): {x['gives']}"))
    for k, v in sorted(caps["capabilities"].items()):
        found.setdefault(k, []).append(("as a `uses` name", f"a browser or phone feature for {v['says']}."))
    return {k: v[0][1] if len(v) == 1 else " ".join(f"{label.capitalize()}, {text}" for label, text in v)
            for k, v in found.items()}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _unknown(obj, allowed, where, what):
    return [f"{where}: {key!r} isn't {what} ({', '.join(allowed)})" for key in obj if key not in allowed]


def _audiences(data, paths):
    """(problems, {id: audience}) for the list's audiences (docs/services/wanted.md section 5)."""
    found = data.get("audiences")
    if found is None:
        return [], {}
    if not isinstance(found, dict) or not found:
        return ['audiences must be an object such as {"caregiver": {"name": "Caregivers", "platforms": ["web", "ios"], '
                '"mostly": "phone-app"}}'], {}
    out, good = [], {}
    for aid, aud in found.items():
        where = f"audiences.{aid}"
        if not ID.fullmatch(aid):
            out.append(f"{where}: an audience id must be lowercase letters, digits and hyphens")
            continue
        if not isinstance(aud, dict):
            out.append(f"{where} must be an object with name, platforms and mostly")
            continue
        out += _unknown(aud, AUDIENCE_KEYS, where, "a field an audience takes")
        if not _text(aud.get("name")):
            out.append(f"{where}: name must say who they are")
        plats = aud.get("platforms")
        if not isinstance(plats, list) or not plats or not all(x in paths for x in plats):
            out.append(f"{where}: platforms must list the platforms built for them, from paths ({', '.join(paths)})")
            continue
        mostly = aud.get("mostly")
        if mostly not in MOSTLY:
            out.append(f"{where}: mostly must be one of {', '.join(MOSTLY)}")
            continue
        if not set(MOSTLY[mostly]) & set(plats):
            out.append(f"{where}: mostly is {mostly}, but platforms doesn't name {' or '.join(MOSTLY[mostly])}")
            continue
        good[aid] = aud
    return out, good


def _service(value, vocab):
    """Why `value` isn't a service tag, or None."""
    if value == APP_ONLY or isinstance(value, str) and PROPOSED.fullmatch(value):
        return None
    if not isinstance(value, str):
        return "service must be a name"
    if vocab is None:
        return (f"service {value!r} can't be checked: vocabulary.json isn't beside features.py. Run ServiceHouse's "
                "features.py install again")
    if value in vocab.get("services", []) or value in vocab.get("candidates", []):
        return None
    return (f"service {value!r} isn't a ServiceHouse name. Use a menu id or a candidate id from vocabulary.json, "
            f"{APP_ONLY!r} for this app's own thing, or 'proposed:<name>' when nothing fits. If ServiceHouse added the "
            "name since, run its features.py install again")


def problems(data, vocab=False):
    """Everything wrong with a feature list, as plain sentences. [] when it's valid. `vocab` is ServiceHouse's names; by
    default the vocabulary.json beside this file."""
    if vocab is False:
        vocab = load_vocabulary()
    if not isinstance(data, dict):
        return ["it must be a JSON object with paths and features"]
    out = _unknown(data, TOP_KEYS, "the list", "a field a list takes")
    paths = data.get("paths")
    if not isinstance(paths, dict) or not paths:
        out.append('"paths" must name each platform\'s files, such as {"web": ["index.html"], "ios": ["ios/"]}')
        paths = {}
    for platform, globs in paths.items():
        if platform not in PLATFORMS:
            out.append(f'paths: {platform!r} is not one of {", ".join(PLATFORMS)}')
        elif not isinstance(globs, list) or not globs or not all(isinstance(g, str) and g and not g.startswith("/") for g in globs):
            out.append(f"paths.{platform} must be a list of paths from the list's folder (\"../\" reaches a parent folder)")
    paths = {x: y for x, y in paths.items() if x in PLATFORMS}
    rules = data.get("rules_check", [])
    if not isinstance(rules, list) or not all(isinstance(c, str) and c.strip() for c in rules):
        out.append("rules_check must be a list of commands")
    bad_aud, audiences = _audiences(data, paths)
    out += bad_aud
    features = data.get("features")
    if not isinstance(features, list):
        return out + ['"features" must be a list']
    seen = set()
    for i, feat in enumerate(features):
        where = f"features[{i}]"
        if not isinstance(feat, dict):
            out.append(f"{where} must be an object")
            continue
        fid = feat.get("id")
        if not isinstance(fid, str) or not ID.fullmatch(fid or ""):
            out.append(f"{where}: id must be lowercase letters, digits and hyphens")
        elif fid in seen:
            out.append(f"{where}: id {fid!r} is used twice")
        else:
            seen.add(fid)
            where = fid
        out += _unknown(feat, ROW_KEYS, where, "a field a row takes")
        if not _text(feat.get("what")):
            out.append(f"{where}: what must say what a person sees or does")
        out += _row_fields(feat, where, vocab)
        # Who the row is for decides which platforms must say something: only those built for its audiences.
        needed, mostly = set(paths), set()
        if "for" in feat or audiences or "audiences" in data:
            serves = feat.get("for")
            if "audiences" not in data:
                out.append(f"{where}: for names audiences, but the list has none")
            elif not isinstance(serves, list) or not serves:
                out.append(f"{where}: for must name who it serves, from audiences ({', '.join(audiences) or 'none valid'})")
            elif any(x not in audiences for x in serves):
                out.append(f"{where}: for names {', '.join(x for x in serves if x not in audiences)}, not in audiences "
                           f"({', '.join(audiences)})")
            else:
                needed = {p for x in serves for p in audiences[x]["platforms"]}
                mostly = {(p, x) for x in serves for p in MOSTLY[audiences[x]["mostly"]] if p in audiences[x]["platforms"]}
        for platform in PLATFORMS:
            entry = feat.get(platform)
            if platform not in paths:
                if entry is not None:
                    out.append(f"{where}: has a {platform} entry, but paths doesn't name {platform}")
                continue
            if entry is None and platform not in needed:
                continue
            if not isinstance(entry, dict):
                out.append(f"{where}: needs a {platform} entry")
                continue
            out += _unknown(entry, ENTRY_KEYS, f"{where}.{platform}", "a field a platform entry takes")
            state = entry.get("state")
            if state not in STATES:
                out.append(f"{where}.{platform}: state must be one of {', '.join(STATES)}")
                continue
            for key in STATES[state]:
                if not _text(entry.get(key)):
                    out.append(f"{where}.{platform}: {state} needs {key}")
            if state == "behind" and isinstance(entry.get("since"), str) and not _date(entry["since"]):
                out.append(f"{where}.{platform}: since must be a date, YYYY-MM-DD")
            for p, aid in sorted(mostly):
                if p == platform and state == "not-here":
                    out.append(f"{where}.{platform}: can't be not-here: {PLATFORM_NAMES[platform]} is the main platform for "
                               f"{audiences[aid]['name']}. Say wanted, behind or differs")
        entries = {x: feat[x] for x in paths if isinstance(feat.get(x), dict)}
        states = [e.get("state") for e in entries.values()]
        if "behind" in states and "has" not in states:
            out.append(f"{where}: is behind on a platform, but no platform has it" +
                       (" (a list for one platform says wanted)" if len(paths) == 1 else ""))
        if "wanted" in states:
            for key, why in (("service", "the service it points to"), ("need", "the problem for a person, in plain words"),
                             ("asked", "who asked, why and when"), ("when", f"how soon: {', '.join(WHEN)}")):
                if key not in feat:
                    out.append(f"{where}: is wanted, so it needs {key}: {why}")
    return out


def _row_fields(feat, where, vocab):
    """The backlog fields on a row (docs/services/wanted.md section 3)."""
    out = []
    if "service" in feat:
        why = _service(feat["service"], vocab)
        if why:
            out.append(f"{where}: {why}")
    if "need" in feat and not _text(feat["need"]):
        out.append(f"{where}: need must say the problem for a person, in plain words")
    if "when" in feat and feat["when"] not in WHEN:
        out.append(f"{where}: when must be one of {', '.join(WHEN)}")
    if "asked" in feat:
        asked = feat["asked"]
        if not isinstance(asked, dict):
            out.append(f'{where}: asked must be {{"by": ..., "why": ..., "date": "YYYY-MM-DD"}}')
        else:
            out += _unknown(asked, ASKED_KEYS, f"{where}.asked", "a field asked takes")
            if asked.get("by") not in ASKED_BY:
                out.append(f"{where}: asked.by must be one of {', '.join(ASKED_BY)}")
            if not _text(asked.get("why")):
                out.append(f"{where}: asked.why must say why they asked (no customer names)")
            if not _date(asked.get("date")):
                out.append(f"{where}: asked.date must be a date, YYYY-MM-DD")
    if "uses" in feat:
        uses = feat["uses"]
        if not isinstance(uses, list) or not all(isinstance(u, str) for u in uses):
            out.append(f"{where}: uses must be a list of capability ids")
        elif vocab is None and uses:
            out.append(f"{where}: uses can't be checked: vocabulary.json isn't beside features.py. Run ServiceHouse's "
                       "features.py install again")
        elif vocab is not None:
            for u in uses:
                if u not in vocab.get("capabilities", []):
                    out.append(f"{where}: uses {u!r}, which isn't a capability in ServiceHouse's support catalog "
                               "(vocabulary.json). Ask ServiceHouse to add it, or run its features.py install again")
    return out


def _date(text):
    try:
        return datetime.date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def behind(data, platform, today=None):
    """[(id, what, since, days)] for each feature behind on `platform`, oldest first."""
    today = today or datetime.date.today()
    out = []
    for feat in data.get("features") or []:
        entry = feat.get(platform) or {}
        if entry.get("state") == "behind":
            since = _date(entry.get("since"))
            out.append((feat.get("id"), feat.get("what"), entry.get("since"), (today - since).days if since else None))
    return sorted(out, key=lambda x: -(x[3] or 0))


# Files no person sees in the app: its tests and its store listing. A PR that changes only these needs no "Same on every
# platform:" line (Word Boxing 89 and Rungs 103 failed for want of one, 2026-12-10).
UNSEEN = re.compile(r"(^|/)(androidTest|test|tests|__tests__|[^/]*UITests|[^/]*Tests|fastlane)/|(^|/)(ios|android)/store/|(^|/)(test_[^/]*\.py|[^/]*[._]test\.[a-z]+|[^/]*Tests?\.(swift|kt))$")


def seen(changed):
    """The changed files a person could see in the app: everything but tests and store listings."""
    return [name for name in changed if not UNSEEN.search(name)]


def owner(data, list_path, changed):
    """The platforms whose paths `changed` touch, for the list at `list_path`. Both are paths from the repository's top.
    Tests and store listings don't count (UNSEEN)."""
    top = os.path.dirname(list_path)
    return sorted({platform for platform, globs in (data.get("paths") or {}).items() if platform in PLATFORMS
                   for name in seen(changed) for g in globs if _matches(name, top, g)})


def _full(top, glob):
    """A list's path from the repository's top. "../index.html" from app/ is index.html: the Game Shelf hub's list sits in
    app/ beside its phone folders, and its website is the repository's top."""
    full = posixpath.normpath("/".join(x for x in (top, glob) if x))
    return full + "/" if glob.endswith("/") and full != "." else ("" if full == "." else full)


def _matches(name, top, glob):
    full = _full(top, glob)
    return name.startswith(full) if full.endswith("/") or not full else name == full


def unmatched(data, list_path, cwd="."):
    """Paths that match no file in the repository. Paths are from the list's folder: Bellows Farm's pilot passed them from
    the repository's top, and its check would never have run on a website change (2026-12-11)."""
    files = [x for x in git("ls-files", "--cached", "--others", "--exclude-standard", cwd=cwd).splitlines() if x]
    top = os.path.dirname(list_path)
    return [f"paths.{platform}: {g!r} matches no file. Paths are from the list's folder ({top or 'the top of the repository'})"
            for platform, globs in (data.get("paths") or {}).items() if platform in PLATFORMS and isinstance(globs, list)
            for g in globs if isinstance(g, str) and not any(_matches(name, top, g) for name in files)]


def load(path):
    with open(path) as fh:
        try:
            return json.load(fh)
        except json.JSONDecodeError as e:
            raise Problem(f"{path} isn't valid JSON: {e}")


def git(*args, cwd="."):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def lists(cwd="."):
    """Every feature list in the repository, by path from its top: committed, or new and not yet added (but not ignored)."""
    found = git("ls-files", "--cached", "--others", "--exclude-standard", "--", NAME, f"*/{NAME}", cwd=cwd).splitlines()
    return sorted({x for x in found if x and os.path.exists(os.path.join(cwd, x))})


def newest(source=__file__, name="features.py"):
    """ServiceHouse main's tools/phone/<name> (fetched), or None offline or outside a servicehouse checkout. What an app's
    installed copy is compared with: a laptop checkout one commit behind made a current copy look old (Rungs, 2026-12-10)."""
    top = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(source)), "..", ".."))
    if os.path.basename(os.path.dirname(os.path.abspath(source))) != "phone" or not os.path.exists(os.path.join(top, ".git")):
        return None
    if subprocess.run(["git", "fetch", "-q", "origin", "main"], cwd=top, capture_output=True).returncode:
        return None
    done = subprocess.run(["git", "show", f"origin/main:tools/phone/{name}"], cwd=top, capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


def stale(source=__file__):
    """Why the copy at `source` shouldn't be installed, or None. Only for ServiceHouse's own copy: if its checkout's
    origin/main has a different features.py or vocabulary.json, installing would spread an old checker or old names
    (Slate's session, 2026-12-10)."""
    here = os.path.dirname(os.path.abspath(source))
    if os.path.basename(here) != "phone" or not os.path.exists(os.path.join(here, "..", "..", ".git")):
        return None
    top = os.path.abspath(os.path.join(here, "..", ".."))
    if subprocess.run(["git", "fetch", "-q", "origin", "main"], cwd=top, capture_output=True).returncode:
        return None  # offline: nothing to compare with
    for name in (os.path.basename(source), "vocabulary.json"):
        main = subprocess.run(["git", "show", f"origin/main:tools/phone/{name}"], cwd=top, capture_output=True, text=True)
        try:
            with open(os.path.join(here, name)) as fh:
                ours = fh.read()
        except OSError:
            ours = ""
        if main.returncode == 0 and main.stdout.strip() != ours.strip():
            return (f"this copy of {name} ({os.path.join(here, name)}) differs from ServiceHouse's main. Run install from a "
                    f"checkout of servicehouse at origin/main")
    return None


def run_rules(data, cwd=".", say=print):
    """Each rules_check command, from the repository's top. [(ok, command, output)]."""
    out = []
    for command in data.get("rules_check") or []:
        try:
            done = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, timeout=RULES_TIMEOUT)
            out.append((done.returncode == 0, command, (done.stdout + done.stderr).strip()[-600:]))
        except subprocess.TimeoutExpired:
            out.append((False, command, f"took more than {RULES_TIMEOUT} seconds"))
    return out


def pr_check(changed, body, cwd=".", say=print):
    """The pull-request check. `changed` is every file the PR changes. Returns the number of failures."""
    skip = any(line.strip().lower().startswith(SKIP) and len(line.strip()) > len(SKIP) + 3 for line in (body or "").splitlines())
    failures = 0
    for path in lists(cwd):
        full = os.path.join(cwd, path)
        try:
            data = load(full)
        except Problem as e:
            say(f"FAIL  {e}")
            failures += 1
            continue
        bad = problems(data) + unmatched(data, path, cwd)
        touched = owner(data, path, changed) if not bad else []
        if len([x for x in data.get("paths") or {} if x in PLATFORMS]) < 2:
            touched = []  # a list for one platform is the app's backlog: nothing to keep in step, so no list change needed
        if path in changed or touched:
            for b in bad:
                say(f"FAIL  {path}: {b}")
            failures += len(bad)
        if bad or not (touched or path in changed):
            continue
        names = ", ".join(PLATFORM_NAMES[x] for x in touched)
        if not touched:
            say(f"ok    {path}: this PR updates the feature list")
        elif path in changed:
            say(f"ok    {path}: this PR changes {names} and updates the feature list")
        elif skip:
            say(f"ok    {path}: this PR changes {names}, and its description says nothing a person sees changed")
        else:
            failures += 1
            say(f"FAIL  {path}: this PR changes {names} but not the feature list. Make the same change on the other platforms, "
                f"or mark them behind in {path}; or, if nothing a person sees changed, add a line to the PR's description "
                f"starting \"Same on every platform:\" that says so")
        for ok, command, output in run_rules(data, cwd):
            say(f"{'ok  ' if ok else 'FAIL'}  the game rules match the website: {command}")
            if not ok:
                failures += 1
                say("      " + output.replace("\n", "\n      "))
    if not failures:
        say("Same on every platform: nothing to fix.")
    return failures


def repo_of(cwd="."):
    """owner/name of the repository at cwd, from its origin's URL, or None."""
    url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=cwd, capture_output=True, text=True).stdout.strip()
    found = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    return found.group(1) if found else None


def repo_public(repo):
    """True for a public GitHub repository, False for a private one, None when it can't be told (offline, no gh)."""
    if not repo:
        return None
    try:
        done = subprocess.run(["gh", "repo", "view", repo, "--json", "visibility", "-q", ".visibility"], capture_output=True,
                              text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {"PUBLIC": True, "PRIVATE": False, "INTERNAL": False}.get(done.stdout.strip().upper())


def workflow_text(cwd=".", found=None, public=None):
    """The pull-request workflow. A private repository's runs only when a PR touches a path some list names (or a list):
    its runner minutes are paid. A public repository's runs on every PR (about a second, and free there), with no
    per-game path list, so two games adding their lists at once never conflict on that file (Parity, 2026-12-10).
    `found` is {list path: its data}; by default, every list in the repository at cwd. `public` None: asked of GitHub."""
    if public is None:
        public = repo_public(repo_of(cwd))
    if found is None:
        found = {}
        for path in lists(cwd):
            try:
                found[path] = load(os.path.join(cwd, path))
            except Problem:
                found[path] = {}
    triggers = set()
    for path, data in found.items():
        top = os.path.dirname(path)
        triggers.add(path)
        platforms = [x for x in ((data or {}).get("paths") or {}) if x in PLATFORMS] if isinstance(data, dict) else []
        if len(platforms) < 2:
            continue  # a one-platform list never needs to change with the code, so only the list itself runs the check
        for globs in ((data or {}).get("paths") or {}).values() if isinstance(data, dict) else []:
            for g in globs if isinstance(globs, list) else []:
                full = _full(top, g)
                triggers.add(full + "**" if full.endswith("/") or not full else full)
    triggers.add(COPY)
    triggers.add(VOCAB_COPY)
    triggers.add(WORKFLOW)
    if public:
        when = ("# Runs on every pull request: the repository is public, so GitHub's runners cost nothing, and with no per-game\n"
                "# path list here, games adding their lists at the same time never conflict on this file. About a second.\n")
        paths = ""
    else:
        when = ("# Runs only when a pull request touches a feature list, or a path a list for two or more platforms names. One\n"
                "# short Linux job: about a minute of runner time.\n")
        paths = "    paths:\n" + "\n".join(f"      - '{t}'" for t in sorted(triggers)) + "\n"
    return f"""# Written by ServiceHouse's features.py install (docs/services/same-on-every-platform.md). Don't edit: run it again.
{when}name: Same on every platform
on:
  pull_request:
    types: [opened, synchronize, reopened, edited]
{paths}concurrency:
  group: same-on-every-platform-${{{{ github.event.pull_request.number }}}}
  cancel-in-progress: true
permissions:
  contents: read
jobs:
  check:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 2
      - name: The feature lists, and the game rules
        env:
          PR_BODY: ${{{{ github.event.pull_request.body }}}}
        run: python3 {COPY} pr --base HEAD^1 --head HEAD
"""


def install(cwd=".", source=__file__, say=print):
    """Copy this file, ServiceHouse's names (vocabulary.json) and the workflow into the repository at cwd. Returns the
    paths written."""
    _at_top(cwd, "installed")
    if not lists(cwd):
        raise Problem(f"Nothing installed: {os.path.abspath(cwd)} has no {NAME}, so it isn't an app with a list. Run "
                      "features.py init APP first. A failed cd would write into the wrong repository (Quotle, 2026-12-10).")
    vocab = os.path.join(os.path.dirname(os.path.abspath(source)), "vocabulary.json")
    if not os.path.exists(vocab):
        raise Problem(f"Nothing installed: {vocab} is missing. Run install from a servicehouse checkout.")
    why = stale(source)
    if why:
        raise Problem("Nothing installed: " + why)
    os.makedirs(os.path.join(cwd, os.path.dirname(COPY)), exist_ok=True)
    os.makedirs(os.path.join(cwd, os.path.dirname(WORKFLOW)), exist_ok=True)
    shutil.copyfile(source, os.path.join(cwd, COPY))
    shutil.copyfile(vocab, os.path.join(cwd, VOCAB_COPY))
    with open(os.path.join(cwd, WORKFLOW), "w") as fh:
        fh.write(workflow_text(cwd))
    here = os.path.dirname(os.path.abspath(source))
    made = subprocess.run(["git", "log", "-1", "--format=%h %cs", "--", os.path.basename(source)], cwd=here, capture_output=True,
                          text=True).stdout.strip()
    say(f"Wrote {COPY}, {VOCAB_COPY} and {WORKFLOW}" + (f", from ServiceHouse's features.py at {made}" if made else "") +
        ". Commit all three. Run install again whenever a list's paths change, or ServiceHouse's names do.")
    return [COPY, VOCAB_COPY, WORKFLOW]


def _at_top(cwd, verb):
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True).stdout.strip()
    if not top or os.path.realpath(top) != os.path.realpath(cwd):
        raise Problem(f"Nothing {verb}: run this from the top of the app's repository ({top or 'not a git repository'}), "
                      f"not {os.path.abspath(cwd)}.")


def _repos(rec):
    """The repositories a record names, as owner/name. code.github may be a string with notes, or a list."""
    github = (rec.get("code") or {}).get("github") or []
    return re.findall(r"[\w.-]+/[\w.-]+", " ".join(github) if isinstance(github, list) else github)


def starter(rec, web=None, folder=None):
    """(path, list) for an app with no feature list yet, from its ServiceHouse record: the website, plus the iPhone and
    Android folders the record names, and no rows (docs/services/wanted.md section 7). `folder` is where the list goes,
    from the top of the repository; by default the record's code.folder."""
    repos = _repos(rec)
    repo = repos[0] if repos else None
    if folder is None:
        folder = (rec.get("code") or {}).get("folder") or ""
        if not re.fullmatch(r"[\w./-]*", folder):
            # Quotle.info's is "worker/ (backend); site at the root": a note, not a path (2026-12-11).
            raise Problem(f"{rec['id']}'s record says its folder is {folder!r}, which isn't one path. Say where the list "
                          "goes, from the top of the repository: features.py init APP --folder . (or --folder site/)")
    folder = folder.strip("/").removeprefix("./").strip("/")
    folder = "" if folder == "." else folder
    paths = {}
    for platform in ("ios", "android"):
        block = rec.get(platform) or {}
        if block.get("folder") and block.get("repo") in (None, repo):
            rel = posixpath.relpath(block["folder"].strip("/"), folder or ".")
            paths[platform] = [rel.rstrip("/") + "/"]
    if web:
        paths = {"web": list(web), **paths}
    elif paths:
        raise Problem(f"{rec['id']} has {' and '.join(PLATFORM_NAMES[x] for x in paths)} folders, so say which files are the "
                      "website: features.py init APP --web index.html --web js/ (paths from the list's folder)")
    else:
        paths = {"web": ["./"]}
    data = {"app": rec.get("name") or rec["id"], "paths": paths, "features": []}
    return "/".join(x for x in (folder, NAME) if x), data


def init(app_id, cwd=".", web=None, record=None, say=print, folder=None):
    """Write a starting feature list for the app whose repository is at cwd, then install the check. Run from the top of
    the app's repository with ServiceHouse's copy of this file."""
    if record is None:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import phone
        record = phone.record
    _at_top(cwd, "written")
    rec = record(app_id)
    repos = _repos(rec)
    here = repo_of(cwd)
    if not repos or not here or here.lower() not in [x.lower() for x in repos]:
        raise Problem(f"Nothing written: {app_id}'s repository is {' or '.join(repos) or 'not in its record'}, but this "
                      f"one is {here or 'unknown'}. cd to {app_id}'s repository first.")
    path, data = starter(rec, web, folder)
    if os.path.exists(os.path.join(cwd, path)):
        raise Problem(f"Nothing written: {path} is already there. Run features.py install to update the check.")
    bad = problems(data) + unmatched(data, path, cwd)
    if bad:
        raise Problem("Nothing written: " + "; ".join(bad))
    os.makedirs(os.path.dirname(os.path.join(cwd, path)) or ".", exist_ok=True)
    with open(os.path.join(cwd, path), "w") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    say(f"Wrote {path} with no rows. Add a row for each thing a person can see or do, and a wanted row for each thing "
        "someone has asked for (docs/services/wanted.md).")
    return [path] + install(cwd, say=say)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("lists", nargs="*")
    b = sub.add_parser("behind")
    b.add_argument("platform", choices=PLATFORMS)
    b.add_argument("lists", nargs="*")
    pr = sub.add_parser("pr")
    pr.add_argument("--base", required=True)
    pr.add_argument("--head", required=True)
    sub.add_parser("install")
    i = sub.add_parser("init")
    i.add_argument("app")
    i.add_argument("--web", action="append", help="the website's files, from the list's folder (when there are phone folders)")
    i.add_argument("--folder", help="where the list goes, from the top of the repository (when the record's folder is a note)")
    sub.add_parser("vocabulary")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "install":
            install()
            return 0
        if a.cmd == "init":
            init(a.app, web=a.web, folder=a.folder)
            return 0
        if a.cmd == "vocabulary":
            top = os.path.abspath(os.path.join(os.path.dirname(VOCABULARY), "..", ".."))
            with open(VOCABULARY, "w") as fh:
                json.dump(make_vocabulary(top), fh, indent=2)
                fh.write("\n")
            print(f"Wrote {VOCABULARY}. Commit it; app repositories get it with features.py install.")
            return 0
        if a.cmd == "pr":
            changed = [x for x in git("diff", "--name-only", a.base, a.head).splitlines() if x]
            return 1 if pr_check(changed, os.environ.get("PR_BODY", "")) else 0
        paths = a.lists or lists()
        if not paths:
            print(f"No feature lists in this repository: none named {NAME} in any folder (an ignored file isn't counted).")
            return 0
        failures = 0
        for path in paths:
            data = load(path)
            if a.cmd == "check":
                bad = problems(data) + unmatched(data, path)
                failures += len(bad)
                print(f"{'FAIL' if bad else 'ok  '}  {path}" + "".join(f"\n      {x}" for x in bad))
            else:
                for fid, what, since, days in behind(data, a.platform):
                    print(f"{path}: {fid} behind on {PLATFORM_NAMES[a.platform]} since {since} ({days} days): {what}")
        return 1 if failures else 0
    except (Problem, subprocess.CalledProcessError) as e:
        print(getattr(e, "stderr", None) or str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
