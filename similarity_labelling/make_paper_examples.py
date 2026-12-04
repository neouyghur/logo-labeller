"""Supplementary figures (2026-11-21, user: examples of the similarity criteria and of positives).

vote_examples.pdf      per query: the query, then 3 candidates of each labelling outcome (query_224x224_20261104/
                       split.tsv, the final votes): similar (>= 3 votes, all Yes; kept), split votes (Yes and No
                       both given; kept) and dissimilar (removed: majority No, no Yes). First 3 in split.tsv order.
                       Old query names are mapped to the released set (cvpr2027) by the md5 of the query image.
positive_examples.pdf  per query: the query, 6 real and 4 synthetic positives of the released set (random, seed 0).

  python make_paper_examples.py --out <paper>/images/criteria
"""
import argparse
import hashlib
import random
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from PIL import Image  # noqa: E402

OLD = Path("/work/SAIVT/LOGO/2026jan/query_224x224_20261104")
NEW = Path("/work/SAIVT/LOGO/cvpr2027/queries/query_224x224")
VOTE_Q = ["q008", "q026", "q007", "q137", "q156", "q002"]          # released names
POS_Q = ["q040", "q046", "q190", "q077", "q011", "q028"]
COL = {"query": "#1a1a19", "yes": "#008300", "split": "#eda100", "no": "#e34948", "real": "#008300", "synth": "#2a78d6"}
W = 6.875   # CVPR \textwidth, inches


def md5(p):
    return hashlib.md5(p.read_bytes()).hexdigest()


def grid(rows, groups, out, row_labels):
    """rows: [[(path, colour_key), ...]]; groups: [(first col, n cols, header)]."""
    n = len(rows[0])
    cell = W / (n + 0.35 + 0.08 * (len(groups) - 1) + 0.05)     # label column, group gaps, right margin
    fig = plt.figure(figsize=(W, cell * len(rows) + 0.22))
    top = 1 - 0.22 / fig.get_figheight()
    h = (top - 0.005) / len(rows)
    for r, cells in enumerate(rows):
        for c, (p, key) in enumerate(cells):
            gap = 0.08 * cell * sum(1 for g0, _, _ in groups[1:] if c >= g0)      # small gap between groups
            ax = fig.add_axes([(0.3 * cell + c * cell + gap) / W, top - (r + 1) * h, 0.92 * cell / W, 0.92 * h])
            ax.imshow(Image.open(p).convert("RGB"))
            ax.set_xticks([]), ax.set_yticks([])
            for s in ax.spines.values():
                s.set_edgecolor(COL[key])
                s.set_linewidth(1.0 if key == "query" else 1.8)
        fig.text(0.14 * cell / W, top - (r + 0.5) * h, row_labels[r], rotation=90, ha="center", va="center", fontsize=6.5)
    for g0, gn, title in groups:
        gap = 0.08 * cell * sum(1 for x0, _, _ in groups[1:] if g0 >= x0)
        x = (0.3 * cell + (g0 + gn / 2) * cell + gap) / W
        fig.text(x, top + 0.1 / fig.get_figheight(), title, ha="center", va="center", fontsize=7)
    for ext in ("pdf", "png"):
        fig.savefig(out.with_suffix(f".{ext}"), dpi=200)
    plt.close(fig)
    print(f"wrote {out}.pdf/.png ({W} x {fig.get_figheight():.2f} in)")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.family": "serif",
                         "font.serif": ["Times New Roman", "Times", "Nimbus Roman", "STIXGeneral", "DejaVu Serif"],
                         "pdf.fonttype": 42})

    # vote examples
    old_by_md5 = {md5(q): q.name[:-4] for q in sorted(OLD.glob("q*.png"))}
    old_name = {q: old_by_md5[md5(NEW / f"{q}.png")] for q in VOTE_Q}
    sp = pd.read_csv(OLD / "split.tsv", sep="\t")
    rows, labels = [], []
    for q in VOTE_Q:
        oq = old_name[q][1:]
        g = sp[sp.positive.str.startswith(f"rp{oq}/")]
        picks = [(g[(g.n >= 3) & (g.no == 0) & (g.unsure == 0)], "yes"),
                 (g[(g.split != "removed") & (g.yes > 0) & (g.no > 0)], "split"),
                 (g[(g.split == "removed") & (g.yes == 0)], "no")]
        cells = [(OLD / f"q{oq}.png", "query")]
        for df, key in picks:
            if len(df) < 3:
                raise SystemExit(f"{q}: only {len(df)} {key} pairs")
            for pos, split in zip(df.positive[:3], df.split[:3]):
                d, f = pos.split("/")
                cells.append((OLD / d / split / f, key))
        rows.append(cells)
        labels.append(q)
    grid(rows, [(0, 1, "Query"), (1, 3, "Similar: all votes Yes (kept)"), (4, 3, "Split votes (kept)"),
                (7, 3, "Dissimilar: majority No (removed)")], a.out / "vote_examples", labels)

    # positive examples
    rng = random.Random(0)
    rows, labels = [], []
    for q in POS_Q:
        n = q[1:]
        real = sorted((NEW / f"rp{n}").glob("*.png"))
        synth = sorted((NEW / f"sp{n}").glob("*.png"))
        rows.append([(NEW / f"{q}.png", "query")] + [(x, "real") for x in sorted(rng.sample(real, 6))]
                    + [(x, "synth") for x in sorted(rng.sample(synth, 4))])
        labels.append(f"{q} ({len(real)}/{len(synth)})")
    grid(rows, [(0, 1, "Query"), (1, 6, "Real positives"), (7, 4, "Synthetic positives")],
         a.out / "positive_examples", labels)


if __name__ == "__main__":
    main()
