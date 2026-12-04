"""Copy the query set with each real-positive folder split into easy/, hard/ and removed/.

    python3 make_query_split.py EXPORT_DIR SRC_QUERY_DIR QUERY_LIST OUT_DIR

EXPORT_DIR     `labelweb-admin export` output (answers.tsv, annotators.tsv)
SRC_QUERY_DIR  the query set the pairs were built from (q*.png, rpNNN/, spNNN/)
QUERY_LIST     its cleaned list, one relative path per line (queries_20261020_clean.txt);
               images in the folder but not in the list were cleaned out and are not copied
OUT_DIR        new query set; must not exist yet

Every trusted labeller (attention checks passed) is one vote, core and volunteer alike:
  easy     yes from more than half of the answers
  removed  no from more than half of the answers
  hard     everything else
q*.png and sp*/ are copied unchanged; rpNNN/x.png goes to rpNNN/<split>/x.png.
split.tsv in OUT_DIR records the votes behind each decision.
"""
import csv
import os
import shutil
import sys
from collections import Counter


def read_tsv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def split_of(c):
    n = c["yes"] + c["unsure"] + c["no"]
    if c["yes"] > n / 2:
        return "easy"
    if c["no"] > n / 2:
        return "removed"
    return "hard"


def main(export_dir, src, query_list, out):
    if os.path.exists(out):
        sys.exit(f"{out} already exists")
    trusted = {r["annotator"] for r in read_tsv(f"{export_dir}/annotators.tsv") if r["trusted"] == "yes"}
    votes = {}
    for r in read_tsv(f"{export_dir}/answers.tsv"):
        if r["is_check"] == "0" and r["annotator"] in trusted:
            votes.setdefault(r["positive"], Counter())[r["label"]] += 1

    with open(query_list) as f:
        listed = [line.strip() for line in f if line.strip()]
    # every real positive in the list must have labels, and the other way round
    real = {p for p in listed if p.startswith("rp")}
    if real != set(votes):
        sys.exit(f"mismatch: {len(real - set(votes))} listed rp images without labels, "
                 f"{len(set(votes) - real)} labelled positives not in {query_list}")

    os.makedirs(out)
    for p in listed:
        if not p.startswith("rp"):
            os.makedirs(os.path.dirname(f"{out}/{p}"), exist_ok=True)
            shutil.copy2(f"{src}/{p}", f"{out}/{p}")

    rows, counts = [], Counter()
    for positive in sorted(votes):
        c = votes[positive]
        split = split_of(c)
        counts[split] += 1
        folder, fname = positive.split("/")
        os.makedirs(f"{out}/{folder}/{split}", exist_ok=True)
        shutil.copy2(f"{src}/{positive}", f"{out}/{folder}/{split}/{fname}")
        n = c["yes"] + c["unsure"] + c["no"]
        rows.append([positive, n, c["yes"], c["unsure"], c["no"],
                     f"{(2 * c['yes'] + c['unsure']) / n:.3f}", split])
    with open(f"{out}/split.tsv", "w", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(["positive", "n", "yes", "unsure", "no", "score", "split"])
        w.writerows(rows)
    print(f"{len(rows)} real positives: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()))


if __name__ == "__main__":
    main(*sys.argv[1:5])
