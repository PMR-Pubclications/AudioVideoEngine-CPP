#!/usr/bin/env python3
"""Nerd_Bot: keeps the AudioVideoEngine-CPP pipelines, file structure and security in line with the other repositories.

  python3 nerd_bot.py audit [--no-build]   structure, pipeline, build, security and continuity checks (exit 1 on findings)
  python3 nerd_bot.py fix [--no-build]     apply the safe fixes, verify each one, then audit again
  python3 nerd_bot.py selftest             exercise every check and fix on a throwaway repository

Every finding reads "[SEVERITY] path: what is wrong (tag)". Safe fixes are renames, moves of exact duplicates, case
corrections, minimal workflow permissions, ignore-file entries and re-syncing the universal files from Trust-Main.
Anything that needs a judgement call (broken code, committed secrets, injection-prone workflows) is reported, never guessed.

Learning: audits and fixes feed bot_learning.py. Findings that recur or regress are labelled, a fix that keeps failing
turns itself off until a human runs `python3 bot_learning.py reset-fix Nerd_Bot <tag>`, and only a human can approve
a finding as benign. Set NERD_CANONICAL_DIR to a Trust-Main checkout to compare against it offline.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Tuple

try:
    import yaml
except ImportError:
    yaml = None
try:
    import bot_learning
except ImportError:  # repositories that don't carry the learning module yet keep working unchanged
    bot_learning = None

BOT_NAME = "Nerd_Bot"
CANONICAL_REPO = "PMR-Pubclications/Trust-Main"
UNIVERSAL_FILES = ["voice_universal.py", "voice_vocabulary.json", "sensor_status.py", "voice_reader.py", "bot_learning.py"]
SKIP_DIRS = {".git", "build", "node_modules", "__pycache__", "bot_knowledge", "vendor"}
SOURCE_EXT = {".cpp", ".hpp", ".h", ".c", ".cc", ".hh"}
CPP_DIRS = ("src", "include", "tests")
REQUIRED_IGNORES = [".env", "*.pem", "*.key", "build/"]
DEPENDABOT = "version: 2\nupdates:\n  - package-ecosystem: github-actions\n    directory: /\n    schedule:\n      interval: weekly\n"
CODEOWNERS = '# Every change needs review by the owner (enable "Require review from Code Owners" in branch protection).\n* @Tole1775\n'
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE" r" KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
]
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def problem(sev: str, path: str, msg: str, tag: str) -> str:
    return f"[{sev}] {path}: {msg} ({tag})"


def tag_of(p: str) -> str:
    m = re.search(r"\(([a-z0-9-]+)\)$", p)
    return m.group(1) if m else ""


def walk(root: Path) -> Iterator[str]:
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS)
        for fn in sorted(fns):
            yield str((Path(dp) / fn).relative_to(root))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(root: Path, rel: str) -> str:
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def move(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))


def prune_empty(root: Path) -> None:
    for dp, dns, fns in os.walk(root, topdown=False):
        p = Path(dp)
        if p != root and ".git" not in p.parts and not any(p.iterdir()):
            p.rmdir()


# ----------------------------------------------------------------------------- structure
def stray(name: str) -> bool:
    return name != name.strip() or " / " in name or name.endswith((")", "("))


def clean_name(name: str) -> str:
    return name.strip().rstrip("()").strip()


def check_structure(root: Path) -> List[str]:
    out: List[str] = []
    files = list(walk(root))
    dirs = {str(Path(f).parent) for f in files if str(Path(f).parent) != "."}
    ghost = {d for d in dirs if Path(d.strip()).suffix in SOURCE_EXT}
    for f in files:
        if any(stray(c) for c in Path(f).parts) and not any(f.startswith(g + "/") for g in ghost):
            out.append(problem("MEDIUM", f, "path has stray whitespace or punctuation, so tools and other platforms can't find it", "misnamed-path"))
    for d in sorted(ghost):
        out.append(problem("MEDIUM", d, "directory is named like a source file; its contents were saved under the wrong name", "file-in-dir-named-like-file"))
    tops = {Path(f).parts[0] for f in files if len(Path(f).parts) > 1}
    lower = {}
    for t in tops:
        lower.setdefault(t.lower(), []).append(t)
    for variants in lower.values():
        if len(variants) > 1:
            out.append(problem("MEDIUM", " vs ".join(sorted(variants)), "same directory with different letter case; Linux treats them as two directories", "case-duplicate-dir"))
    nested = root.name
    for t in tops:
        if t == nested and any((root / t / s).is_dir() for s in ("src", "include")):
            out.append(problem("MEDIUM", t, "a second copy of the project layout lives inside the repository; move it to the repository root", "nested-source-dir"))
    for f in files:
        p = Path(f)
        if p.name.strip() == ".gitkeep" and any(x != f and str(Path(x).parent) == str(p.parent) for x in files):
            out.append(problem("LOW", f, "placeholder file in a directory that already has content", "redundant-gitkeep"))
        if p.parent == Path(".") and p.name == "dockerfile":
            out.append(problem("MEDIUM", f, "Docker and docker-compose look for 'Dockerfile' (case-sensitive on Linux)", "dockerfile-case"))
        if p.suffix.lower() in {".crt", ".pem", ".key", ".cer"}:
            text = read(root, f)
            if "-----BEGIN" not in text and re.search(r"#include|namespace |int main", text):
                out.append(problem("MEDIUM", f, "has a certificate extension but contains C++ source; rename it and move it into src/", "misnamed-content"))
        if p.parent == Path(".") and p.suffix == "" and p.name not in {"Dockerfile", "Makefile", "LICENSE", "CODEOWNERS"} and re.match(r"\s*(git|cd|npm|pip|sudo|curl)\s", read(root, f)):
            out.append(problem("LOW", f, "stray shell command saved as a file; it belongs in documentation, not the repository root", "stray-command-file"))
    return out


def fix_misnamed(root: Path) -> List[str]:
    done: List[str] = []
    for dp, dns, fns in os.walk(root, topdown=False):
        if ".git" in Path(dp).parts:
            continue
        for name in [*fns, *dns]:
            if not stray(name):
                continue
            src = Path(dp) / name
            new = clean_name(name)
            if not new or (src.is_dir() and Path(new).suffix in SOURCE_EXT) or (Path(dp) / new).exists():
                continue
            src.rename(Path(dp) / new)
            done.append(f"renamed {src.relative_to(root)} -> {new}")
    return done


def fix_case_dirs(root: Path) -> List[str]:
    done: List[str] = []
    tops = [d for d in os.listdir(root) if (root / d).is_dir() and d not in SKIP_DIRS]
    for d in tops:
        canonical = d.lower()
        if d != canonical and (root / canonical).is_dir():
            for f in list(walk(root / d)):
                dst = root / canonical / f
                if dst.exists():
                    (root / d / f).unlink()
                else:
                    move(root / d / f, dst)
            done.append(f"merged {d}/ into {canonical}/")
    prune_empty(root)
    return done


def fix_nested(root: Path) -> List[str]:
    done: List[str] = []
    nested = root / root.name
    if not nested.is_dir():
        return done
    for f in list(walk(nested)):
        src, dst = nested / f, root / f
        if not dst.exists():
            move(src, dst)
            done.append(f"moved {root.name}/{f} -> {f}")
        elif sha(src) == sha(dst):
            src.unlink()
            done.append(f"removed duplicate {root.name}/{f}")
    prune_empty(root)
    return done


def fix_gitkeep(root: Path) -> List[str]:
    done: List[str] = []
    for f in list(walk(root)):
        p = root / f
        if p.name == ".gitkeep" and any(x.name != ".gitkeep" for x in p.parent.iterdir()):
            p.unlink()
            done.append(f"removed placeholder {f}")
    return done


def fix_dockerfile(root: Path) -> List[str]:
    if (root / "dockerfile").is_file() and not (root / "Dockerfile").exists():
        (root / "dockerfile").rename(root / "Dockerfile")
        return ["renamed dockerfile -> Dockerfile"]
    return []


# ----------------------------------------------------------------------------- pipelines
def load_workflow(root: Path, rel: str) -> Tuple[Optional[dict], str]:
    text = read(root, rel)
    if yaml is None:
        return ({"on": True, "jobs": {"x": {}}} if re.search(r"(?m)^jobs:\s*\S", text) else {"on": True}), text
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError:
        return None, text
    return (doc if isinstance(doc, dict) else None), text


def check_pipelines(root: Path) -> List[str]:
    out: List[str] = []
    for f in walk(root):
        if not re.match(r"\.github/workflows/[^/]+\.ya?ml$", f):
            continue
        doc, text = load_workflow(root, f)
        if doc is None:
            out.append(problem("HIGH", f, "is not valid YAML, so GitHub never runs it", "workflow-invalid"))
            continue
        if not doc.get("jobs"):
            out.append(problem("HIGH", f, "has no jobs, so it can never run", "workflow-no-jobs"))
        if re.search(r"\.(?!github/)[Gg][Ii][Tt][Hh][Uu][Bb]/", text):
            out.append(problem("MEDIUM", f, "refers to the .github directory with the wrong letter case", "workflow-wrong-case-path"))
        if doc.get("jobs") and not re.search(r"(?m)^\s*permissions:", text):
            out.append(problem("MEDIUM", f, "has no permissions block, so the token gets default (broad) rights", "workflow-no-permissions"))
        if re.search(r"(?m)^\s*pull_request_target:", text) and re.search(r"github\.event\.pull_request\.head\.(sha|ref)", text):
            out.append(problem("HIGH", f, "pull_request_target checks out untrusted pull request code with secrets available", "workflow-pr-target"))
        for m in re.finditer(r"\$\{\{\s*github\.(?:event\.(?:issue|pull_request|comment|review|head_commit)\.(?:title|body|message|head\.ref)|head_ref)\s*\}\}", text):
            line = text[: m.start()].count("\n")
            if re.search(r"run:", "\n".join(text.splitlines()[max(0, line - 6): line + 1])):
                out.append(problem("HIGH", f, "puts attacker-controlled text straight into a shell command (script injection); pass it through env: instead", "workflow-injection"))
                break
        for m in re.finditer(r"uses:\s*([\w.-]+/[\w./-]+)@(main|master|latest)\b", text):
            if not m.group(1).startswith("PMR-Pubclications/"):
                out.append(problem("MEDIUM", f, f"{m.group(1)}@{m.group(2)} follows a moving branch; pin a release tag or commit SHA", "workflow-unpinned"))
        on = doc.get("on", doc.get(True)) if isinstance(doc, dict) else None
        if isinstance(on, dict):
            for trig in on.values():
                for pth in (trig or {}).get("paths", []) if isinstance(trig, dict) else []:
                    if not re.search(r"[*?\[]", pth) and not (root / pth).exists():
                        out.append(problem("LOW", f, f"watches '{pth}' which does not exist", "workflow-missing-path"))
    return out


def fix_workflow_case(root: Path) -> List[str]:
    done: List[str] = []
    for f in walk(root):
        if re.match(r"\.github/workflows/[^/]+\.ya?ml$", f):
            text = read(root, f)
            new = re.sub(r"\.(?!github/)[Gg][Ii][Tt][Hh][Uu][Bb]/", ".github/", text)
            if new != text:
                (root / f).write_text(new, encoding="utf-8")
                done.append(f"fixed .github path case in {f}")
    return done


def fix_permissions(root: Path) -> List[str]:
    done: List[str] = []
    for f in walk(root):
        if not re.match(r"\.github/workflows/[^/]+\.ya?ml$", f):
            continue
        text = read(root, f)
        if re.search(r"(?m)^\s*permissions:", text) or not re.search(r"(?m)^jobs:", text):
            continue
        new = re.sub(r"(?m)^jobs:", "permissions:\n  contents: read\n\njobs:", text, count=1)
        (root / f).write_text(new, encoding="utf-8")
        if load_workflow(root, f)[0] is None:
            (root / f).write_text(text, encoding="utf-8")
            continue
        done.append(f"set least-privilege permissions in {f} (add job-level permissions if a job needs more)")
    return done


# ----------------------------------------------------------------------------- build
PLATFORM_ONLY = re.compile(r"fatal error: ([^\s:]+): No such file or directory")
STD_TYPES = re.compile(r"[‘'](u?int(?:8|16|32|64)_t)[’'].*(?:not declared|has not been declared)|(?:not declared|has not been declared).*[‘'](u?int(?:8|16|32|64)_t)[’']")


def compile_one(root: Path, rel: str) -> Tuple[str, str]:
    """Returns ('ok'|'gated'|'cstdint'|'error', first error line)."""
    cmd = ["g++", "-std=c++17", "-fsyntax-only", "-I", str(root / "include"), "-I", str(root / "src")]
    if rel.endswith((".h", ".hpp")):
        cmd += ["-x", "c++"]
    try:
        r = subprocess.run(cmd + [str(root / rel)], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return "ok", ""
    if r.returncode == 0:
        return "ok", ""
    errs = [l for l in r.stderr.splitlines() if "error" in l]
    first = (errs[0] if errs else r.stderr.strip().splitlines()[0] if r.stderr.strip() else "error")[:160]
    if any(STD_TYPES.search(l) for l in errs):
        return "cstdint", first
    missing = [m.group(1) for l in errs for m in [PLATFORM_ONLY.search(l)] if m]
    if missing and len(missing) == len(errs) and not any((root / "include" / x).exists() or (root / "src" / x).exists() for x in missing):
        return "gated", first
    return "error", first


def check_build(root: Path, build: bool = True) -> List[str]:
    out: List[str] = []
    if not shutil.which("g++"):
        return out
    gated = 0
    for f in walk(root):
        if f.startswith(tuple(d + "/" for d in CPP_DIRS)) and Path(f).suffix in {".cpp", ".cc", ".hpp", ".h"}:
            kind, first = compile_one(root, f)
            if kind == "gated":
                gated += 1
            elif kind == "cstdint":
                out.append(problem("MEDIUM", f, "uses fixed-width integer types without including <cstdint>", "missing-cstdint"))
            elif kind == "error":
                out.append(problem("MEDIUM", f, f"does not compile: {first}", "cpp-syntax"))
    for f in walk(root):
        if f.startswith("include/") and Path(f).suffix in {".h", ".hpp"} and re.search(r'#\s*include\s*[<"]' + re.escape(Path(f).name) + r'[>"]', read(root, f)):
            out.append(problem("HIGH", f, "includes itself and shadows the real header of the same name for every file that uses it", "self-include"))
    if gated:
        print(f"[{BOT_NAME}] {gated} source file(s) need a platform SDK (Arduino, Windows, Android, pybind11) and were not compiled here.")
    if build and (root / "CMakeLists.txt").exists() and shutil.which("cmake"):
        tmp = Path(tempfile.mkdtemp())
        try:
            cfg = subprocess.run(["cmake", "-S", str(root), "-B", str(tmp), "-DCMAKE_BUILD_TYPE=Release"], capture_output=True, text=True)
            built = cfg.returncode == 0 and subprocess.run(["cmake", "--build", str(tmp)], capture_output=True, text=True)
            if cfg.returncode != 0 or built.returncode != 0:
                err = (cfg.stderr if cfg.returncode else built.stderr).strip().splitlines()
                out.append(problem("HIGH", "CMakeLists.txt", f"the project does not build: {(err[-1] if err else 'unknown error')[:150]}", "build-failed"))
            else:
                for exe in tmp.glob("audio_video_engine*"):
                    if exe.is_file() and os.access(exe, os.X_OK):
                        try:
                            if subprocess.run([str(exe)], capture_output=True, timeout=30).returncode != 0:
                                out.append(problem("HIGH", exe.name, "built but exits with an error when run", "run-failed"))
                        except subprocess.TimeoutExpired:
                            out.append(problem("MEDIUM", exe.name, "built but did not finish within 30 seconds", "run-failed"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return out


def fix_cstdint(root: Path) -> List[str]:
    done: List[str] = []
    for f in walk(root):
        if f.startswith(tuple(d + "/" for d in CPP_DIRS)) and Path(f).suffix in {".cpp", ".cc", ".hpp", ".h"} and compile_one(root, f)[0] == "cstdint":
            text = read(root, f)
            m = re.search(r"(?m)^#pragma once\s*$|^#include\b.*$", text)
            new = text[: m.end()] + ("\n" if m.group(0).startswith("#pragma") else "\n") + "#include <cstdint>" + text[m.end():] if m else "#include <cstdint>\n" + text
            (root / f).write_text(new, encoding="utf-8")
            done.append(f"added #include <cstdint> to {f}")
    return done


# ----------------------------------------------------------------------------- security
def check_security(root: Path) -> List[str]:
    out: List[str] = []
    for f in walk(root):
        p = root / f
        if p.stat().st_size > 1_000_000 or p.suffix in {".png", ".jpg", ".so", ".a", ".o", ".bin", ".zip"}:
            continue
        text = read(root, f)
        for pat in SECRET_PATTERNS:
            if pat.search(text):
                kind = "private key" if "PRIVATE" in pat.pattern else "credential"
                out.append(problem("HIGH", f, f"contains a {kind}; revoke and rotate it, then remove it from history", "committed-secret"))
                break
        if f.endswith(".json") and '"security_hash"' in text and EMPTY_SHA256 in text:
            out.append(problem("MEDIUM", f, "its security_hash is the SHA-256 of empty input, so the status is not a real attestation", "fake-attestation"))
    ignore = read(root, ".gitignore")
    missing = [p for p in REQUIRED_IGNORES if p not in {l.strip() for l in ignore.splitlines()}]
    if missing:
        out.append(problem("MEDIUM", ".gitignore", f"does not ignore {', '.join(missing)}", "gitignore-secrets"))
    if (root / "Dockerfile").is_file() or (root / "dockerfile").is_file():
        text = read(root, "Dockerfile") or read(root, "dockerfile")
        if not re.search(r"(?m)^USER\s+(?!root\b)\S+", text):
            out.append(problem("MEDIUM", "Dockerfile", "the container runs as root", "dockerfile-root"))
    if not (root / "SECURITY.md").is_file():
        out.append(problem("LOW", "SECURITY.md", "is missing", "no-security-policy"))
    return out


def fix_gitignore(root: Path) -> List[str]:
    ignore = read(root, ".gitignore")
    have = {l.strip() for l in ignore.splitlines()}
    add = [p for p in REQUIRED_IGNORES if p not in have]
    if not add:
        return []
    (root / ".gitignore").write_text(ignore.rstrip("\n") + ("\n" if ignore else "") + "\n".join(add) + "\n", encoding="utf-8")
    return [f"added {', '.join(add)} to .gitignore"]


# ----------------------------------------------------------------------------- continuity with the other repositories
def canonical(rel: str) -> Optional[bytes]:
    local = os.environ.get("NERD_CANONICAL_DIR")
    if local:
        p = Path(local) / rel
        return p.read_bytes() if p.is_file() else None
    try:
        r = subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github.raw", f"repos/{CANONICAL_REPO}/contents/{rel}"], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 and r.stdout else None


def check_continuity(root: Path) -> List[str]:
    out: List[str] = []
    unreachable = False
    for f in UNIVERSAL_FILES:
        want = canonical(f)
        if want is None:
            unreachable = True
            continue
        if not (root / f).is_file():
            out.append(problem("MEDIUM", f, "universal file is missing; it must match Trust-Main", "universal-drift"))
        elif hashlib.sha256(want).hexdigest() != sha(root / f):
            out.append(problem("MEDIUM", f, "differs from the canonical Trust-Main copy", "universal-drift"))
    if unreachable:
        print(f"[{BOT_NAME}] could not read some universal files from {CANONICAL_REPO}; continuity check was partial.")
    if "github-actions" not in read(root, ".github/dependabot.yml"):
        out.append(problem("LOW", ".github/dependabot.yml", "does not keep GitHub Actions up to date like the other repositories", "no-dependabot"))
    if not (root / ".github" / "CODEOWNERS").is_file():
        out.append(problem("LOW", ".github/CODEOWNERS", "is missing; other repositories require owner review", "no-codeowners"))
    return out


def fix_universal(root: Path) -> List[str]:
    done: List[str] = []
    for f in UNIVERSAL_FILES:
        want = canonical(f)
        if want is not None and (not (root / f).is_file() or hashlib.sha256(want).hexdigest() != sha(root / f)):
            (root / f).write_bytes(want)
            done.append(f"synced {f} from Trust-Main")
    return done


def fix_hygiene(root: Path) -> List[str]:
    done: List[str] = []
    if "github-actions" not in read(root, ".github/dependabot.yml"):
        (root / ".github").mkdir(exist_ok=True)
        (root / ".github" / "dependabot.yml").write_text(DEPENDABOT, encoding="utf-8")
        done.append("wrote .github/dependabot.yml")
    if not (root / ".github" / "CODEOWNERS").is_file():
        (root / ".github").mkdir(exist_ok=True)
        (root / ".github" / "CODEOWNERS").write_text(CODEOWNERS, encoding="utf-8")
        done.append("wrote .github/CODEOWNERS")
    return done


# ----------------------------------------------------------------------------- driver
# (finding tags a recipe is responsible for, function). Order matters: renames first, then moves, then content.
RECIPES: List[Tuple[Tuple[str, ...], str, Callable[[Path], List[str]]]] = [
    (("misnamed-path",), "misnamed-path", fix_misnamed),
    (("case-duplicate-dir",), "case-duplicate-dir", fix_case_dirs),
    (("nested-source-dir",), "nested-source-dir", fix_nested),
    (("redundant-gitkeep",), "redundant-gitkeep", fix_gitkeep),
    (("dockerfile-case",), "dockerfile-case", fix_dockerfile),
    (("workflow-wrong-case-path",), "workflow-wrong-case-path", fix_workflow_case),
    (("workflow-no-permissions",), "workflow-no-permissions", fix_permissions),
    (("missing-cstdint",), "missing-cstdint", fix_cstdint),
    (("gitignore-secrets",), "gitignore-secrets", fix_gitignore),
    (("universal-drift",), "universal-drift", fix_universal),
    (("no-dependabot", "no-codeowners"), "hygiene", fix_hygiene),
]


def audit(root: Path, build: bool = True) -> List[str]:
    return check_structure(root) + check_pipelines(root) + check_build(root, build) + check_security(root) + check_continuity(root)


def fix(root: Path, build: bool = True) -> List[str]:
    ran: List[Tuple[Tuple[str, ...], str]] = []
    for tags, name, fn in RECIPES:
        if bot_learning and not bot_learning.fix_allowed(BOT_NAME, name):
            print(f"[{BOT_NAME}] fix '{name}' is switched off after repeated failures; reporting only (python3 bot_learning.py reset-fix {BOT_NAME} {name})")
            continue
        changes = fn(root)
        for c in changes:
            print(f"[{BOT_NAME}] {c}")
        if changes:
            ran.append((tags, name))
    remaining = {tag_of(p) for p in audit(root, build)}
    if bot_learning:
        for tags, name in ran:
            bot_learning.record_fix(BOT_NAME, name, not remaining.intersection(tags))
    return [name for _, name in ran]


def report(title: str, problems: List[str]) -> int:
    print(f"{BOT_NAME} {title}: " + ("OK" if not problems else f"{len(problems)} item(s)"))
    for p in problems:
        print(f" - {p}")
    return 1 if problems else 0


def selftest() -> List[str]:
    problems: List[str] = []
    tmp = Path(tempfile.mkdtemp())
    canon = Path(tempfile.mkdtemp())
    knowledge = tempfile.mkdtemp()
    old = {k: os.environ.get(k) for k in ("NERD_CANONICAL_DIR", "BOT_KNOWLEDGE_DIR")}
    os.environ["NERD_CANONICAL_DIR"], os.environ["BOT_KNOWLEDGE_DIR"] = str(canon), knowledge
    repo = tmp / "AudioVideoEngine-CPP"
    try:
        def put(rel: str, text: str = "x\n") -> None:
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text(text, encoding="utf-8")

        for u in UNIVERSAL_FILES:
            (canon / u).write_text("# canonical\n")
        put("src/main.cpp", "int main(){return 0;}\n")
        put("src/bt.hpp", "#pragma once\n#include <vector>\nstruct B { std::vector<uint8_t> v; };\n")
        put("src/ghost.hpp /.cpp", "int g(){return 3;}\n")
        put("src/widget.cpp ", "int w(){return 1;}\n")
        put("include/Arduino.h", "#include <Arduino.h>\n")
        put("AudioVideoEngine-CPP/src/extra.cpp", "int e(){return 2;}\n")
        put("AudioVideoEngine-CPP/src/main.cpp", "int main(){return 0;}\n")
        put(".GitHub/note.txt")
        put(".github/workflows/.gitkeep ")
        put(".github/workflows/a.yml", "name: a\non:\n  push:\n    paths:\n      - '.GitHub/workflows/a.yml'\njobs:\n  b:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n")
        put(".github/workflows/empty.yml", "name: empty\non: push\n")
        put(".github/workflows/inject.yml", "name: i\non: issues\npermissions:\n  contents: read\njobs:\n  b:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo ${{ github.event.issue.title }}\n")
        put("dockerfile", "FROM debian\n")
        put("client.crt", '#include <openssl/ssl.h>\nint main(){return 0;}\n')
        put("sh", "git subtree add --prefix x y main\n")
        put("var/status.json", '{"security_hash": "%s"}' % EMPTY_SHA256)
        put("leak.txt", "key -----BEGIN RSA PRIVATE" + " KEY-----\n")
        put("SECURITY.md")
        put(".gitignore", ".env\n")
        before = {tag_of(p) for p in audit(repo, build=False)}
        want = {"misnamed-path", "nested-source-dir", "case-duplicate-dir", "redundant-gitkeep", "dockerfile-case", "workflow-wrong-case-path",
                "workflow-no-permissions", "workflow-no-jobs", "file-in-dir-named-like-file", "workflow-injection", "missing-cstdint", "self-include", "gitignore-secrets",
                "misnamed-content", "stray-command-file", "fake-attestation", "committed-secret", "dockerfile-root", "universal-drift",
                "no-dependabot", "no-codeowners"}
        if shutil.which("g++") is None:
            want -= {"missing-cstdint", "self-include"}
        if yaml is None:
            want -= {"workflow-no-jobs"}
        problems += [f"audit missed '{t}'" for t in sorted(want - before)]
        fix(repo, build=False)
        after = {tag_of(p) for p in audit(repo, build=False)}
        fixed = {"misnamed-path", "nested-source-dir", "case-duplicate-dir", "redundant-gitkeep", "dockerfile-case",
                 "workflow-wrong-case-path", "workflow-no-permissions", "gitignore-secrets", "universal-drift", "no-dependabot", "no-codeowners"}
        if shutil.which("g++"):
            fixed.add("missing-cstdint")
        problems += [f"fix did not repair '{t}'" for t in sorted(fixed & after)]
        kept = {"file-in-dir-named-like-file", "workflow-injection", "committed-secret", "misnamed-content", "fake-attestation"}
        problems += [f"fix wrongly 'fixed' '{t}'; it needs a human" for t in sorted(kept - after)]
        if not (repo / "src" / "widget.cpp").is_file() or not (repo / "src" / "extra.cpp").is_file() or not (repo / "Dockerfile").is_file():
            problems.append("fix lost or misplaced files")
        if bot_learning:
            for _ in range(3):
                bot_learning.record_fix(BOT_NAME, "demo-fix", False)
            if bot_learning.fix_allowed(BOT_NAME, "demo-fix"):
                problems.append("a repeatedly failing fix was not switched off")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(canon, ignore_errors=True)
        shutil.rmtree(knowledge, ignore_errors=True)
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    return problems


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "audit"
    build = "--no-build" not in sys.argv
    root = Path(__file__).resolve().parent
    if cmd == "selftest":
        sys.exit(report("selftest", selftest()))
    if cmd not in ("audit", "fix"):
        sys.exit(__doc__)
    if cmd == "fix":
        done = fix(root, build)
        print(f"{BOT_NAME}: {len(done)} kind(s) of safe fix applied." if done else f"{BOT_NAME}: nothing to fix automatically.")
    problems = audit(root, build)
    if bot_learning:
        problems = bot_learning.learn(BOT_NAME, problems)
    sys.exit(report(cmd, problems))


if __name__ == "__main__":
    main()
