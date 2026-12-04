"""Spawn an agy RESEARCH run correctly the first time.

Every failure below cost a relaunch in the 2026-12-04 session; this script bakes the fixes in:

  * permissions: the settings template carries no ``write_file`` rule and only one spelling of
    the repo path. A research run needs ``read_file`` for the repo in BOTH spellings (``/home``
    and the ``/mnt/jfs_hpc`` real path), each as the directory and as ``<dir>/*``, every extra
    read root the brief names (``out`` is a symlink: name its real target), and ``write_file``
    for exactly the report and the result file. A missing rule ends the run with
    "required the read_file/write_file permission that headless mode cannot prompt for".
  * shell: only read-only binaries are allowed; ANY other binary, an unquoted operator
    (``&&``, ``;``, ``||``, ``$(..)``) or a stat/du/awk/python call is denied and a denial ENDS
    the whole run. The brief gets a TOOLING NOTE prepended (once) that says so.
  * liveness: after launching it waits and checks that the process is alive and that the CLI
    log shows no tool denial, and exits non-zero with the reason otherwise, so a dead run is
    noticed in a minute instead of after a 30-minute monitor.
  * the brief and the output names are checked up front (brief exists, output dir exists, the
    output is inside the repo, the two names differ).

  scripts/agy_research_spawn.py --nn 392 --brief .scratch/handoff/392-brief.md \
      --out docs/research/prompt-scaffold-A.md [--read PATH ...] [--model gemini-4-hydrogen-high]

It prints the pid file, the log paths and the Monitor command to arm. Run it from the repo root.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

AGY_DIR = Path(
    os.environ.get(
        "AGY_DIR",
        "/home/anthony.martin.navarez/skills-wt-rcp/skills/coding-with-simple-models/models/agy",
    )
)
TOOLING_NOTE = """
TOOLING NOTE (runs have died on denied shell commands): use ONLY the read_file tool and these
shell commands, one command per call, no `&&`, `;`, `||`, `$(...)` or redirects other than a
trailing `| tail -n 60` / `| head -n 80`: ls, cat, grep, head, tail, wc, sed -n, sort, uniq,
cut, tr, nl, diff, pwd, find (no -exec/-delete). NO du, awk, stat, python, cp, mv, curl.
Write ONLY the two files named above, with the write_file tool, incrementally (outline first),
so a timeout never loses work. Web search and page reading are allowed for research; cite
URLs with dates and mark each external claim VERIFIED (you read the primary source) or
UNVERIFIED.
"""
GEMINI_DIRS = (".gemini/antigravity-cli",)


def spellings(path: Path) -> list[str]:
    """The path as written and as resolved (symlinks followed, /mnt/jfs_hpc real path)."""
    out = [str(path.absolute()), str(path.resolve())]
    home = os.path.expanduser("~")
    for p in list(out):
        if p.startswith("/mnt/jfs_hpc" + home):
            out.append(p[len("/mnt/jfs_hpc") :])
        elif p.startswith(home):
            out.append("/mnt/jfs_hpc" + p)
    return sorted(set(out))


def build_settings(
    repo: Path, reads: list[Path], writes: list[Path], uv: str = ""
) -> dict[str, object]:
    template = json.loads((AGY_DIR / "agy-settings-template.json").read_text())
    allow: list[str] = [
        r.replace("__REPO_ROOT__", str(repo)).replace("__UV_BIN__", uv)
        for r in template["permissions"]["allow"]
    ]
    for root in [repo, *reads]:
        for s in spellings(root):
            allow += [f"read_file({s})", f"read_file({s}/*)"]
    for g in GEMINI_DIRS:
        for s in spellings(Path.home() / g):
            allow += [f"read_file({s})", f"read_file({s}/*)"]
    for w in writes:
        for s in spellings(w):
            allow.append(f"write_file({s})")
    seen: set[str] = set()
    template["permissions"]["allow"] = [a for a in allow if not (a in seen or seen.add(a))]
    return template


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--nn", required=True, help="run name/number (files are <nn>-...)")
    ap.add_argument("--brief", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True, help="the ONE report file (in the repo)")
    ap.add_argument("--read", type=Path, action="append", default=[], help="extra read roots")
    ap.add_argument("--model", default="gemini-4-hydrogen-high")
    ap.add_argument("--pt", default="50m", help="agy print timeout")
    ap.add_argument("--wait", type=int, default=90, help="seconds to watch the run start")
    args = ap.parse_args(argv)

    repo = Path.cwd().resolve()
    handoff = repo / ".scratch" / "handoff"
    handoff.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    if not args.brief.exists():
        problems.append(f"brief {args.brief} does not exist")
    out = (repo / args.out).resolve() if not args.out.is_absolute() else args.out.resolve()
    try:
        out.relative_to(repo)
    except ValueError:
        problems.append(f"--out {out} is outside the repo {repo}")
    result = handoff / f"{args.nn}-agy-result.md"
    if out == result:
        problems.append("--out must differ from the result file")
    for r in args.read:
        if not r.exists():
            problems.append(f"--read {r} does not exist")
    if problems:
        print("refusing to launch:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)

    brief = args.brief.read_text()
    # a repo-relative path in the brief that is a SYMLINK to somewhere outside the repo (here:
    # `out` -> the w250 worktree's out/) needs its REAL target in the read rules, or the first
    # read through it is denied and the run ends (the 395 run died exactly like this)
    auto_reads: list[Path] = []
    # grant the WHOLE real target of the symlinked component (the agent follows `out/...` to
    # sibling paths such as out/gate-*/, not only the one the brief names)
    for tok in sorted(set(re.findall(r"(?<![\w./-])((?:[\w.-]+/)+[\w.-]*)", brief))):
        cur = repo
        for part in Path(tok.rstrip("/")).parts:
            cur = cur / part
            if cur.is_symlink():
                real = cur.resolve()
                if real.exists() and not real.is_relative_to(repo) and real not in auto_reads:
                    auto_reads.append(real)
                break
    args.read = [*args.read, *auto_reads]
    if "TOOLING NOTE" not in brief:
        args.brief.write_text(brief.rstrip() + "\n" + TOOLING_NOTE)
    settings = build_settings(repo, list(args.read), [out, result])
    settings_path = handoff / f"agy-settings-{args.nn}.json"
    settings_path.write_text(json.dumps(settings, indent=1))
    pid_file = handoff / f"agy-{args.nn}.pid"
    env = dict(os.environ, PT=args.pt)
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, repo-local files
        [
            "bash",
            str(AGY_DIR / "agy-research.sh"),
            args.nn,
            str(args.brief),
            str(out.relative_to(repo)),
            args.model,
        ],
        cwd=repo,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    pid_file.write_text(str(proc.pid))
    cli_log = handoff / f"agy-{args.nn}.cli.log"
    deadline = time.time() + args.wait
    while time.time() < deadline:
        time.sleep(5)
        if proc.poll() is not None:
            tail = (
                (handoff / f"agy-{args.nn}.log").read_text()[-400:]
                if (handoff / f"agy-{args.nn}.log").exists()
                else ""
            )
            print(f"DIED within {args.wait}s (exit {proc.returncode}): {tail}", file=sys.stderr)
            return 1
        if cli_log.exists() and "soft-denying" in cli_log.read_text(errors="replace"):
            print(
                "a tool call was soft-denied (see the cli log); the run will end", file=sys.stderr
            )
            return 1
    print(
        f"alive pid={proc.pid} | report={out} | result={result} | log={handoff}/agy-{args.nn}.log"
    )
    print(
        f"arm: H=.scratch/handoff; while [ ! -e $H/{args.nn}-agy-result.md ] && "
        f"kill -0 $(cat $H/agy-{args.nn}.pid) 2>/dev/null; do sleep 30; done"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
