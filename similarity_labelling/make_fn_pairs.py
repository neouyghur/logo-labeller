"""Pairs for the gallery false-negative round on the labelling site (2026-12-04).

Each pair is a cvpr2027 query and a gallery image that one of the 6 audit methods ranks high. On the site a
matching gallery image is marked keep (it becomes a positive of the query) or remove (it goes to
info/gallery_removed.txt); unmarked ones stay in the gallery.

Candidates: for each query and each of the 6 methods of the 2026-11-20 audit (stage-1 rankings,
evaluation/results/10MLOGO_202610d_perquery/query_audit/<run>.npz), the first --k GALLERY images of the ranking.
Every query-set item (any query's q, rp or sp) is skipped before counting, so known positives never take a slot.
Union over the 6 methods per query.

Known positives are then removed a second time, in case the gallery holds a copy of one: a candidate is dropped
(and listed in known_positive_copies.tsv, for direct removal without labelling) when its PNG bytes equal any
query-set file, or DINOv2-B/14 >= 0.95 and SigLIP2-So400m >= 0.95 to any query-set item of any query.

Writes into --out:
  pairs.csv                   pair_key,img_a,img_b (pack_images.py input; /work paths)
  candidates.tsv              one row per pair: query, key, company, file_path, gallery rank per method, best rank,
                              n_methods, DINOv2 / SigLIP2 max cosine to the query's own items (q, rp, sp) and to
                              any query-set item (with that item)
  known_positive_copies.tsv   dropped candidates and the query-set item they copy

  python make_fn_pairs.py --k 150 --out /work/SAIVT/LOGO/labelling/fn_202612
"""
import argparse
import csv
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import h5py
import numpy as np
import pandas as pd

C = Path('/work/SAIVT/LOGO/cvpr2027')
AUDIT = Path(__file__).resolve().parent.parent / 'evaluation/results/10MLOGO_202610d_perquery/query_audit'
QDIR = C / 'queries/query_224x224'
RUNS = ['resnet50_rmac_2048_pcaW_256', 'vitl16_21k_cls_1024_pcaW_256', 'dinov3_vitb16_cls_768_pcaW_256',
        'openclip_clip_vitl14_768_pcaW_256', 'openclip_siglip_vitl16_1024_pcaW_256',
        'openclip_siglip2_vitb16_768_pcaW_256']
SHORT = ['rn50', 'vitl21k', 'dinov3', 'clipl14', 'siglipl16', 'siglip2b16']
COPY_DINO, COPY_SIGLIP = 0.95, 0.95


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-12)


def read_rows(ds, rows):
    """Rows (sorted) of a chunked, gzip-compressed dataset, decompressing each storage chunk once."""
    step = ds.chunks[0]
    out = np.empty((len(rows), ds.shape[1]), np.float32)
    starts = (rows // step) * step
    for b in np.unique(starts):
        sel = np.flatnonzero(starts == b)
        out[sel] = ds[b:b + step][rows[sel] - b]
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--k', type=int, default=10, help='gallery images per query and method')
    p.add_argument('--audit', type=Path, default=AUDIT)
    p.add_argument('--queries', type=int, default=0, help='only the first N queries (smoke test)')
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)

    Z = {r: np.load(a.audit / f'{r}.npz') for r in RUNS}
    qn = Z[RUNS[0]]['query']
    for r in RUNS:
        assert np.array_equal(Z[r]['query'], qn), f'{r}: query order differs'

    nq = a.queries or len(qn)
    # first k gallery images per query and method; rank = position among gallery images only (1-based)
    cand = {}   # (query index, name) -> {method: gallery rank}
    for r, s in zip(RUNS, SHORT):
        z = Z[r]
        nqs = int(z['n_qs'])
        for i in range(nq):
            gal = z['top_name'][i][z['top_idx'][i] >= nqs]
            assert len(gal) >= a.k, f'{r} {qn[i]}: only {len(gal)} gallery images in the saved top-1000'
            for rank, nm in enumerate(gal[:a.k], 1):
                cand.setdefault((i, str(nm)), {})[s] = rank
    print(f'{len(cand):,} query/gallery pairs (top-{a.k} gallery images x 6 methods, union per query)')

    # gallery rows, keys, paths
    with h5py.File(C / 'features/info/gallery_metadata.h5') as m:
        gb = np.array([b.strip("b'").rsplit('/', 1)[-1] for b in m['gallery/basenames'][:].astype(str)])
        gk = np.array([k.decode() for k in m['gallery/keys'][:]])
    row = dict(zip(gb.tolist(), range(len(gb))))
    assert len(row) == len(gb), 'gallery basenames are not unique'
    names = sorted({nm for _, nm in cand})
    rows = np.array(sorted(row[n] for n in names))
    ri = {int(rw): j for j, rw in enumerate(rows)}
    keys = {n: gk[row[n]] for n in names}
    ic = pd.read_csv(C / 'gallery/image_companies.tsv', sep='\t', dtype=str, keep_default_na=False)
    ic = ic[ic.key.isin(set(keys.values()))].set_index('key')
    for n in names:
        assert Path(ic.at[keys[n], 'file_path']).name == n, f'{n}: index file_path differs'
    print(f'{len(names):,} distinct gallery images')

    # query-set items: names, files, features; each query's own items (q, rp, sp)
    with h5py.File(C / 'features/info/query_metadata.h5') as m:
        qb = m['query/basenames'][:].astype(str)
    own = {}
    for i, q in enumerate(qn):
        n = q[1:-4]
        own[i] = np.array([t for t, b in enumerate(qb) if b == q or b.startswith(f'rp{n}/') or b.startswith(f'sp{n}/')])
    by_img = {}
    for (i, nm) in cand:
        by_img.setdefault(nm, []).append(i)
    order = [n for rw, n in sorted((row[n], n) for n in names)]   # candidate j = order[j], feature row rows[j]

    # per candidate image: max cosine to any query-set item (and which), to its queries' own items; chunked so the
    # (12,703 x candidates) matrices never sit in memory
    best = {}       # mdl -> (max over all items, argmax)
    own_max = {}    # (mdl, query index, name) -> max over that query's own items
    for mdl in ('dinov2_vitb14_cls_768', 'openclip_siglip2_vitso400m_1152'):
        with h5py.File(C / f'features/query/{mdl}.h5') as f:
            Q = unit(f['features'][:].astype(np.float32))
        assert len(Q) == len(qb)
        mx, am = np.empty(len(rows), np.float32), np.empty(len(rows), np.int64)
        with h5py.File(C / f'features/gallery/{mdl}.h5') as f:
            GA = unit(read_rows(f['features'], rows))
        for s0 in range(0, len(rows), 4000):
            M = Q @ GA[s0:s0 + 4000].T
            mx[s0:s0 + M.shape[1]], am[s0:s0 + M.shape[1]] = M.max(0), M.argmax(0)
            for jj in range(M.shape[1]):
                nm = order[s0 + jj]
                for i in by_img[nm]:
                    own_max[(mdl, i, nm)] = float(M[own[i], jj].max())
        best[mdl] = (mx, am)
        print(f'{mdl}: {len(rows):,} gallery rows read', flush=True)
    (Dm, Da), (Sm, Sa) = best['dinov2_vitb14_cls_768'], best['openclip_siglip2_vitso400m_1152']

    # copies of known positives: same PNG bytes as any query-set file, or DINOv2 and SigLIP2 both >= the copy bar
    # to the same query-set item
    with ThreadPoolExecutor(16) as ex:
        qmd5 = dict(zip(ex.map(md5, [QDIR / b for b in qb]), qb))
        gmd5 = dict(zip(names, ex.map(md5, [C / 'images_224x224' / ic.at[keys[n], 'file_path'] for n in names])))
    print(f'md5: {len(qmd5):,} query-set files, {len(gmd5):,} candidate images', flush=True)
    copies = {}
    need = [j for j in range(len(rows)) if Dm[j] >= COPY_DINO and Sm[j] >= COPY_SIGLIP]
    near = {}
    if need:   # both maxima above the bar: find an item where both cosines are
        mats = {}
        for mdl in ('dinov2_vitb14_cls_768', 'openclip_siglip2_vitso400m_1152'):
            with h5py.File(C / f'features/query/{mdl}.h5') as f:
                Q = unit(f['features'][:].astype(np.float32))
            with h5py.File(C / f'features/gallery/{mdl}.h5') as f:
                mats[mdl] = Q @ unit(read_rows(f['features'], rows[need])).T
        Dn, Sn = mats['dinov2_vitb14_cls_768'], mats['openclip_siglip2_vitso400m_1152']
        for jj, j in enumerate(need):
            hit = np.flatnonzero((Dn[:, jj] >= COPY_DINO) & (Sn[:, jj] >= COPY_SIGLIP))
            if len(hit):
                t = hit[np.argmax(Dn[hit, jj])]
                near[order[j]] = (qb[t], float(Dn[t, jj]), float(Sn[t, jj]))
    for j, n in enumerate(order):
        if gmd5[n] in qmd5:
            copies[n] = ('same_bytes', qmd5[gmd5[n]], float(Dm[j]), float(Sm[j]))
        elif n in near:
            copies[n] = ('near_copy',) + near[n]
    print(f'{len(copies):,} candidate images are copies of a query-set item; dropped')

    # write
    jof = {n: j for j, n in enumerate(order)}
    out_rows, copy_rows = [], []
    for (i, nm), ranks in sorted(cand.items(), key=lambda kv: (kv[0][0], min(kv[1].values()), kv[0][1])):
        q, k = str(qn[i]), keys[nm]
        if nm in copies:
            kind, item, d, s = copies[nm]
            copy_rows.append(dict(query=q[:-4], key=k, file_path=ic.at[k, 'file_path'], company=ic.at[k, 'company'],
                                  kind=kind, copies=item, own_query=int(item.split('/')[0][2:] == q[1:-4]
                                                                         or item == q),
                                  dinov2=round(d, 4), siglip2_so400m=round(s, 4)))
            continue
        j = jof[nm]
        out_rows.append(dict(pair_key=f'fn_{q[:-4]}_{k}', query=q[:-4], key=k, company=ic.at[k, 'company'],
                             file_path=ic.at[k, 'file_path'],
                             **{s: ranks.get(s, '') for s in SHORT},
                             best_rank=min(ranks.values()), n_methods=len(ranks),
                             dinov2_own=round(own_max[('dinov2_vitb14_cls_768', i, nm)], 4),
                             siglip2_own=round(own_max[('openclip_siglip2_vitso400m_1152', i, nm)], 4),
                             dinov2_any=round(float(Dm[j]), 4), dinov2_any_item=qb[Da[j]],
                             siglip2_any=round(float(Sm[j]), 4), siglip2_any_item=qb[Sa[j]]))

    pd.DataFrame(out_rows).to_csv(a.out / 'candidates.tsv', sep='\t', index=False)
    pd.DataFrame(copy_rows, columns=['query', 'key', 'file_path', 'company', 'kind', 'copies', 'own_query',
                                     'dinov2', 'siglip2_so400m']).to_csv(a.out / 'known_positive_copies.tsv',
                                                                         sep='\t', index=False)
    with open(a.out / 'pairs.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['pair_key', 'img_a', 'img_b'])
        for r in out_rows:
            w.writerow([r['pair_key'], str(QDIR / f"{r['query']}.png"), str(C / 'images_224x224' / r['file_path'])])

    # guard: no pair may show a query-set file as its gallery image
    qset_files = {str(QDIR / b) for b in qb}
    assert not any(str(C / 'images_224x224' / r['file_path']) in qset_files for r in out_rows)
    per_q = pd.Series([r['query'] for r in out_rows]).value_counts()
    print(f'{len(out_rows):,} pairs written ({len(copy_rows)} dropped as copies), {per_q.size} queries, '
          f'per query min {per_q.min()} median {int(per_q.median())} max {per_q.max()}')
    print(f'-> {a.out}/pairs.csv, candidates.tsv, known_positive_copies.tsv')


if __name__ == '__main__':
    main()
