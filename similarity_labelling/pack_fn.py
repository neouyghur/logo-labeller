"""Pack the gallery false-negative round for the /clean/ grid pages (2026-12-04).

Input: candidates.tsv from make_fn_pairs.py. One grid page per query shows
  query       the query image
  ref_real    up to --n_real of its real positives, chosen at random (seeded): the "known matches" strip
  ref_synth   up to --n_synth of its synthetic positives, at random
  cand        every candidate gallery image, best rank first
  check       --n_checks real positives NOT in the strip (the ones most similar to the query, SigLIP2-So400m),
              hidden at random places in the grid: a labeller who reads the page marks them
Images are re-encoded as WebP (it keeps transparency; only for cleaning) under opaque names, so a URL never
tells a check from a candidate: fn202612/<h[:2]>/<h>.webp, h = sha1(salt | source path).

Writes into --out:
  images_fn.tar            the WebP images, paths relative to the site's image root
  fn_items.csv             for the VM (load-fn): item, query, kind, pos, img
  fn_items_private.tsv     Aqua only: the same plus source path, key, company, ranks (export joins on item)
  salt.txt                 the naming salt (reused on a rerun so names stay stable)

  python pack_fn.py --cands /work/SAIVT/LOGO/labelling/fn_202612/candidates.tsv \
      --out /work/SAIVT/LOGO/labelling/fn_202612/pack
"""
import argparse
import csv
import hashlib
import io
import os
import random
import secrets
import tarfile
import time
from multiprocessing import Pool
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
from PIL import Image

C = Path('/work/SAIVT/LOGO/cvpr2027')
QDIR = C / 'queries/query_224x224'
PREFIX = 'fn202612'
SEED = 20261204


def webp(src):
    """WebP bytes of one image; RGBA when it has transparency, else RGB."""
    im = Image.open(src)
    im.load()
    if im.mode in ('RGBA', 'LA') or (im.mode == 'P' and 'transparency' in im.info):
        im = im.convert('RGBA')
    else:
        im = im.convert('RGB')
    buf = io.BytesIO()
    im.save(buf, 'WEBP', quality=Q, method=4)
    return src, buf.getvalue()


def init(q):
    global Q
    Q = q


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--cands', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--n_real', type=int, default=8)
    p.add_argument('--n_synth', type=int, default=4)
    p.add_argument('--n_checks', type=int, default=2)
    p.add_argument('--quality', type=int, default=80)
    p.add_argument('--workers', type=int, default=int(os.environ.get('NCPUS', 4)))
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)

    sf = a.out / 'salt.txt'
    if not sf.exists():
        sf.write_text(secrets.token_hex(16) + '\n')
    salt = sf.read_text().strip()

    def h(text):
        return hashlib.sha1(f'{salt}|{text}'.encode()).hexdigest()

    c = pd.read_csv(a.cands, sep='\t', dtype={'key': str}, keep_default_na=False)
    queries = sorted(c['query'].unique())

    # SigLIP2-So400m cosine of every real positive to its query, to pick the checks
    with h5py.File(C / 'features/info/query_metadata.h5') as m:
        qb = m['query/basenames'][:].astype(str).tolist()
    with h5py.File(C / 'features/query/openclip_siglip2_vitso400m_1152.h5') as f:
        F = f['features'][:].astype(np.float32)
    F /= np.linalg.norm(F, axis=1, keepdims=True)
    qrow = {b: i for i, b in enumerate(qb)}

    items = []   # dicts: item, query, kind, pos, img, source, key, company, best_rank, n_methods
    for q in queries:
        n = q[1:]
        rng = random.Random(f'{SEED}|{q}')
        rps = sorted(b for b in qb if b.startswith(f'rp{n}/'))
        sps = sorted(b for b in qb if b.startswith(f'sp{n}/'))
        sim = {b: float(F[qrow[b]] @ F[qrow[f'{q}.png']]) for b in rps}
        checks = sorted(rps, key=lambda b: -sim[b])[:a.n_checks]
        rest = [b for b in rps if b not in checks]
        refs_r = sorted(rng.sample(rest, min(a.n_real, len(rest))))
        refs_s = sorted(rng.sample(sps, min(a.n_synth, len(sps))))

        def add(kind, pos, source, **extra):
            items.append(dict(item=h(f'{q}|{kind}|{source}')[:16], query=q, kind=kind, pos=pos,
                              img=f'{PREFIX}/{h(source)[:2]}/{h(source)[:20]}.webp', source=str(source), **extra))

        add('query', 0, QDIR / f'{q}.png')
        for k, b in enumerate(refs_r):
            add('ref_real', k, QDIR / b)
        for k, b in enumerate(refs_s):
            add('ref_synth', k, QDIR / b)
        cq = c[c['query'] == q].sort_values(['best_rank', 'n_methods', 'key'], ascending=[True, False, True])
        grid = [('cand', C / 'images_224x224' / r.file_path, dict(key=r.key, company=r.company,
                                                                  best_rank=r.best_rank, n_methods=r.n_methods))
                for r in cq.itertuples()]
        for b in checks:   # hidden at random places
            grid.insert(rng.randrange(len(grid) + 1), ('check', QDIR / b, {}))
        for pos, (kind, source, extra) in enumerate(grid):
            add(kind, pos, source, **extra)

    df = pd.DataFrame(items)
    assert df['item'].is_unique, 'item id collision'
    srcs = sorted(set(df['source']))
    names = dict(zip(df['source'], df['img']))
    assert len(set(names.values())) == len(srcs), 'image name collision'
    kinds = df['kind'].value_counts().to_dict()
    print(f'{len(queries)} queries, {len(df):,} items {kinds}, {len(srcs):,} distinct images', flush=True)

    t0, done, size = time.time(), 0, 0
    with tarfile.open(a.out / 'images_fn.tar', 'w') as tar, Pool(a.workers, init, (a.quality,)) as pool:
        for src, data in pool.imap_unordered(webp, srcs, chunksize=64):
            ti = tarfile.TarInfo(names[src])
            ti.size, ti.mtime, ti.mode = len(data), int(t0), 0o644
            tar.addfile(ti, io.BytesIO(data))
            done += 1
            size += len(data)
            if done % 20000 == 0:
                print(f'  {done:,} / {len(srcs):,} images, {size / 2**20:,.0f} MB, {time.time() - t0:.0f} s', flush=True)
    print(f'{done:,} images, {size / 2**20:,.0f} MB WebP (q{a.quality}) -> {a.out}/images_fn.tar', flush=True)

    df[['item', 'query', 'kind', 'pos', 'img']].to_csv(a.out / 'fn_items.csv', index=False, quoting=csv.QUOTE_MINIMAL)
    df.to_csv(a.out / 'fn_items_private.tsv', sep='\t', index=False)
    print(f'-> {a.out}/fn_items.csv (VM), fn_items_private.tsv (Aqua only)')


if __name__ == '__main__':
    main()
