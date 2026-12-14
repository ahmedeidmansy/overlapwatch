# MIT License
#
# Copyright (c) 2026 Ahmed Mansy
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""Thin git helpers. Everything is read-only: overlapwatch never writes to your repo."""
import os
import re
import subprocess
from collections import namedtuple

Worktree = namedtuple("Worktree", "path branch head bare")


class GitError(RuntimeError):
    pass


def git(cwd, *args, check=True):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")  # never refresh the index: strictly read-only
    p = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, env=env, timeout=30)
    out = p.stdout.decode("utf-8", "replace")
    if check and p.returncode != 0:
        raise GitError(p.stderr.decode("utf-8", "replace").strip() or "git failed")
    return out if p.returncode == 0 else ""


def toplevel(cwd):
    return git(cwd, "rev-parse", "--show-toplevel").strip()


def worktrees(cwd):
    """All worktrees of the repo that `cwd` belongs to (same list `wt list` shows)."""
    out = git(cwd, "worktree", "list", "--porcelain")
    res, cur = [], {}
    for line in out.splitlines() + [""]:
        if not line:
            if cur:
                res.append(Worktree(cur["worktree"], cur.get("branch", "").replace("refs/heads/", "") or "(detached)",
                                    cur.get("HEAD", ""), "bare" in cur))
            cur = {}
            continue
        k, _, v = line.partition(" ")
        cur[k] = v
    return [w for w in res if not w.bare]


def default_branch(cwd):
    ref = git(cwd, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False).strip()
    if ref:
        return ref.replace("refs/remotes/", "")
    for cand in ("main", "master", "trunk", "develop"):
        if git(cwd, "rev-parse", "--verify", "--quiet", cand, check=False).strip():
            return cand
    raise GitError("cannot find a default branch; pass --base")


def merge_base(cwd, base):
    commit = git(cwd, "rev-parse", "--verify", "--end-of-options", base + "^{commit}").strip()
    return git(cwd, "merge-base", commit, "HEAD").strip()


def changed_files(cwd, base_commit):
    """{path: (status, old_path)} for work tree vs base (committed + uncommitted + untracked)."""
    res = {}
    out = git(cwd, "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-M", "-z", base_commit)
    parts = out.split("\0")
    i = 0
    while i < len(parts) and parts[i]:
        st = parts[i][0]
        if st in "RC":
            res[parts[i + 2]] = ("R", parts[i + 1])
            i += 3
        else:
            res[parts[i + 1]] = (st, parts[i + 1])
            i += 2
    for p in git(cwd, "ls-files", "-o", "--exclude-standard", "-z").split("\0"):
        if p:
            res[p] = ("A", p)
    return res


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def hunks(cwd, base_commit, *paths):
    """[(old_start, old_len, new_start, new_len)] for one file, zero context."""
    out = git(cwd, "diff", "--no-ext-diff", "--no-textconv", "-U0", "--no-color", "-M", base_commit, "--", *paths, check=False)
    res = []
    for line in out.splitlines():
        m = _HUNK.match(line)
        if m:
            a, b, c, d = m.groups()
            res.append((int(a), 1 if b is None else int(b), int(c), 1 if d is None else int(d)))
    return res


def show(cwd, rev, path):
    return git(cwd, "show", "%s:%s" % (rev, path), check=False)


def read_work(cwd, path):
    try:
        full = os.path.join(cwd, path)
        if os.path.islink(full) or os.path.commonpath([os.path.realpath(cwd), os.path.realpath(full)]) != os.path.realpath(cwd):
            return ""
        if not os.path.isfile(full):
            return ""
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            return f.read(1000000)
    except OSError:
        return ""


def added_text(cwd, base_commit, path, status):
    """Text of the lines this worktree added to `path` (whole file when new)."""
    if status == "A":
        return read_work(cwd, path)
    out = git(cwd, "diff", "--no-ext-diff", "--no-textconv", "-U0", "--no-color", "-M", base_commit, "--", path, check=False)
    return "\n".join(l[1:] for l in out.splitlines() if l.startswith("+") and not l.startswith("+++"))

"""Find top-level-ish symbols (functions, classes, ...) in source text.

Python uses the real `ast` module. Other languages use line patterns: a symbol
runs from its definition line to the line before the next definition. This is a
heuristic and the README says so.
"""
import ast
import re

_PATTERNS = {
    "js": [r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\*?\s+([A-Za-z_$][\w$]*)",
           r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)",
           r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>",
           r"^\s*(?:export\s+)?(?:interface|type|enum)\s+([A-Za-z_$][\w$]*)"],
    "go": [r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)", r"^type\s+([A-Za-z_]\w*)"],
    "rs": [r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)",
           r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|impl)\s+([A-Za-z_]\w*)"],
    "java": [r"^\s*(?:public|private|protected|static|final|abstract|synchronized|\s)*"
             r"[\w<>\[\],.? ]+\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:throws [\w., ]+)?\s*\{?\s*$",
             r"^\s*(?:public\s+|final\s+|abstract\s+)*(?:class|interface|enum|record)\s+([A-Za-z_]\w*)"],
    "rb": [r"^\s*def\s+(?:self\.)?([A-Za-z_]\w*[?!=]?)", r"^\s*(?:class|module)\s+([A-Z]\w*)"],
}
_EXT = {".js": "js", ".jsx": "js", ".ts": "js", ".tsx": "js", ".mjs": "js", ".cjs": "js",
        ".go": "go", ".rs": "rs", ".java": "java", ".kt": "java", ".rb": "rb"}


def _ext(path):
    i = path.rfind(".")
    return path[i:].lower() if i >= 0 else ""


def supported(path):
    return _ext(path) == ".py" or _ext(path) in _EXT


def symbols(path, text):
    """[(name, start_line, end_line)] 1-based, inclusive."""
    ext = _ext(path)
    if ext == ".py":
        return _py(text)
    lang = _EXT.get(ext)
    if not lang:
        return []
    pats = [re.compile(p) for p in _PATTERNS[lang]]
    lines = text.splitlines()
    found = []
    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith(("//", "#", "*", "/*")):
            continue
        for p in pats:
            m = p.match(line)
            if m:
                name = m.group(1)
                if name not in ("if", "for", "while", "switch", "catch", "return", "else", "new"):
                    found.append((name, i))
                break
    out = []
    for k, (name, start) in enumerate(found):
        end = found[k + 1][1] - 1 if k + 1 < len(found) else max(len(lines), start)
        out.append((name, start, max(end, start)))
    return out


def _py(text):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    out = []

    def walk(node, prefix):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                start = min([ch.lineno] + [d.lineno for d in ch.decorator_list])
                name = prefix + ch.name
                out.append((name, start, getattr(ch, "end_lineno", ch.lineno)))
                if isinstance(ch, ast.ClassDef):
                    walk(ch, name + ".")
    walk(tree, "")
    return out


def touching(syms, start, length):
    """Names of the innermost symbols overlapping the line range [start, start+len-1]."""
    end = start + max(length, 1) - 1
    hit = [s for s in syms if s[1] <= end and s[2] >= start]
    # keep innermost: drop a symbol if another hit lies strictly inside it
    keep = []
    for s in hit:
        if not any(o is not s and o[1] >= s[1] and o[2] <= s[2] and (o[1], o[2]) != (s[1], s[2]) for o in hit):
            keep.append(s[0])
    return keep

"""Compute what each worktree is touching and where two worktrees collide."""
import fnmatch
import os
import re
from collections import namedtuple


SEV = {"info": 0, "medium": 1, "high": 2}
LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock", "poetry.lock", "uv.lock",
             "Gemfile.lock", "go.sum", "composer.lock", "bun.lockb"}
MANIFESTS = {"package.json", "pyproject.toml", "Cargo.toml", "go.mod", "requirements.txt", "Gemfile", "pom.xml",
             "build.gradle", "composer.json", "Dockerfile", "docker-compose.yml"}
MIGRATION_DIRS = ("migrations", "migrate", "alembic/versions", "db/migrate")
LAYERS = ("dependency", "assets")
NEAR = 5  # lines
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
_COMMON = {"main", "init", "test", "self", "name", "data", "value", "this", "true", "false", "none", "null",
           "string", "list", "dict", "type", "args", "item", "items", "result", "return", "index", "size"}

Foot = namedtuple("Foot", "status old_path ranges touched added idents")
Finding = namedtuple("Finding", "a b path severity kind detail")


def load_config(repo_root):
    """`.overlapwatchignore`: one glob per line. `critical: GLOB` marks a file that must never be edited by two agents."""
    ignore, critical = [], []
    p = os.path.join(repo_root, ".overlapwatchignore")
    if not os.path.islink(p) and os.path.isfile(p):
        for line in open(p, encoding="utf-8").read(100000).splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("critical:"):
                critical.append(line[9:].strip())
            else:
                ignore.append(line)
    return ignore, critical


def _match(path, pats):
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(os.path.basename(path), p) for p in pats)


def asset(path, critical=()):
    """Kind of high-blast-radius file, or None."""
    base = os.path.basename(path)
    if _match(path, critical):
        return "critical"
    if any(("/" + path).find("/" + d + "/") >= 0 for d in MIGRATION_DIRS):
        return "migration"
    if base in LOCKFILES:
        return "lockfile"
    if base in MANIFESTS or base.startswith(".env"):
        return "config"
    return None


def footprint(wt_path, base_commit, ignore=()):
    """{path: Foot} for one worktree, measured against the shared base commit."""
    res = {}
    for path, (st, old) in changed_files(wt_path, base_commit).items():
        if _match(path, ignore):
            continue
        ranges, touched, added = [], set(), set()
        if st in "MR":
            hs = hunks(wt_path, base_commit, *sorted({old, path}))
            base_text = show(wt_path, base_commit, old) if supported(old) else ""
            new_text = read_work(wt_path, path) if supported(path) else ""
            bs, ns = symbols(old, base_text), symbols(path, new_text)
            base_names = {s[0] for s in bs}
            for a, b, c, d in hs:
                ranges.append((a, a + b - 1) if b > 0 else (a, a))
                touched.update(touching(bs, a, b if b > 0 else 1))
                if d > 0:
                    added.update(n for n in touching(ns, c, d) if n not in base_names)
        elif st == "A" and supported(path):
            added.update(s[0] for s in symbols(path, read_work(wt_path, path)))
        elif st == "D" and supported(old):
            touched.update(s[0] for s in symbols(old, show(wt_path, base_commit, old)))
        idents = frozenset(_IDENT.findall(added_text(wt_path, base_commit, path, st))) if st != "D" else frozenset()
        res[path] = Foot(st, old, ranges, touched, added, idents)
    return res


def _range_gap(r1, r2):
    """0 if the ranges overlap, else the number of lines between them."""
    if r1[0] <= r2[1] and r2[0] <= r1[1]:
        return 0
    return r2[0] - r1[1] if r1[1] < r2[0] else r1[0] - r2[1]


def _fmt(r):
    return "%d" % r[0] if r[0] == r[1] else "%d-%d" % r


def _closest(x, y):
    return min(((_range_gap(r1, r2), r1, r2) for r1 in x.ranges for r2 in y.ranges), key=lambda t: t[0])


def compare(na, fa, nb, fb, critical=(), layers=LAYERS):
    out = []
    add = lambda p, sev, kind, msg: out.append(Finding(na, nb, p, sev, kind, msg))
    by_old_b = {f.old_path: p for p, f in fb.items() if f.status in "RD"}
    for path, x in fa.items():
        y = fb.get(path)
        if y is None:
            if (x.status == "M" and x.old_path in by_old_b) or (x.status in "RD" and x.old_path in fb):
                add(path, "high", "delete-or-rename-vs-edit", "one side renamed/deleted this file while the other edits it")
            continue
        if x.status == "A" and y.status == "A":
            add(path, "high", "both-add-file", "both created the same new file")
            continue
        if (x.status == "D") != (y.status == "D"):
            add(path, "high", "delete-vs-edit", "one side deletes it, the other edits it")
            continue
        if x.status == "D":
            continue
        n0 = len(out)
        gap = _closest(x, y) if x.ranges and y.ranges else None
        sym, newsym = sorted(x.touched & y.touched), sorted(x.added & y.added)
        if gap is not None and gap[0] == 0:
            add(path, "high", "same-lines", "edits overlap: lines %s vs %s" % (_fmt(gap[1]), _fmt(gap[2])))
        if sym:
            add(path, "high", "same-symbol", "both change " + ", ".join(sym))
        if newsym:
            add(path, "high", "same-new-symbol", "both add " + ", ".join(newsym))
        if gap is not None and 0 < gap[0] <= NEAR and not sym:
            add(path, "medium", "adjacent-lines", "edits %d lines apart (%s vs %s)" % (gap[0], _fmt(gap[1]), _fmt(gap[2])))
        kind = asset(path, critical) if "assets" in layers else None
        if kind in ("critical", "migration") and len(out) == n0:
            add(path, "high", "critical-asset", "both change a %s file" % kind)
        elif kind in ("lockfile", "config") and len(out) == n0:
            add(path, "medium", "shared-" + kind, "both change a %s file" % kind)
        elif len(out) == n0:
            add(path, "info", "same-file", "same file, different places")
    if "assets" in layers:
        dirs_a = {os.path.dirname(p) for p, f in fa.items() if f.status == "A" and asset(p) == "migration"}
        dirs_b = {os.path.dirname(p) for p, f in fb.items() if f.status == "A" and asset(p) == "migration"}
        for d in sorted(dirs_a & dirs_b):
            add(d or ".", "high", "migration-race", "both add a new migration here: numbering/order will clash")
    if "dependency" in layers:
        for (n1, f1, n2, f2) in ((na, fa, nb, fb), (nb, fb, na, fa)):
            seen = set()
            for p1, x in f1.items():
                for full in x.touched:
                    name = full.split(".")[-1]
                    if len(name) < 4 or name.lower() in _COMMON or name in seen:
                        continue
                    users = sorted(p2 for p2, y in f2.items() if p2 != p1 and name in y.idents)
                    if users:
                        seen.add(name)
                        out.append(Finding(na, nb, p1, "medium", "dependent-edit",
                                           "%s changes %s, which %s's new code in %s uses" % (n1, name, n2, users[0])))
    return out


def scan(cwd, base=None, ignore_extra=(), only=None, disable=()):
    """Return (base_label, {branch: footprint}, findings)."""
    root = toplevel(cwd)
    base = base or default_branch(root)
    git(root, "rev-parse", "--verify", "--end-of-options", base + "^{commit}")
    ignore, critical = load_config(root)
    ignore += list(ignore_extra)
    layers = tuple(l for l in LAYERS if l not in disable)
    feet, skipped = {}, []
    for wt in worktrees(root):
        if wt.branch == base or wt.branch == base.split("/")[-1]:
            continue  # the base branch itself is not an agent
        if git(wt.path, "config", "--get-regexp", "^filter\\.", check=False):
            raise GitError("configured Git content filters are not supported by this report")
        try:
            mb = merge_base(wt.path, base)
        except GitError:
            skipped.append(wt.branch)
            continue
        label = wt.branch if wt.branch != "(detached)" else os.path.basename(wt.path)
        if label in feet:
            raise GitError("multiple worktrees have the same report label: " + label)
        feet[label] = (wt.path, footprint(wt.path, mb, ignore))
    names = sorted(feet)
    findings = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if only and only not in (a, b):
                continue
            findings += compare(a, feet[a][1], b, feet[b][1], critical, layers)
    findings.sort(key=lambda f: (-SEV[f.severity], f.path, f.a, f.b))
    return base, {k: v[1] for k, v in feet.items()}, findings, skipped


def matrix(names, findings):
    """{(a, b): worst severity} for every pair."""
    worst = {}
    for f in findings:
        k = (f.a, f.b)
        if SEV[f.severity] > SEV.get(worst.get(k), -1):
            worst[k] = f.severity
    return worst


def merge_order(feet, findings):
    """Suggest which worktree to merge first: fewest high/medium collisions with the others."""
    score = {n: [0, 0, len(f)] for n, f in feet.items()}
    for f in findings:
        for n in (f.a, f.b):
            if f.severity == "high":
                score[n][0] += 1
            elif f.severity == "medium":
                score[n][1] += 1
    return sorted(score, key=lambda n: (score[n][0], score[n][1], score[n][2], n)), score


def main():
    import argparse
    import json
    import sys
    p = argparse.ArgumentParser(description="Read-only Git worktree overlap report")
    p.add_argument("--repo", required=True, help="local repository directory")
    p.add_argument("--base", help="base ref; defaults to the repository's main branch")
    args = p.parse_args()
    try:
        base, feet, findings, skipped = scan(os.path.abspath(args.repo), args.base)
    except (OSError, GitError, ValueError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    order, _ = merge_order(feet, findings)
    print(json.dumps({"base": base, "worktrees": sorted(feet), "skipped": skipped,
                      "collision_count": len(findings), "collisions": [f._asdict() for f in findings[:100]],
                      "merge_order": order}))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
