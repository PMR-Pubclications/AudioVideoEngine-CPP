#!/usr/bin/env python3
"""Shared dynamic learning for the Annon bots. Universal file: identical in every PMR-Pubclications repository.

  python3 bot_learning.py show [bot]                       what the bots have learned (findings, fix reliability, suppressions)
  python3 bot_learning.py approve BOT KEY --reason WHY     a human accepts a finding as known/benign so it stops raising alarms
  python3 bot_learning.py reset-fix BOT RECIPE             re-enable a fix the bot stopped applying because it kept failing
  python3 bot_learning.py forget BOT                       delete everything learned for a bot
  python3 bot_learning.py selftest

What the bots learn, and the limits that keep it safe:
  * Findings: each audit is recorded (by a normalized fingerprint). New, recurring (seen on 3+ days), regressed
    (came back after being fixed) and resolved findings are labelled in the report so the bots focus on what matters.
  * Fix reliability: every automatic fix reports success or failure; a fix that failed 3 times with no success is
    switched to report-only until a human runs reset-fix. A bot never keeps hammering a fix that does not work.
  * Suppressions: only a human (approve) can silence a finding. HIGH/CRITICAL/tamper findings can never be silenced,
    and bots never call approve themselves.
  * Voice: phrases that are not understood and are then rephrased into a command are counted; after 3 repeats the
    phrase becomes an alias, but only for commands that do not ask for confirmation. Phrase counts stay in the
    git-ignored bot_knowledge/local/ directory because spoken text can be private.
Learned data is plain JSON in bot_knowledge/, reviewable in a pull request, never executed, size-capped, and secrets
are redacted before anything is stored.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
MAX_FINDINGS = 400
MAX_TEXT = 200
MAX_PHRASES = 200
RECURRING_DAYS = 3
FIX_DISABLE_AFTER = 3
PROMOTE_AFTER = 3
SEVERE = re.compile(r"\[(HIGH|CRITICAL)\]|tamper", re.I)
SECRET = re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|[A-Fa-f0-9]{32,}|[A-Za-z0-9+/_=-]{40,})")


def knowledge_dir() -> Path:
    return Path(os.environ.get("BOT_KNOWLEDGE_DIR", HERE / "bot_knowledge"))


def today() -> str:
    return os.environ.get("BOT_LEARNING_TODAY") or time.strftime("%Y-%m-%d", time.gmtime())


def slug(bot: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", bot.lower()).strip("-") or "bot"


def clean(text: str) -> str:
    return SECRET.sub("[REDACTED]", str(text).strip())[:MAX_TEXT]


def fingerprint(text: str) -> str:
    t = clean(text).lower()
    t = re.sub(r"(/tmp|/var/folders)/[^\s:]+", "<tmp>", t)
    t = re.sub(r"\d+", "N", t)
    return hashlib.sha1(t.encode()).hexdigest()[:12]


def _path(bot: str, private: bool = False) -> Path:
    base = knowledge_dir() / ("local" if private else "")
    return base / f"{slug(bot)}.json"


def load(bot: str, private: bool = False) -> Dict[str, Any]:
    p = _path(bot, private)
    try:
        kb = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(kb, dict):
            return kb
    except (OSError, ValueError):
        pass
    return {"version": 1, "findings": {}, "fixes": {}, "suppressed": {}}


def save(bot: str, kb: Dict[str, Any], private: bool = False) -> None:
    p = _path(bot, private)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(kb, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, p)


def learn(bot: str, problems: List[str], quiet: bool = False) -> List[str]:
    """Records an audit's findings and returns the ones that still need attention, labelled by what was learned.

    Suppressed findings are dropped, regressions and recurring findings are prefixed. Never raises: a bot must keep
    working even if its knowledge file is unwritable.
    """
    try:
        return _learn(bot, problems, quiet)
    except OSError as e:
        print(f"[learning] could not update knowledge for {bot}: {e}")
        return list(problems)


def _learn(bot: str, problems: List[str], quiet: bool) -> List[str]:
    kb = load(bot)
    before = json.dumps(kb, sort_keys=True)
    day = today()
    findings, suppressed = kb.setdefault("findings", {}), kb.setdefault("suppressed", {})
    active: List[Tuple[str, str]] = []
    skipped = 0
    for p in problems:
        fp = fingerprint(p)
        if fp in suppressed and not SEVERE.search(p):
            skipped += 1
        else:
            active.append((fp, p))
    seen = {fp for fp, _ in active}
    labels: Dict[str, str] = {}
    new = regressed = resolved = 0
    for fp, text in active:
        rec = findings.get(fp)
        if rec is None:
            rec = findings[fp] = {"text": clean(text), "first": day, "days": []}
            new += 1
        elif rec.get("resolved"):
            rec["resolved"] = None
            rec["days"] = []
            regressed += 1
            labels[fp] = "[REGRESSION] "
        if day not in rec["days"]:
            rec["days"] = (rec["days"] + [day])[-RECURRING_DAYS:]
        if len(rec["days"]) >= RECURRING_DAYS and fp not in labels:
            labels[fp] = "[RECURRING] "
    for fp, rec in findings.items():
        if fp not in seen and not rec.get("resolved"):
            rec["resolved"] = day
            resolved += 1
    if len(findings) > MAX_FINDINGS:
        by_age = sorted(findings.items(), key=lambda kv: (kv[1].get("resolved") is None, kv[1].get("first", "")))
        for fp, _ in by_age[: len(findings) - MAX_FINDINGS]:
            del findings[fp]
    if json.dumps(kb, sort_keys=True) != before:
        save(bot, kb)
    if not quiet and (new or regressed or resolved or skipped):
        print(f"[learning:{slug(bot)}] {new} new, {regressed} regressed, {resolved} resolved, {skipped} suppressed by a human")
    return [labels.get(fp, "") + p for fp, p in active]


def record_fix(bot: str, recipe: str, ok: bool) -> None:
    try:
        kb = load(bot)
        rec = kb.setdefault("fixes", {}).setdefault(recipe, {"ok": 0, "fail": 0})
        rec["ok" if ok else "fail"] += 1
        rec["last"] = today()
        save(bot, kb)
    except OSError:
        pass


def fix_allowed(bot: str, recipe: str) -> bool:
    rec = load(bot).get("fixes", {}).get(recipe)
    return not (rec and rec["fail"] >= FIX_DISABLE_AFTER and rec["ok"] == 0)


def reset_fix(bot: str, recipe: str) -> bool:
    kb = load(bot)
    if recipe not in kb.get("fixes", {}):
        return False
    del kb["fixes"][recipe]
    save(bot, kb)
    return True


def approve(bot: str, key: str, reason: str, by: str) -> str:
    kb = load(bot)
    matches = [fp for fp, r in kb.get("findings", {}).items() if key == fp or key.lower() in r["text"].lower()]
    if len(matches) != 1:
        return f"{len(matches)} findings match '{key}'; use a longer or exact fingerprint (see: show {bot})"
    fp = matches[0]
    text = kb["findings"][fp]["text"]
    if SEVERE.search(text):
        return "Refusing: HIGH/CRITICAL/tamper findings can't be silenced. Fix the cause or change the bot's policy."
    kb.setdefault("suppressed", {})[fp] = {"text": text, "reason": reason, "by": by, "date": today()}
    save(bot, kb)
    return f"Approved: '{text}' will no longer be reported for {bot}."


def forget(bot: str) -> None:
    for private in (False, True):
        _path(bot, private).unlink(missing_ok=True)


# ----------------------------------------------------------------------------- voice phrases
def sanitize_phrase(phrase: str) -> Optional[str]:
    p = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", phrase.lower())).strip()
    if not p or len(p) > 60 or len(p.split()) > 6 or sum(c.isdigit() for c in p) >= 4:
        return None
    return p


def note_rephrase(bot: str, phrase: str, intent_id: str, risky: bool) -> bool:
    """Counts "phrase was not understood, then the user said a known command". True once it should become an alias."""
    p = sanitize_phrase(phrase)
    if not p or risky:
        return False
    try:
        kb = load(bot, private=True)
        rephrase = kb.setdefault("rephrase", {})
        key = f"{p}|{intent_id}"
        rephrase[key] = rephrase.get(key, 0) + 1
        promoted = rephrase[key] >= PROMOTE_AFTER
        if promoted:
            del rephrase[key]
        for k in sorted(rephrase, key=rephrase.get)[: max(0, len(rephrase) - MAX_PHRASES)]:
            del rephrase[k]
        save(bot, kb, private=True)
        return promoted
    except OSError:
        return False


# ----------------------------------------------------------------------------- cli
def show(bot: Optional[str]) -> None:
    d = knowledge_dir()
    files = sorted(d.glob("*.json")) if d.exists() else []
    for f in files:
        if bot and slug(bot) != f.stem:
            continue
        kb = load(f.stem)
        open_f = {fp: r for fp, r in kb.get("findings", {}).items() if not r.get("resolved")}
        print(f"== {f.stem}: {len(open_f)} open, {len(kb.get('findings', {})) - len(open_f)} resolved, "
              f"{len(kb.get('suppressed', {}))} suppressed")
        for fp, r in sorted(open_f.items(), key=lambda kv: -len(kv[1]["days"])):
            print(f"  {fp} seen {len(r['days'])}d since {r['first']}: {r['text']}")
        for name, r in kb.get("fixes", {}).items():
            state = "" if fix_allowed(f.stem, name) else "  (DISABLED: keeps failing; run reset-fix)"
            print(f"  fix {name}: {r['ok']} ok / {r['fail']} failed{state}")
    if not files:
        print("Nothing learned yet.")


def selftest() -> List[str]:
    problems: List[str] = []
    old = {k: os.environ.get(k) for k in ("BOT_KNOWLEDGE_DIR", "BOT_LEARNING_TODAY")}
    tmp = tempfile.mkdtemp()
    os.environ["BOT_KNOWLEDGE_DIR"] = tmp
    try:
        a, sev = "[LOW] a.py:12: unused import (3 files)", "[HIGH] manifest tampered"
        for i, day in enumerate(["2026-01-01", "2026-01-02", "2026-01-03"]):
            os.environ["BOT_LEARNING_TODAY"] = day
            out = _learn("T", [a.replace("12", str(12 + i)), sev], True)
        if not out[0].startswith("[RECURRING]"):
            problems.append("a finding seen on 3 days was not marked recurring (line-number changes must not matter)")
        os.environ["BOT_LEARNING_TODAY"] = "2026-01-04"
        out = _learn("T", [sev], True)
        if len(out) != 1 or load("T")["findings"][fingerprint(a)].get("resolved") != "2026-01-04":
            problems.append("a finding that stopped appearing was not marked resolved")
        os.environ["BOT_LEARNING_TODAY"] = "2026-01-05"
        if not _learn("T", [a, sev], True)[0].startswith("[REGRESSION]"):
            problems.append("a finding that came back was not marked as a regression")
        key = fingerprint(a)
        if "Approved" not in approve("T", key, "test", "tester") or _learn("T", [a], True):
            problems.append("a human-approved finding was still reported")
        if "Refusing" not in approve("T", fingerprint(sev), "x", "tester") or not _learn("T", [sev], True)[0].endswith(sev):
            problems.append("a HIGH/tamper finding could be silenced")
        for _ in range(3):
            record_fix("T", "r", False)
        if fix_allowed("T", "r"):
            problems.append("a fix that failed 3 times was not disabled")
        record_fix("T", "good", True)
        reset_fix("T", "r")
        if not fix_allowed("T", "r") or not fix_allowed("T", "good"):
            problems.append("fix reset or healthy fix handling is wrong")
        if "REDACTED" not in clean("token ghp_" + "a" * 30):
            problems.append("a token was not redacted")
        if [note_rephrase("V", "turn on mic please", "mic", False) for _ in range(3)] != [False, False, True]:
            problems.append("a phrase was not promoted after 3 rephrasings")
        if note_rephrase("V", "run it", "danger", True) or note_rephrase("V", "call 5551234567", "x", False):
            problems.append("a risky command or a phone number was learned")
        if (Path(tmp) / "t.json").exists() and "ghp_" in (Path(tmp) / "t.json").read_text():
            problems.append("a secret reached the knowledge file")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    return problems


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show").add_argument("bot", nargs="?")
    p = sub.add_parser("approve")
    p.add_argument("bot")
    p.add_argument("key")
    p.add_argument("--reason", required=True)
    p.add_argument("--by", default=os.environ.get("USER", "human"))
    p = sub.add_parser("reset-fix")
    p.add_argument("bot")
    p.add_argument("recipe")
    sub.add_parser("forget").add_argument("bot")
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "show":
        show(a.bot)
    elif a.cmd == "approve":
        print(approve(a.bot, a.key, a.reason, a.by))
    elif a.cmd == "reset-fix":
        print("Fix re-enabled." if reset_fix(a.bot, a.recipe) else "No such fix recorded.")
    elif a.cmd == "forget":
        forget(a.bot)
        print(f"Forgot everything learned for {a.bot}.")
    else:
        problems = selftest()
        print("bot_learning selftest: " + ("OK" if not problems else "FAILED"))
        for x in problems:
            print(f" - {x}")
        sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
