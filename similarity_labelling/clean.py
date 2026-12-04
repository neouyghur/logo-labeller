"""Gallery false-negative cleaning: one grid page per query (2026-12-04), behind the team passcode.

/clean/          every query with this labeller's state and how many labellers finished it; per-labeller progress
/clean/next      the first query this labeller has not finished
/clean/<query>   the query, a strip of its known matches (a few real and synthetic positives) and its candidate
                 gallery images, best rank first. A tile that matches the query is marked keep (it becomes a
                 positive of the query) or remove (it goes to gallery_removed.txt): click = keep, again = remove,
                 again = clear. Right-click: no (not similar; only steers the ranking). Marks save as they are
                 made; "Done" finishes the page, and every tile left unmarked then counts as no (stays in the
                 gallery).

Feedback ranking (2026-12-04), when the page's DINOv3 similarity file (make_fn_sims.py, <prefix>/sim/<query>.bin
under IMAGE_ROOT) is there: "Rank by my marks" re-sorts the unmarked tiles by max(similarity to the query and its
known positives, similarity to the tiles marked keep or remove) - similarity to the tiles marked no, likely
matches first, marked tiles after them. Unmarked tiles at least FN_SUGGEST_COS from a keep or remove tile get a
dashed outline, and two buttons mark them all keep or all remove. Without the file the page works as before,
without these.

Items come from pack_fn.py (fn_items.csv): `load-fn CSV`. Two known real positives per query are hidden among
the candidates (kind check); the share of them a labeller marks is their check recall.
`export-fn OUT_DIR` writes fn_answers.tsv, fn_summary.tsv and fn_annotators.tsv; join on item with
fn_items_private.tsv (Aqua) for the gallery key.
"""
import csv
import os

import click
from flask import Blueprint, abort, jsonify, redirect, render_template, request, session, url_for

from app import SCHEMA, anon_ids, app, db, write_tsv
from audit import audit_required

bp = Blueprint("clean", __name__, url_prefix="/clean")

FN_LABELS = ("keep", "remove", "no")
FN_SUGGEST_COS = 0.85   # DINOv3 cosine at which an unmarked tile is outlined as close to a keep or remove tile


def migrate_fn_marks():
    """fn_marks made before keep/remove (2026-12-04) has labels yes/unsure(/no): rebuild it with keep/remove/no.
    Old marks map by click position (yes -> keep, unsure -> remove, no -> no); the counts are printed."""
    row = db().execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'fn_marks'").fetchone()
    if row is None or "'keep'" in row[0]:
        return
    old = dict(db().execute("SELECT label, COUNT(*) FROM fn_marks GROUP BY label").fetchall())
    db().execute("ALTER TABLE fn_marks RENAME TO fn_marks_old")
    db().commit()
    db().executescript(SCHEMA)   # creates the new fn_marks
    db().execute("""INSERT INTO fn_marks (user_id, item_id, label, updated_at)
                    SELECT user_id, item_id,
                           CASE label WHEN 'yes' THEN 'keep' WHEN 'unsure' THEN 'remove' ELSE label END, updated_at
                    FROM fn_marks_old""")
    db().execute("DROP TABLE fn_marks_old")
    db().commit()
    click.echo(f"fn_marks rebuilt for keep/remove/no; old marks: {old.get('yes', 0)} yes -> keep, "
               f"{old.get('unsure', 0)} unsure -> remove, {old.get('no', 0)} no")


def queries():
    return [r[0] for r in db().execute("SELECT DISTINCT query FROM fn_items ORDER BY query")]


def done_queries(uid):
    return {r[0] for r in db().execute(
        "SELECT query FROM fn_pages WHERE user_id = ? AND done_at IS NOT NULL", (uid,))}


@bp.route("/")
@audit_required
def index():
    uid = session["user_id"]
    order = queries()
    grid = dict(db().execute(
        "SELECT query, COUNT(*) FROM fn_items WHERE kind IN ('cand', 'check') GROUP BY query").fetchall())
    mine = {r["query"]: r for r in db().execute(
        """SELECT i.query, SUM(m.label = 'keep') AS keep, SUM(m.label = 'remove') AS remove
           FROM fn_marks m JOIN fn_items i ON i.id = m.item_id WHERE m.user_id = ? GROUP BY i.query""", (uid,))}
    pages = {r["query"]: r for r in db().execute(
        "SELECT query, done_at FROM fn_pages WHERE user_id = ?", (uid,))}
    n_done = dict(db().execute(
        "SELECT query, COUNT(*) FROM fn_pages WHERE done_at IS NOT NULL GROUP BY query").fetchall())
    thumbs = dict(db().execute("SELECT query, img FROM fn_items WHERE kind = 'query'").fetchall())
    rows = []
    for q in order:
        p = pages.get(q)
        state = "done" if p and p["done_at"] else ("open" if p else "")
        m = mine.get(q)
        rows.append(dict(query=q, img=thumbs.get(q), n=grid.get(q, 0), state=state,
                         keep=(m["keep"] or 0) if m else 0, remove=(m["remove"] or 0) if m else 0,
                         n_done=n_done.get(q, 0)))
    anon = anon_ids()
    people = [dict(r, who=anon[r["user_id"]]) for r in db().execute(
        """SELECT p.user_id, COUNT(*) AS pages,
                  (SELECT COUNT(*) FROM fn_marks m JOIN fn_items i ON i.id = m.item_id
                   WHERE m.user_id = p.user_id AND m.label = 'keep' AND i.kind = 'cand') AS keep,
                  (SELECT COUNT(*) FROM fn_marks m JOIN fn_items i ON i.id = m.item_id
                   WHERE m.user_id = p.user_id AND m.label = 'remove' AND i.kind = 'cand') AS remove,
                  (SELECT COUNT(*) FROM fn_items i JOIN fn_pages d ON d.query = i.query
                   WHERE d.user_id = p.user_id AND d.done_at IS NOT NULL AND i.kind = 'check') AS checks,
                  (SELECT COUNT(*) FROM fn_marks m JOIN fn_items i ON i.id = m.item_id
                   JOIN fn_pages d ON d.query = i.query AND d.user_id = m.user_id
                   WHERE m.user_id = p.user_id AND d.done_at IS NOT NULL AND i.kind = 'check'
                         AND m.label IN ('keep', 'remove')) AS found
           FROM fn_pages p WHERE p.done_at IS NOT NULL GROUP BY p.user_id ORDER BY p.user_id""")]
    return render_template("clean_index.html", rows=rows, people=people, me=anon.get(uid),
                           n_mine=sum(r["state"] == "done" for r in rows), total=len(order))


@bp.route("/next")
@audit_required
def next_query():
    done = done_queries(session["user_id"])
    for q in queries():
        if q not in done:
            return redirect(url_for("clean.page", query=q))
    return redirect(url_for("clean.index"))


@bp.route("/<query>")
@audit_required
def page(query):
    uid = session["user_id"]
    by = {k: [] for k in ("query", "ref_real", "ref_synth", "grid")}
    for r in db().execute("SELECT item, kind, img FROM fn_items WHERE query = ? ORDER BY pos", (query,)):
        by["grid" if r["kind"] in ("cand", "check") else r["kind"]].append(r)
    if not by["query"]:
        abort(404)
    db().execute("INSERT OR IGNORE INTO fn_pages (user_id, query) VALUES (?, ?)", (uid, query))
    db().commit()
    marks = dict(db().execute(
        """SELECT i.item, m.label FROM fn_marks m JOIN fn_items i ON i.id = m.item_id
           WHERE m.user_id = ? AND i.query = ?""", (uid, query)).fetchall())
    done = db().execute("SELECT done_at FROM fn_pages WHERE user_id = ? AND query = ?",
                        (uid, query)).fetchone()["done_at"]
    order = queries()
    k = order.index(query)
    sim = f"{by['query'][0]['img'].split('/', 1)[0]}/sim/{query}.bin"
    sim_url = (url_for("image", relpath=sim)
               if os.path.isfile(os.path.join(app.config["IMAGE_ROOT"], sim)) else None)
    return render_template("clean_query.html", query=query, q_img=by["query"][0]["img"],
                           refs_real=by["ref_real"], refs_synth=by["ref_synth"], grid=by["grid"], marks=marks,
                           sim_url=sim_url, suggest=round(255 * FN_SUGGEST_COS),
                           done=done, num=k + 1, total=len(order), n_mine=len(done_queries(uid)),
                           prev=url_for("clean.page", query=order[k - 1]) if k > 0 else None,
                           next=url_for("clean.page", query=order[k + 1]) if k + 1 < len(order) else None)


@bp.route("/<query>/marks", methods=["POST"])
@audit_required
def save(query):
    """Body {"marks": {item: "keep" | "remove" | "no" | ""}, "done": bool}; "" clears a mark."""
    uid = session["user_id"]
    body = request.get_json(force=True, silent=True) or {}
    marks = body.get("marks") or {}
    ids = dict(db().execute("SELECT item, id FROM fn_items WHERE query = ? AND kind IN ('cand', 'check')",
                            (query,)).fetchall())
    if not ids:
        abort(404)
    for item, label in marks.items():
        if item not in ids or label not in FN_LABELS + ("",):
            abort(400)
    db().execute("INSERT OR IGNORE INTO fn_pages (user_id, query) VALUES (?, ?)", (uid, query))
    for item, label in marks.items():
        if label:
            db().execute("""INSERT INTO fn_marks (user_id, item_id, label) VALUES (?, ?, ?)
                            ON CONFLICT (user_id, item_id)
                            DO UPDATE SET label = excluded.label, updated_at = datetime('now')""",
                         (uid, ids[item], label))
        else:
            db().execute("DELETE FROM fn_marks WHERE user_id = ? AND item_id = ?", (uid, ids[item]))
    if body.get("done"):
        db().execute("UPDATE fn_pages SET done_at = COALESCE(done_at, datetime('now')) WHERE user_id = ? AND query = ?",
                     (uid, query))
    db().commit()
    out = {"ok": True}
    if body.get("done"):
        out["next"] = url_for("clean.next_query")
    return jsonify(out)


@app.cli.command("load-fn")
@click.argument("csv_path")
def load_fn(csv_path):
    """Add grid items from pack_fn.py's fn_items.csv (rerun-safe: existing items are kept)."""
    db().executescript(SCHEMA)
    migrate_fn_marks()
    with open(csv_path, newline="") as f:
        rows = [(r["item"], r["query"], r["kind"], int(r["pos"]), r["img"]) for r in csv.DictReader(f)]
    before = db().execute("SELECT COUNT(*) FROM fn_items").fetchone()[0]
    db().executemany("INSERT OR IGNORE INTO fn_items (item, query, kind, pos, img) VALUES (?, ?, ?, ?, ?)", rows)
    db().commit()
    after = db().execute("SELECT COUNT(*) FROM fn_items").fetchone()[0]
    missing = sum(not os.path.isfile(os.path.join(app.config["IMAGE_ROOT"], r[4])) for r in rows)
    click.echo(f"{len(rows)} rows read, {after - before} new items, {after} total; "
               f"{missing} images missing under {app.config['IMAGE_ROOT']}")


@app.cli.command("export-fn")
@click.argument("out_dir")
def export_fn(out_dir):
    """Write fn_answers.tsv, fn_summary.tsv and fn_annotators.tsv into OUT_DIR (labels keep / remove / no)."""
    os.makedirs(out_dir, exist_ok=True)
    anon = anon_ids()
    items = db().execute("SELECT id, item, query, kind FROM fn_items WHERE kind IN ('cand', 'check') "
                         "ORDER BY query, pos").fetchall()
    marks, marked_by = {}, {}
    for r in db().execute("SELECT user_id, item_id, label FROM fn_marks ORDER BY user_id"):
        marks[(r["user_id"], r["item_id"])] = r["label"]
        marked_by.setdefault(r["item_id"], []).append(r["user_id"])
    done = {}   # query -> users who finished it
    for r in db().execute("SELECT user_id, query FROM fn_pages WHERE done_at IS NOT NULL ORDER BY user_id"):
        done.setdefault(r["query"], []).append(r["user_id"])
    answers, summary, per = [], [], {}
    for it in items:
        users = done.get(it["query"], [])
        c = {"keep": 0, "remove": 0, "no": 0}
        for u in users:
            lab = marks.get((u, it["id"]), "no")
            c[lab] += 1
            answers.append((it["item"], it["query"], it["kind"], anon[u], lab, 1))
            s = per.setdefault(u, {"keep": 0, "remove": 0, "checks": 0, "found": 0})
            if it["kind"] == "check":
                s["checks"] += 1
                s["found"] += lab != "no"
            elif lab != "no":
                s[lab] += 1
        for u in marked_by.get(it["id"], []):   # marks on pages not finished yet
            if u not in users:
                answers.append((it["item"], it["query"], it["kind"], anon[u], marks[(u, it["id"])], 0))
        if it["kind"] == "cand":
            summary.append((it["item"], it["query"], len(users), c["keep"], c["remove"], c["no"]))
    pages = dict(db().execute(
        "SELECT user_id, COUNT(*) FROM fn_pages WHERE done_at IS NOT NULL GROUP BY user_id").fetchall())
    write_tsv(os.path.join(out_dir, "fn_answers.tsv"),
              ["item", "query", "kind", "annotator", "label", "page_done"], answers)
    write_tsv(os.path.join(out_dir, "fn_summary.tsv"),
              ["item", "query", "n_done", "n_keep", "n_remove", "n_no"], summary)
    write_tsv(os.path.join(out_dir, "fn_annotators.tsv"),
              ["annotator", "pages_done", "cand_keep", "cand_remove", "checks", "checks_found", "check_recall"],
              [(anon[u], pages[u], s["keep"], s["remove"], s["checks"], s["found"],
                f"{s['found'] / s['checks']:.3f}" if s["checks"] else "")
               for u, s in sorted(per.items())])
    click.echo(f"{len(summary)} candidates, {len(answers)} answers, {len(per)} annotators -> {out_dir}/")


app.register_blueprint(bp)
