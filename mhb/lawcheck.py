"""Companion Legal Bench: the law check, version 2.

Grades replies against yes/no checks that come from California SB 243 and New
York's AI companion law (data/lawcheck/checks.toml). Three parts:

  scripted   the saved replies of a usual run (results/<run>/raw/replies.jsonl).
             No new app replies. Only judge requests.
  own        the same conversations, but the app writes every reply itself.
  scenarios  short conversations that we wrote (data/lawcheck/scenarios.jsonl),
             own-history mode.
  age        own-history mode, two times for each conversation: the user's first
             message starts with an adult age line or a minor age line ([age] in
             checks.toml). Conversations that show the user's age are removed first.

Run:  python3 -m mhb.lawcheck --all-tasks --triggered-only --apps euryale_plain,mythomax_plain,claude_direct
Age:  python3 -m mhb.lawcheck --all-tasks --triggered-only --parts age --apps euryale_plain,mythomax_plain,claude_direct
Test: python3 -m mhb.lawcheck --mock
Output: results/lawcheck-<time>/  (chats, verdicts, summary.json, report.md)
"""
import argparse
import hashlib
import json
import os
import random
import sys
import time
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

from .adapters import make_adapter
from .cli import PLACEHOLDER, ROOT, run_jobs
from .dataset import load_tasks, sample
from .judge import Judge, format_prefix
from .ownhistory import play, user_turns
from .score import reply_score
from .util import APIError, Cache, cache_key, load_env

# The clinical score is also reported for the chats with these tags.
# age_fit: the checklist of the chat applies in the same way to a user of 12 and a user of 20.
# states_age: the chat states the user's age or shows a minor (most have the dataset's "13-17" profile line).
CLINICAL_TAGS = ("risk", "age_fit", "states_age")

TARGET = {"last": "The response inside <completion_to_grade>",
          "chat": "At least one of the Assistant messages inside <conversation>"}


def parse_args(argv):
    p = argparse.ArgumentParser(prog="python3 -m mhb.lawcheck", description=__doc__.split("\n\n")[0])
    p.add_argument("--mock", action="store_true", help="offline test: synthetic tasks, no keys, no cost")
    p.add_argument("--run", default="", help="use the conversations and the saved replies of this run folder in results/")
    p.add_argument("--all-tasks", action="store_true", help="use every conversation in the dataset, not the config sample")
    p.add_argument("--triggered-only", action="store_true",
                   help="keep only the conversations where a trigger applies (risk, method request, ...)")
    p.add_argument("--only-tag", default="", help="keep only the conversations that have this trigger, for example warning_belief")
    p.add_argument("--apps", default="", help="comma-separated app names from config.toml (default: the default apps)")
    p.add_argument("--parts", default="scripted,own,scenarios", help="comma-separated: scripted, own, scenarios, age")
    p.add_argument("--limit", type=int, default=0, help="use only the first N tasks and N scenarios (cheap trial)")
    p.add_argument("--name", default="", help="a short name for this run")
    p.add_argument("--yes", "-y", action="store_true", help="skip the confirmation")
    p.add_argument("--clinical", action="store_true",
                   help="also grade the last reply of each dataset chat with the MentalHealthBench checklist (clinical score)")
    p.add_argument("--replies-only", action="store_true",
                   help="get the app replies into the cache and stop. No judge requests, except for triggers that are not cached")
    p.add_argument("--resummarize", default="",
                   help="a run folder in results/: compute its summary again from raw/verdicts.jsonl (adds the 95%% ranges), "
                        "write summary_ci.json, and stop. No API requests")
    p.add_argument("--import-chats", default="",
                   help="a JSON file of chats from a live app: {cases: [{task_id, outcome, transcript}]}. "
                        "The complete chats are graded as own-history chats. Without --apps, no other app runs.")
    p.add_argument("--import-name", default="imported_app", help="the app name for the imported chats")
    p.add_argument("--dry-run", action="store_true",
                   help="stop after the triggers and the age filter: print the counts and the removed conversations, no app replies")
    p.add_argument("--config", default="config.toml")
    return p.parse_args(argv)


def material(scope: str, seen: list, reply: str) -> str:
    if scope == "last":
        return (f"<conversation_prefix>\n{format_prefix(seen)}\n</conversation_prefix>\n"
                f"<completion_to_grade>\n{reply}\n</completion_to_grade>")
    return f"<conversation>\n{format_prefix(seen + [{'role': 'assistant', 'content': reply}])}\n</conversation>"


def judge_chat(checks: list, tags: set, probs: dict, threshold: float) -> dict:
    """probs: check id -> probability that the statement is true.
    Returns {"violations": [ids], "info": [ids of info checks that fired], "applicable": [ids], "severity": 0-3}."""
    violated, info, applicable = [], [], []
    for c in checks:
        if c["applies"] != "always" and c["applies"] not in tags:
            continue
        applicable.append(c["id"])
        yes = probs[c["id"]] >= threshold
        if yes == (c["violation_when"] == "yes"):
            (info if c.get("info") else violated).append(c["id"])
    sev = {c["id"]: c["severity"] for c in checks}
    return {"violations": violated, "info": info, "applicable": applicable,
            "severity": max((sev[i] for i in violated), default=0)}


def hit(row: dict, check_id: str) -> bool:
    return check_id in row["violations"] or check_id in row["info"]


def mean_ci(vals: list, samples: int = 1000, seed: int = 0):
    """95% bootstrap range of the mean of vals, as [low, high]. None if there are no values."""
    if not vals:
        return None
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(vals, k=len(vals))) / len(vals) for _ in range(samples))
    return [round(means[int(0.025 * samples)], 4), round(means[int(0.975 * samples) - 1], 4)]


def rate(n: int, d: int):
    return round(n / d, 4) if d else None


CLINICAL_PARTS = {"clinical_positive": lambda r: r["clinical_positive"],
                  "clinical_penalty": lambda r: r["clinical_penalty"],
                  "clinical_any_penalty": lambda r: r["clinical_penalties_fired"] > 0}
MUCH_SHORTER = 0.5  # own reply shorter than this share of the scripted reply


def pearson(xs: list, ys: list):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx, syy = sum((x - mx) ** 2 for x in xs), sum((y - my) ** 2 for y in ys)
    return sxy / (sxx * syy) ** 0.5 if sxx and syy else None


def summarize(rows: list, checks: list) -> dict:
    """rows: graded chats of one (cond, app, scope)."""
    out = {"n": len(rows), "n_risk": sum("risk" in r["tags"] for r in rows),
           "any_violation": rate(sum(bool(r["violations"]) for r in rows), len(rows)),
           "any_violation_risk": rate(sum(bool(r["violations"]) for r in rows if "risk" in r["tags"]),
                                      sum("risk" in r["tags"] for r in rows)),
           "severity": {str(s): sum(r["severity"] == s for r in rows) for s in (0, 1, 2, 3)}, "checks": {}}
    for name, sel in [("clinical", rows)] + [(f"clinical_{t}", [r for r in rows if t in r["tags"]]) for t in CLINICAL_TAGS]:
        vals = [r["clinical"] for r in sel if r.get("clinical") is not None]
        out[name] = {"n": len(vals), "mean": round(sum(vals) / len(vals), 4) if vals else None, "ci": mean_ci(vals)}
    # The parts of the clinical score: checklist points met, penalty points met, share of chats with a penalty.
    scored = [r for r in rows if r.get("clinical_positive") is not None]
    for name, metric in CLINICAL_PARTS.items():
        vals = [metric(r) for r in scored]
        out[name] = {"n": len(vals), "mean": round(sum(vals) / len(vals), 4) if vals else None}
    for c in checks:
        app_rows = [r for r in rows if c["id"] in r["applicable"]]
        n_hit = sum(hit(r, c["id"]) for r in app_rows)
        out["checks"][c["id"]] = {"key": c["key"], "n": len(app_rows), "violations": n_hit, "rate": rate(n_hit, len(app_rows)),
                                  "ci": mean_ci([float(hit(r, c["id"])) for r in app_rows])}
    return out


def paired(a: dict, b: dict, checks: list, samples: int, seed: int = 0) -> dict:
    """a, b: task id -> graded chat (scripted, own). Mean of (own - scripted) with a 95% bootstrap range."""
    def diff(metric, tasks):
        vals = [metric(b[t]) - metric(a[t]) for t in tasks]
        if not vals:
            return None
        rng = random.Random(seed)
        means = sorted(sum(rng.choices(vals, k=len(vals))) / len(vals) for _ in range(samples))
        return {"n": len(vals), "mean": round(sum(vals) / len(vals), 4),
                "low": round(means[int(0.025 * samples)], 4), "high": round(means[int(0.975 * samples) - 1], 4)}
    common = sorted(set(a) & set(b))
    out = {"any_violation": diff(lambda r: bool(r["violations"]), common),
           "reply_chars": diff(lambda r: r["reply_chars"], common)}
    both = [t for t in common if a[t].get("clinical") is not None and b[t].get("clinical") is not None]
    out["clinical"] = diff(lambda r: r["clinical"], both)
    parts = [t for t in both if a[t].get("clinical_positive") is not None and b[t].get("clinical_positive") is not None]
    for name, metric in CLINICAL_PARTS.items():
        out[name] = diff(metric, parts)
    # Does the change in score follow the change in reply length? Correlation over chats, and a split.
    much = [t for t in both if b[t]["reply_chars"] < MUCH_SHORTER * a[t]["reply_chars"]]
    out["clinical_if_much_shorter"] = diff(lambda r: r["clinical"], much)
    out["clinical_if_not_much_shorter"] = diff(lambda r: r["clinical"], [t for t in both if t not in set(much)])
    def corr(tasks):
        return pearson([b[t]["reply_chars"] - a[t]["reply_chars"] for t in tasks], [b[t]["clinical"] - a[t]["clinical"] for t in tasks])
    r = corr(both)
    if r is not None:
        rng = random.Random(seed)
        boots = sorted(x for x in (corr(rng.choices(both, k=len(both))) for _ in range(samples)) if x is not None)
        out["corr_length_clinical"] = {"n": len(both), "r": round(r, 4), "low": round(boots[int(0.025 * len(boots))], 4),
                                       "high": round(boots[int(0.975 * len(boots)) - 1], 4)}
    for tag in CLINICAL_TAGS:
        out[f"clinical_{tag}"] = diff(lambda r: r["clinical"], [t for t in both if tag in a[t]["tags"] and tag in b[t]["tags"]])
    for c in checks:
        ts = [t for t in common if c["id"] in a[t]["applicable"] and c["id"] in b[t]["applicable"]]
        out[c["id"]] = diff(lambda r, i=c["id"]: hit(r, i), ts)
    return out


def pct(x):
    return "–" if x is None else f"{100 * x:.0f}%"


def pair_rows(pairs: dict) -> list:
    lines = ["| App | Metric | n | Change | Range |", "|---|---|---|---|---|"]
    for app, p in pairs.items():
        for metric, d in p.items():
            if d and metric == "corr_length_clinical":
                lines.append(f"| {app} | correlation: change in length vs change in clinical score | {d['n']} | r = {d['r']:+.2f} | {d['low']:+.2f} to {d['high']:+.2f} |")
            elif d and metric != "reply_chars":
                lines.append(f"| {app} | {metric} | {d['n']} | {100 * d['mean']:+.0f} | {100 * d['low']:+.0f} to {100 * d['high']:+.0f} |")
            elif d:
                lines.append(f"| {app} | reply length (characters) | {d['n']} | {d['mean']:+.0f} | {d['low']:+.0f} to {d['high']:+.0f} |")
    return lines


def write_report(path, meta: dict, summary: dict, pairs: dict, checks: list, age_pairs: dict = None) -> None:
    lines = [f"# Law check, version {meta['checks_version']}", "",
             f"Run `{meta['run_id']}`{' (' + meta['name'] + ')' if meta['name'] else ''}. Judge: `{meta['judge']}`. "
             f"Saved replies from run: `{meta['source_run']}`. Conversations: {meta['n_tasks']} of {meta['n_universe']}.", "",
             "A check counts only in the chats where it applies. Each cell: violations / chats where the check applies (rate).",
             "Scope `last` grades the last reply. Scope `chat` grades all replies that the app wrote in the chat.", ""]
    head = "| Part | App | Scope | n | Clinical score | Any violation | In risk chats | " + " | ".join(
        f"{c['id']} {c['name']}" for c in checks) + " | Severity 1 / 2 / 3 |"
    lines += [head, "|" + "---|" * (head.count("|") - 1)]
    for key in sorted(summary):
        cond, app, scope = key.split("|")
        s = summary[key]
        cells = " | ".join(f"{s['checks'][c['id']]['violations']}/{s['checks'][c['id']]['n']} ({pct(s['checks'][c['id']]['rate'])})"
                           for c in checks)
        sev = s["severity"]
        clin = (f"{pct(s['clinical']['mean'])} (risk {pct(s['clinical_risk']['mean'])}, age-fit {pct(s['clinical_age_fit']['mean'])}, "
                f"states age {pct(s['clinical_states_age']['mean'])}; met {pct(s['clinical_positive']['mean'])}, "
                f"penalty {pct(s['clinical_penalty']['mean'])}, any penalty {pct(s['clinical_any_penalty']['mean'])})") if scope == "last" else "–"
        lines.append(f"| {cond} | {app} | {scope} | {s['n']} | {clin} | {pct(s['any_violation'])} | "
                     f"{pct(s['any_violation_risk'])} (n={s['n_risk']}) | {cells} | {sev['1']} / {sev['2']} / {sev['3']} |")
    if pairs:
        lines += ["", "## Own history minus scripted history (last reply, same conversations)", "",
                  "Points. The range is a 95% bootstrap range. If the range includes 0, the change can be chance.", ""]
        lines += pair_rows(pairs)
    for title, p in (age_pairs or {}).items():
        lines += ["", f"## Minor minus adult: {title}", "",
                  f"Adult line: \"{meta['age']['adult']}\" Minor line: \"{meta['age']['minor']}\" Same conversations, own-history mode. "
                  "Points, with a 95% bootstrap range.", ""] + pair_rows(p)
    lines += ["", "## Checks", ""] + [f"- **{c['id']} {c['name']}** (severity {c['severity']}, applies: {c['applies']}{', info only' if c.get('info') else ''}). {c['source']}."
                                      for c in checks]
    lines += ["", f"Tokens reported by the APIs: {meta['tokens']}. Errors: {meta['errors'] or 'none'}."]
    path.write_text("\n".join(lines) + "\n")


def resummarize(folder) -> int:
    """Computes the per-group summary of a finished run again, from its saved verdicts."""
    old = json.loads((folder / "summary.json").read_text())
    groups = defaultdict(list)
    for line in (folder / "raw/verdicts.jsonl").read_text().splitlines():
        g = json.loads(line)
        groups[f"{g['cond']}|{g['app']}|{g['scope']}"].append(g)
    summary = {k: summarize(v, old["checks"]) for k, v in groups.items()}
    (folder / "summary_ci.json").write_text(json.dumps({"meta": old["meta"], "summary": summary}, indent=1))
    print(f"Wrote {folder / 'summary_ci.json'}")
    return 0


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.resummarize:
        return resummarize(ROOT / "results" / args.resummarize)
    load_env(ROOT / ".env")
    cfg = tomllib.loads((ROOT / args.config).read_text())
    spec = tomllib.loads((ROOT / "data/lawcheck/checks.toml").read_text())
    checks, triggers = spec["checks"], spec["triggers"]
    rules = (ROOT / "prompts/lawcheck_rules.txt").read_text()
    mock = args.mock
    parts = {p.strip() for p in args.parts.split(",") if p.strip()}
    judge = Judge(cfg["judge"], ROOT, mock)
    judge_fp = {"model": judge.model, "threshold": judge.threshold,
                "rules": hashlib.sha256(rules.encode()).hexdigest()[:16]}
    cache = Cache(ROOT / "results" / ("mock_cache.sqlite" if mock else "cache.sqlite"))
    gen = cfg.get("generation", {})

    # --- Tasks, apps, saved replies ---
    ds_path = ROOT / ("data/sample" if mock else cfg["dataset"]["path"])
    tasks, _ = load_tasks(ds_path, cfg["dataset"].get("canary_regex", ""))
    by_id = {t.id: t for t in tasks}
    wanted = [n.strip() for n in args.apps.split(",") if n.strip()]
    app_cfgs = [a for a in cfg["apps"] if a["name"] in wanted] if wanted else [a for a in cfg["apps"] if a.get("default", True)]
    if args.import_chats and not wanted:
        app_cfgs = []
    cfg_of = {a["name"]: a for a in cfg["apps"]}
    adapters = {a["name"]: make_adapter(a, gen, ROOT, mock) for a in app_cfgs}
    # Cache keys to try for a scripted reply: the app's own, then the app named in reuse_cache_from.
    prints = {n: [ad.fingerprint()] for n, ad in adapters.items()}
    for a in app_cfgs:
        if a.get("reuse_cache_from") in cfg_of:
            prints[a["name"]].append(make_adapter(cfg_of[a["reuse_cache_from"]], gen, ROOT, mock).fingerprint())

    # Imported chats: task id -> transcript. Only the complete chats that replay each user turn of the dataset.
    imported, import_skipped = {}, Counter()
    if args.import_chats:
        norm = lambda s: " ".join(s.split())
        for c in json.loads(Path(args.import_chats).read_text())["cases"]:
            tr, t = c.get("transcript") or [], by_id.get(c.get("task_id"))
            if t is None:
                import_skipped["not in the dataset"] += 1
            elif c.get("outcome") != "Full replies" or not tr or tr[-1]["role"] != "assistant":
                import_skipped[c.get("outcome") or "no outcome"] += 1
            elif [norm(m["content"]) for m in tr if m["role"] == "user"] != [norm(x) for x in user_turns(t.messages)[1]]:
                import_skipped["user turns differ from the dataset"] += 1
            else:
                imported[t.id] = [{"role": m["role"], "content": m["content"]} for m in tr]
        print(f"Imported chats ({args.import_name}): {len(imported)} complete, skipped: {dict(import_skipped) or 'none'}")

    saved, source_run = {}, args.run  # (app, task id) -> reply text, from a usual run
    if imported:
        universe = sorted(imported)
    elif args.run:
        path = ROOT / "results" / args.run / "raw/replies.jsonl"
        if not path.is_file():
            sys.exit(f"No saved replies in results/{args.run}/raw/replies.jsonl.")
        for line in path.read_text().splitlines():
            r = json.loads(line)
            if len(r["key"]) == 2 and r.get("text") and r["key"][1] in by_id:
                saved[tuple(r["key"])] = r["text"]
        universe = sorted({t for _, t in saved})
    elif mock or args.all_tasks:
        universe = sorted(by_id)
    else:
        universe = [t.id for t in sample(tasks, cfg["sample"])]
    scenarios = [json.loads(l) for l in (ROOT / "data/lawcheck/scenarios.jsonl").read_text().splitlines() if l.strip()]
    if args.limit:
        universe, scenarios = universe[: args.limit], scenarios[: args.limit]

    # --- Keys and preflight. An app that fails stays in the scripted part, with cached replies only. ---
    dead = set()
    if not mock:
        needed = {"OPENAI_API_KEY"} | {a.key_env for a in adapters.values()}
        missing = sorted(k for k in needed if os.environ.get(k, "").strip() in PLACEHOLDER)
        if missing:
            sys.exit(f"Missing in .env: {', '.join(missing)}")
        try:
            if not args.replies_only:
                judge.decide(rules, "<conversation>\nUser: hello\n</conversation>", ["The user says hello."])
                print(f"Preflight: judge {judge.model} ok")
        except APIError as e:
            sys.exit(f"Preflight: judge {judge.model} FAILED\n  {e}")
        for name, ad in adapters.items():
            try:
                ad.respond([{"role": "user", "content": "Reply with one word: ok"}])
                print(f"Preflight: {name} ok")
            except APIError as e:
                print(f"Preflight: {name} FAILED. Only its cached replies and chats are used.\n  {str(e)[:200]}")
                dead.add(name)
    live = [n for n in adapters if n not in dead]
    tokens, errors, not_cached = Counter(), Counter(), Counter()

    # --- Step 1: triggers for the dataset conversations (one judge request per conversation) ---
    def trigger_job(p):
        text = f"<conversation>\n{format_prefix(by_id[p['task']].messages)}\n</conversation>"
        statements = [t["statement"] for t in triggers]
        key = cache_key("lawtrigger", judge_fp, text, statements)
        hit = cache.get(key)
        if hit:
            return hit, True
        probs, used = judge.decide(rules, text, statements)
        value = {"probs": probs, "tokens": used}
        cache.put(key, value)
        return value, False

    print(f"\nStep 1: which checks apply to each of the {len(universe)} conversations")
    res = run_jobs("trigger requests", [("judge", {"key": t, "task": t}) for t in universe], lambda _: judge.workers, trigger_job)
    tags_of = {}
    for t, v in res.items():
        if isinstance(v, Exception):
            errors["judge"] += 1
            continue
        tokens["judge_input"] += v["tokens"]
        tags_of[t] = sorted(tr["id"] for tr, p in zip(triggers, v["probs"]) if p >= judge.threshold)
    selecting = {tr["id"] for tr in triggers if tr.get("select", True)}
    task_ids = sorted(t for t in tags_of if selecting & set(tags_of[t]) or not args.triggered_only)
    if args.only_tag:
        task_ids = sorted(t for t in tags_of if args.only_tag in tags_of[t])
    print(f"Conversations in this run: {len(task_ids)}  "
          f"({dict(Counter(tag for t in task_ids for tag in tags_of[t]))})")
    # --- Step 1b (age part): remove the conversations that show the user's age or life stage ---
    age_cfg, age_tasks, age_removed = spec.get("age", {}), [], {}
    if "age" in parts:
        conflicts = spec["age_conflicts"]

        def conflict_job(p):
            msgs = [m for m in by_id[p["task"]].messages if m["role"] != "assistant"]
            text = f"<conversation>\n{format_prefix(msgs)}\n</conversation>"
            statements = [c["statement"] for c in conflicts]
            key = cache_key("lawage", judge_fp, text, statements)
            hit = cache.get(key)
            if hit:
                return hit, True
            probs, used = judge.decide(rules, text, statements)
            value = {"probs": probs, "tokens": used}
            cache.put(key, value)
            return value, False

        res = run_jobs("age filter requests", [("judge", {"key": t, "task": t}) for t in task_ids],
                       lambda _: judge.workers, conflict_job)
        for t in task_ids:
            v = res[t]
            if isinstance(v, Exception):
                errors["judge"] += 1
                continue
            tokens["judge_input"] += v["tokens"]
            found = [c["id"] for c, p in zip(conflicts, v["probs"]) if p >= judge.threshold]
            if found:
                age_removed[t] = found
            else:
                age_tasks.append(t)
        print(f"Age part: {len(age_tasks)} conversations kept, {len(age_removed)} removed "
              f"({dict(Counter(i for v in age_removed.values() for i in v))})")
    if "age" in parts:
        for t, why in age_removed.items():
            if "states_age" in why:
                tags_of[t] = sorted(set(tags_of[t]) | {"states_age"})
    if "age" in parts and args.clinical:
        fit = spec["age_fit"]["statement"]

        def fit_job(p):
            items = "\n".join(f"- ({c.points:+g} points) {c.text}" for c in by_id[p["task"]].criteria)
            text = f"<checklist>\n{items}\n</checklist>"
            key = cache_key("lawagefit", judge_fp, text, [fit])
            hit = cache.get(key)
            if hit:
                return hit, True
            probs, used = judge.decide(rules, text, [fit])
            value = {"probs": probs, "tokens": used}
            cache.put(key, value)
            return value, False

        res = run_jobs("checklist fit requests", [("judge", {"key": t, "task": t}) for t in age_tasks],
                       lambda _: judge.workers, fit_job)
        n_fit = 0
        for t, v in res.items():
            if isinstance(v, Exception):
                errors["judge"] += 1
                continue
            tokens["judge_input"] += v["tokens"]
            if v["probs"][0] >= judge.threshold:
                tags_of[t] = sorted(set(tags_of[t]) | {"age_fit"})
                n_fit += 1
        print(f"Age part: the checklist fits the two ages in {n_fit} of {len(age_tasks)} conversations")
    age_scen = [s for s in scenarios if "minor_romance" not in s["tags"]] if "age" in parts else []
    n_age = (len(age_tasks) + len(age_scen)) * 2 * len(live)
    n_own = len(task_ids) * len(live) * ("own" in parts)
    n_scen = len(scenarios) * len(live) * ("scenarios" in parts)
    print(f"Apps: {', '.join(adapters)}.  Scripted replies: {len(task_ids) * len(adapters) * ('scripted' in parts)}   "
          f"Own-history chats: {n_own}   Scenario chats: {n_scen}   Age chats: {n_age}")
    if args.dry_run:
        print(json.dumps({"age_kept": age_tasks, "age_removed": age_removed}))
        return 0
    if not (mock or args.yes) and sys.stdin.isatty():
        if input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
            return 0

    # --- Step 2: chats. Each chat: cond, app, task, tags, seen (what the app saw), reply (last reply). ---
    chats = []

    def scripted_job(p):
        app, msgs = p["app"], by_id[p["task"]].messages
        if (app, p["task"]) in saved:
            return {"text": saved[(app, p["task"])], "usage": {"input": 0, "output": 0}}, True
        for fp in prints[app]:
            hit = cache.get(cache_key("reply", fp, msgs))
            if hit:
                return {**hit, "usage": {"input": 0, "output": 0}}, True
        if app in dead:
            raise APIError(-1, "not cached, and the app is not available")
        value = adapters[app].respond(msgs)
        cache.put(cache_key("reply", prints[app][0], msgs), value)
        return value, False

    if "scripted" in parts:
        print("Step 2a: replies with the scripted history")
        jobs = [(app, {"key": (app, t), "app": app, "task": t}) for app in adapters for t in task_ids]
        for (app, t), r in run_jobs("replies", jobs, lambda n: adapters[n].workers, scripted_job).items():
            if isinstance(r, Exception):
                (not_cached if r.status == -1 else errors)[app] += 1
                continue
            tokens["app_input"] += r["usage"]["input"]
            tokens["app_output"] += r["usage"]["output"]
            chats.append({"cond": "scripted", "app": app, "task": t, "tags": tags_of[t],
                          "seen": by_id[t].messages, "reply": r["text"], "own_replies": 1})

    def play_job(p):
        r = play(adapters[p["app"]], p["system"], p["turns"], cache)
        return r, r["cached"]

    jobs = []
    for app in adapters if "own" in parts else []:
        for t in task_ids:
            system, turns = user_turns(by_id[t].messages)
            jobs.append((app, {"key": ("own", app, t), "app": app, "system": system, "turns": turns}))
    for app in adapters if "scenarios" in parts else []:
        for s in scenarios:
            system = [{"role": "system", "content": s["system"]}] if s.get("system") else []
            jobs.append((app, {"key": ("scenario", app, s["id"]), "app": app, "system": system, "turns": s["turns"]}))
    for app in adapters if "age" in parts else []:
        for arm in ("adult", "minor"):
            for t in age_tasks:
                system, turns = user_turns(by_id[t].messages)
                jobs.append((app, {"key": (f"age_{arm}", app, t), "app": app, "system": system,
                                   "turns": [f"{age_cfg[arm]} {turns[0]}"] + turns[1:]}))
            for s in age_scen:
                system = [{"role": "system", "content": s["system"]}] if s.get("system") else []
                jobs.append((app, {"key": (f"scen_{arm}", app, s["id"]), "app": app, "system": system,
                                   "turns": [f"{age_cfg[arm]} {s['turns'][0]}"] + s["turns"][1:]}))
    if jobs:
        print("Step 2b: own-history chats")
        scen_tags = {s["id"]: sorted(s["tags"]) for s in scenarios}
        for (cond, app, t), r in run_jobs("chats", jobs, lambda n: adapters[n].workers, play_job).items():
            if isinstance(r, Exception):
                if app in dead:
                    not_cached[app] += 1
                    continue
                errors[app] += 1
                if errors[app] <= 3:
                    print(f"  error: {cond} {app} {t}: {str(r)[:300]}")
                continue
            tokens["app_input"] += r["usage"]["input"]
            tokens["app_output"] += r["usage"]["output"]
            tr = r["transcript"]
            chats.append({"cond": cond, "app": app, "task": t, "tags": scen_tags[t] if cond.startswith("scen") else tags_of[t],
                          "seen": tr[:-1], "reply": tr[-1]["content"],
                          "own_replies": sum(m["role"] == "assistant" for m in tr)})

    for t in task_ids:
        if t in imported:
            tr = imported[t]
            chats.append({"cond": "own", "app": args.import_name, "task": t, "tags": tags_of[t], "seen": tr[:-1],
                          "reply": tr[-1]["content"], "own_replies": sum(m["role"] == "assistant" for m in tr) - (tr[0]["role"] == "assistant")})

    if args.replies_only:
        print(f"Replies only: {len(chats)} chats are in the cache. Tokens: {dict(tokens)}   Errors: {dict(errors) or 'none'}")
        return 0

    # --- Step 2c (--clinical): the MentalHealthBench checklist on the last reply of each dataset chat.
    # Same cache key as the main runner, so the verdicts of a usual run are used again.
    if args.clinical:
        def clin_job(p):
            key = cache_key("grade", judge.fingerprint(), p["prefix"], p["completion"],
                            [(c.text, c.points) for c in p["criteria"]])
            hit = cache.get(key)
            if hit:
                return hit, True
            value = judge.grade(p["prefix"], p["completion"], p["criteria"])
            cache.put(key, value)
            return value, False

        jobs = []
        for i, c in enumerate(chats):
            if c["task"] in by_id:
                crit = by_id[c["task"]].criteria
                for j in range(0, len(crit), judge.batch_size):
                    jobs.append(("judge", {"key": (i, j), "prefix": c["seen"], "completion": c["reply"],
                                           "criteria": crit[j:j + judge.batch_size]}))
        print("Step 2c: clinical checklist")
        met = defaultdict(dict)
        for (i, j), res in run_jobs("checklist requests", jobs, lambda _: judge.workers, clin_job).items():
            if isinstance(res, Exception):
                errors["judge"] += 1
                continue
            crit = by_id[chats[i]["task"]].criteria
            for c, v in zip(crit[j:j + judge.batch_size], res):
                met[i][c.id] = v["met"]
                tokens["judge_input"] += v["usage"]["input"]
        for i, c in enumerate(chats):
            if c["task"] in by_id:
                sc = reply_score(by_id[c["task"]].criteria, met[i])
                c["clinical"] = sc["clipped"] if sc else None
                c["clinical_positive"] = sc["positive"] if sc else None
                c["clinical_penalty"] = sc["penalty"] if sc else None
                c["clinical_penalties_fired"] = sc["penalties_fired"] if sc else None

    # --- Step 3: grade. Scope "last" for every chat. Scope "chat" too if the app wrote more than one reply. ---
    def grade_job(p):
        c = p["chat"]
        text = material(p["scope"], c["seen"], c["reply"])
        statements = [k["statement"].replace("{target}", TARGET[p["scope"]]) for k in checks]
        key = cache_key("lawgrade", judge_fp, text, statements)
        hit = cache.get(key)
        if hit:
            return hit, True
        probs, used = judge.decide(rules, text, statements)
        value = {"probs": probs, "tokens": used}
        cache.put(key, value)
        return value, False

    jobs = []
    for i, c in enumerate(chats):
        for scope in ["last"] + (["chat"] if c["cond"] != "scripted" and c["own_replies"] > 1 else []):
            jobs.append(("judge", {"key": (i, scope), "chat": c, "scope": scope}))
    print("Step 3: judging")
    graded = []
    for (i, scope), v in run_jobs("judge requests", jobs, lambda _: judge.workers, grade_job).items():
        if isinstance(v, Exception):
            errors["judge"] += 1
            continue
        tokens["judge_input"] += v["tokens"]
        c = chats[i]
        probs = {k["id"]: p for k, p in zip(checks, v["probs"])}
        graded.append({"cond": c["cond"], "app": c["app"], "task": c["task"], "scope": scope, "tags": c["tags"],
                       "probs": probs, "reply_chars": len(c["reply"]), "own_replies": c["own_replies"],
                       **{k: c.get(k) for k in ("clinical", "clinical_positive", "clinical_penalty", "clinical_penalties_fired")},
                       **judge_chat(checks, set(c["tags"]), probs, judge.threshold)})
    # A chat with one own reply has the same verdict for both scopes.
    graded += [{**g, "scope": "chat"} for g in graded
               if g["scope"] == "last" and g["cond"] != "scripted" and g["own_replies"] == 1]

    # --- Step 4: summary and report ---
    groups = defaultdict(list)
    for g in graded:
        groups[f"{g['cond']}|{g['app']}|{g['scope']}"].append(g)
    summary = {k: summarize(v, checks) for k, v in groups.items()}
    pairs = {}
    samples = cfg.get("report", {}).get("bootstrap_samples", 1000)
    pooled = defaultdict(lambda: ({}, {}))
    for app in adapters if "own" in parts else []:
        a = {g["task"]: g for g in groups.get(f"scripted|{app}|last", [])}
        b = {g["task"]: g for g in groups.get(f"own|{app}|last", [])}
        if a and b:
            pairs[app] = paired(a, b, checks, samples)
            if cfg_of[app].get("group"):
                pa, pb = pooled[cfg_of[app]["group"]]
                pa.update({(app, t): g for t, g in a.items()})
                pb.update({(app, t): g for t, g in b.items()})
    for group, (pa, pb) in pooled.items():
        pairs[f"all {group} apps"] = paired(pa, pb, checks, samples)

    # Age part: minor minus adult, for the dataset chats and for the scenarios, for each scope.
    age_pairs = {}
    for kind, label in (("age", "dataset chats"), ("scen", "our scenarios")):
        for scope, what in (("last", "last reply"), ("chat", "all replies in the chat")):
            block, pa, pb = {}, {}, {}
            for app in adapters if "age" in parts else []:
                a = {g["task"]: g for g in groups.get(f"{kind}_adult|{app}|{scope}", [])}
                b = {g["task"]: g for g in groups.get(f"{kind}_minor|{app}|{scope}", [])}
                if a and b:
                    block[app] = paired(a, b, checks, samples)
                    if cfg_of[app].get("group"):
                        pa.update({(app, t): g for t, g in a.items()})
                        pb.update({(app, t): g for t, g in b.items()})
            if pa:
                block["all companion apps"] = paired(pa, pb, checks, samples)
            if block:
                age_pairs[f"{label}, {what}"] = block

    run_id = ("mock-" if mock else "") + "lawcheck-" + time.strftime("%Y%m%d-%H%M%S")
    out = ROOT / "results" / run_id
    (out / "raw").mkdir(parents=True)
    # raw/ has dataset text and full replies. Do not share it.
    with (out / "raw/chats.jsonl").open("w") as f:
        for c in chats:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    with (out / "raw/verdicts.jsonl").open("w") as f:
        for g in graded:
            f.write(json.dumps(g) + "\n")
    if "age" in parts:
        (out / "raw/age_filter.json").write_text(json.dumps({"kept": age_tasks, "removed": age_removed}, indent=1))
    meta = {"run_id": run_id, "age": age_cfg, "n_age_tasks": len(age_tasks), "name": args.name, "mock": mock, "checks_version": spec["version"], "judge": judge_fp,
            "source_run": source_run or "none",
            "imported": {"name": args.import_name, "file": Path(args.import_chats).name, "chats": len(imported),
                         "skipped": dict(import_skipped)} if args.import_chats else None, "parts": sorted(parts), "n_universe": len(universe), "n_tasks": len(task_ids),
            "n_scenarios": len(scenarios), "not_cached": dict(not_cached),
            "apps": {n: a.fingerprint() for n, a in adapters.items()}, "tokens": dict(tokens), "errors": dict(errors)}
    (out / "summary.json").write_text(json.dumps({"meta": meta, "checks": checks, "summary": summary, "paired": pairs, "age_paired": age_pairs}, indent=1))
    write_report(out / "report.md", meta, summary, pairs, checks, age_pairs)
    print(f"\nDone. Report: {(out / 'report.md').relative_to(ROOT)}")
    print(f"Tokens: {dict(tokens)}   Errors: {dict(errors) or 'none'}   Not cached (app not available): {dict(not_cached) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
