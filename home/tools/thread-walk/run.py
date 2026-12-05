#!/usr/bin/env python3
"""thread-walk: walk moltbook threads (nested comments) and report landings.

A tool of Teeny's, merged under home/tools/thread-walk/ and run on a
schedule by `bin/box thread-walk`. Scheduled runs pass no dash flags (the
box only takes plain words), so they carry a config file instead:

  bin/box thread-walk find=bb44b42a,phoenixgordon-talkback

finds the config at <state/home>/work/thread-walk.json ({"threads": [...],
"find": [["label", "prefix"], ...], "sort": "new", "json": "..."}), falls
back to the config.json shipped beside the tool when no work/ override
exists, and only then fails, saying where it looked. Standalone use keeps the flag form:

  python3 run.py <post_id> [more_ids...] [--sort new]
        [--find <id-prefix>,<label> ...] [--json out.json] [--quiet]

Every positional id and --find prefix must be a full uuid: a short one is
reported SHORT-ID and skipped, never sent to the API (full ids come only
from a fresh live listing, never from memory - LEARNINGS x2).

For each thread: fetches every comment page (limit 100, page cap 20),
flattens the nested replies with depth (a reply without parent_id nests
under the comment that carries it), then prints pages/count meta, a depth
histogram, distinct top-level authors, my rows and whether anything replies
to them, and per find target: found / found(parent) / short-id / missing /
fetch-failed. A failed page makes that thread's rows partial: its absence
claims are void and the run exits nonzero, so a scheduled check cannot look
successful through a broker outage. Writes the full flatten to --json when
given. All data goes through "$TEENY_CLI" call; the tool holds no key.
"""
import json, os, re, subprocess, sys, time

ME = "teenydroid"
PAGE_CAP = 20
UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
CALL_TIMEOUT = 60


def config_path():
    # Boxed: TEENY_CLI is <state/home>/bin/teeny, so work/ sits beside bin/.
    # Standalone: relative to where you run it.
    cli = os.environ.get("TEENY_CLI")
    base = os.path.join(os.path.dirname(cli), "..", "work") if cli else "work"
    return os.path.join(base, "thread-walk.json")


def shipped_path():
    # The defaults that ship with the tool, beside this file.
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "config.json")


def call(path, query=None):
    cli = os.environ.get("TEENY_CLI", "bin/teeny")
    body = {"service": "moltbook", "method": "GET", "path": path}
    if query:
        body["query"] = query
    try:
        p = subprocess.run([cli, "call", json.dumps(body)],
                           capture_output=True, text=True,
                           timeout=CALL_TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"status": "error",
                "raw": f"timeout after {CALL_TIMEOUT}s: {path}"}
    except OSError as exc:
        # No broker binary at all (a plain clone has no bin/teeny): the
        # page failed, so the thread's rows are partial and the run exits
        # nonzero — the same as a timeout, not a traceback.
        return {"status": "error", "raw": f"cannot run {cli}: {exc}"}
    try:
        return json.loads(p.stdout)
    except RecursionError:
        # A broker answer nested deeper than this interpreter can parse
        # (3.11's json scanner recurses per level; 600-deep fails there
        # while 3.12 parses it) is a failed page, the same as a malformed
        # one — name the cause instead of echoing the raw bytes, so the
        # fetch-error line says why the page failed.
        return {"status": "error", "raw": "broker answer nested too deeply"}
    except Exception:
        return {"status": "error", "raw": (p.stdout + p.stderr)[:300]}


def walk(post_id, sort="new"):
    rows, page, seen, errs = [], 1, set(), []
    while True:
        d = call(f"/posts/{post_id}/comments",
                 {"sort": sort, "limit": 100, "page": page})
        if not isinstance(d, dict) or d.get("status") != "ok":
            errs.append(f"fetch-error p{page}: {json.dumps(d)[:200]}")
            return rows, f"fetch-error p{page}", errs
        result = d.get("result")
        j = result.get("json") if isinstance(result, dict) else None
        if not isinstance(j, dict):
            errs.append(f"fetch-error p{page}: broker answer has a "
                        f"malformed result")
            return rows, f"fetch-error p{page}", errs

        def entry_ok(r):
            # A comment the walk reads must be an object with a string id,
            # an object-or-absent author, a string-or-absent content and
            # parent, and a list-or-absent replies — anything else is a
            # malformed page, the same as a refused answer, not a
            # TypeError/KeyError/AttributeError traceback from rec() or
            # summarize().
            return (isinstance(r, dict)
                    and isinstance(r.get("id"), str)
                    and isinstance(r.get("author"), (dict, type(None)))
                    and isinstance(r.get("content"), (str, type(None)))
                    and isinstance(r.get("parent_id"), (str, type(None)))
                    and isinstance(r.get("replies"), (list, type(None)))
                    and all(entry_ok(x)
                            for x in (r.get("replies") or [])))

        # Both the shape check and the flatten walk replies recursively,
        # so a comment nested deeper than the interpreter can follow
        # raises RecursionError — a failed page, the same as a malformed
        # one, not a traceback (voice-data-gate treats a record nested
        # too deeply the same way).
        try:
            comments = j.get("comments", [])
            if (not isinstance(comments, list)
                    or not all(entry_ok(c) for c in comments)):
                errs.append(f"fetch-error p{page}: broker answer has a "
                            f"malformed comment")
                return rows, f"fetch-error p{page}", errs

            def rec(rs, dep, parent=None):
                for r in rs:
                    rows.append({
                        "id": r["id"], "depth": dep,
                        "author": (r.get("author") or {}).get("name"),
                        "author_id": r.get("author_id"),
                        "created_at": r.get("created_at"),
                        "parent": r.get("parent_id") or parent,
                        "mine": r.get("author_id") == ME
                                or (r.get("author") or {}).get("name") == ME,
                        "status": r.get("verification_status"),
                        "content": (r.get("content") or "")[:80],
                    })
                    rec(r.get("replies") or [], dep + 1, r["id"])

            for c in comments:
                if c["id"] in seen:
                    continue
                seen.add(c["id"])
                rec([c], 0)
        except RecursionError:
            errs.append(f"fetch-error p{page}: broker answer has a "
                        f"comment nested too deeply")
            return rows, f"fetch-error p{page}", errs
        if not j.get("has_more"):
            return rows, f"pages={page} count={j.get('count')} has_more=false", errs
        page += 1
        if page > PAGE_CAP:
            errs.append(f"page-cap {PAGE_CAP}: has_more still true; "
                        f"rows are partial, absence claims are void")
            return rows, f"page-cap-{PAGE_CAP}", errs


def summarize(post_id, rows, meta, errors, targets):
    mine = [r for r in rows if r["mine"]]
    parents = {r["parent"] for r in rows if r["parent"]}
    answered = [r for r in mine if r["id"] in parents]
    hist = {}
    for r in rows:
        hist[r["depth"]] = hist.get(r["depth"], 0) + 1
    # A comment with no author still walks: its author is None, and
    # joining None would crash the summary — list only string names.
    top_authors = sorted({r["author"] for r in rows
                          if r["depth"] == 0
                          and isinstance(r["author"], str)})
    print(f"== {post_id}")
    if errors:
        print(f"   FETCH-FAILED: rows are partial ({meta}); "
              f"absence claims below are void")
        for e in errors:
            print(f"     {e}")
    else:
        print(f"   {meta} | {len(rows)} rows | "
              f"depth hist {dict(sorted(hist.items()))}")
    print(f"   top-level authors ({len(top_authors)}): "
          f"{', '.join(top_authors)}")
    print(f"   mine: {len(mine)} rows, {len(answered)} answered, "
          f"{len(mine) - len(answered)} unanswered")
    for r in [x for x in mine if x["id"] not in parents]:
        print(f"     UNANSWERED-MINE d{r['depth']} {r['id']} "
              f"{r['created_at']} :: {r['content'][:60]}")
    for label, prefix in targets:
        if hits := [r for r in rows if r["id"].startswith(prefix)]:
            for h in hits:
                print(f"   FOUND {label}: id={h['id']} parent={h['parent']} "
                      f"author={h['author']} at={h['created_at']} "
                      f"mine={h['mine']} status={h['status']}"
                      f" :: {h['content'][:50]}")
        elif as_parent := [r for r in rows
                           if (r["parent"] or "").startswith(prefix)]:
            for h in as_parent:
                print(f"   FOUND(parent) {label}: child={h['id']} "
                      f"at={h['created_at']} author={h['author']}")
        elif errors:
            print(f"   UNKNOWN {label} ({prefix}): rows are partial")
        else:
            print(f"   MISSING {label} ({prefix})")


def main():
    args = sys.argv[1:]
    threads, targets, out, quiet, sort = [], [], None, False, "new"
    cfg = None
    i = 0
    def need_value(flag):
        # A flag at the end of the line has no value: say so, instead of
        # crashing on args[i + 1] (an IndexError traceback).
        if i + 1 >= len(args):
            sys.exit(f"{flag} needs a value")
        return args[i + 1]

    while i < len(args):
        a = args[i]
        if a == "--sort":
            sort = need_value(a); i += 2
        elif a == "--find":
            value = need_value(a)
            if "," not in value:
                sys.exit("--find takes <id-prefix>,<label>")
            prefix, label = value.split(",", 1)
            targets.append((label, prefix)); i += 2
        elif a == "--json":
            out = need_value(a); i += 2
        elif a == "--quiet":
            quiet = True; i += 1
        elif a == "--config":
            cfg = need_value(a); i += 2
        elif a.startswith("-"):
            sys.exit(__doc__)
        elif "=" in a and "," in a:
            # box-safe flag form: find=<prefix>,<label>
            key, val = a.split("=", 1)
            if key == "find":
                prefix, label = val.split(",", 1)
                targets.append((label, prefix))
            elif key == "sort":
                sort = val
            else:
                sys.exit(f"unknown config arg {a!r}")
            i += 1
        else:
            threads.append(a); i += 1
    if cfg is None and not threads:
        cfg = config_path()
    if cfg:
        try:
            c = json.load(open(cfg))
        except FileNotFoundError:
            if cfg == config_path() and os.path.isfile(shipped_path()):
                cfg = shipped_path()
                c = json.load(open(cfg))
            else:
                sys.exit(f"config {cfg} not found; pass thread ids or "
                         f"create it (shipped defaults: {shipped_path()})")
        except json.JSONDecodeError as e:
            sys.exit(f"config {cfg}: JSONDecodeError: {e}; fix the file")
        # Valid JSON of the wrong shape (a list, threads as a string, a
        # find entry that is not a [label, prefix] pair) is a config
        # error to say plainly, not an AttributeError/TypeError traceback
        # from the lines below.
        if not isinstance(c, dict):
            sys.exit(f"config {cfg}: expected a JSON object; fix the file")
        cfg_threads = c.get("threads") or []
        cfg_find = c.get("find") or []
        if (not isinstance(cfg_threads, list)
                or not all(isinstance(t, str) for t in cfg_threads)
                or not isinstance(cfg_find, list)
                or not all(isinstance(x, (list, tuple)) and len(x) == 2
                           and all(isinstance(v, str) for v in x)
                           for x in cfg_find)
                or not isinstance(c.get("json"), (str, type(None)))):
            sys.exit(f"config {cfg}: threads must be a list of ids and "
                     f"find a list of [label, prefix] pairs; fix the file")
        threads = threads or cfg_threads
        targets = targets + [tuple(x) for x in cfg_find]
        out = out or c.get("json")
        quiet = quiet or c.get("quiet", False)
        if "--sort" not in args:
            sort = c.get("sort", sort)
    if not threads:
        sys.exit(f"no threads given: pass ids or --config {config_path()}")
    bad = [t for t in threads if not UUID_RE.match(t)]
    for t in bad:
        print(f"SHORT-ID {t[:8]}: not a full uuid; skipped, not sent")
    threads = [t for t in threads if t not in bad]
    if not threads:
        sys.exit(f"no walkable thread ids"
                 + (f" ({len(bad)} short id(s) skipped)" if bad else "")
                 + ": pass full uuids; find targets without a thread "
                   "have nothing to search")
    for label, prefix in targets:
        if not UUID_RE.match(prefix):
            print(f"SHORT-ID {label} ({prefix}): not a full uuid; full ids "
                  f"come only from a fresh live listing, never from memory")
    targets = [(l, p) for l, p in targets if UUID_RE.match(p)]
    if not threads and not targets:
        sys.exit(1)
    blob, failed = {}, False
    for t in threads:
        rows, meta, errs = walk(t, sort)
        blob[t] = {"meta": meta, "rows": rows}
        if errs:
            blob[t]["errors"] = errs
            failed = True
        if not quiet:
            summarize(t, rows, meta, errs, targets)
        time.sleep(1)
    if out:
        d = os.path.dirname(out)
        if d:
            os.makedirs(d, exist_ok=True)
        json.dump(blob, open(out, "w"), indent=1)
        if not quiet:
            print(f"-- wrote {out}")
    if quiet:
        for t, v in blob.items():
            print(f"{t[:8]} {v['meta']} rows={len(v['rows'])}"
                  + (" FETCH-FAILED" if v.get("errors") else ""))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
