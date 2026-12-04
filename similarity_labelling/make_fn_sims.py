"""DINOv3 similarities for the similar-logo outlines on the /clean/ pages (2026-12-04).

Features: DINOv3-B/16 CLS, as the audit's DINOv3 run uses them (raw -> PCA-whitening to 256 -> L2), cosine.
For each query page of the pack (pack_fn.py's fn_items_private.tsv) writes <prefix>/sim/<query>.bin:

  b'FNS1', uint32 n (little-endian), n x 16 ASCII item ids (the page's grid tiles: cand + check, pos order),
  n bytes base, n x n bytes tile-to-tile similarity (row-major)

Every similarity is a cosine clipped to [0, 1] and stored as round(255 * cos). base = a tile's highest similarity
to the query or any of its known positives (q and every rp and sp of that query); a hidden check tile (itself an
rp) is scored without its own entry. The page outlines unmarked tiles whose tile-to-tile similarity to a tile
marked keep or remove reaches its outline slider; base is not used by the page (it served a ranking button that
was dropped the same day) and only feeds the held-out check below.

All files go into --out/sims_fn.tar (extract into the VM's image root, like images_fn.tar) with MD5SUMS. The log
ends with a check on held-out known positives: their rank among the page's candidates when scored by the query
alone versus by the query and the other known positives.

  python make_fn_sims.py --pack /work/SAIVT/LOGO/labelling/fn_202612/pack --out /work/SAIVT/LOGO/labelling/fn_202612/sims
"""
import argparse
import hashlib
import io
import struct
import tarfile
from pathlib import Path

import faiss
import h5py
import numpy as np
import pandas as pd

C = Path('/work/SAIVT/LOGO/cvpr2027')
QDIR = C / 'queries/query_224x224'
MODEL = 'dinov3_vitb16_cls_768'
PCAW = C / f'features/pcaw/{MODEL}_pcaW_256.faiss'


def read_rows(ds, rows):
    """Rows (sorted) of a chunked, gzip-compressed dataset, decompressing each storage chunk once."""
    step = ds.chunks[0]
    out = np.empty((len(rows), ds.shape[1]), np.float32)
    starts = (rows // step) * step
    for b in np.unique(starts):
        sel = np.flatnonzero(starts == b)
        out[sel] = ds[b:b + step][rows[sel] - b]
    return out


def embed(x, pca):
    x = pca.apply_py(np.ascontiguousarray(x, dtype=np.float32))
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-12)


def q8(m):
    return np.round(np.clip(m, 0, 1) * 255).astype(np.uint8)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--pack', type=Path, required=True, help="pack_fn.py's --out (holds fn_items_private.tsv)")
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--queries', type=int, default=0, help='only the first N queries (smoke test)')
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)

    it = pd.read_csv(a.pack / 'fn_items_private.tsv', sep='\t', dtype=str, keep_default_na=False)
    it['pos'] = it['pos'].astype(int)
    prefixes = {s.split('/', 1)[0] for s in it['img']}
    assert len(prefixes) == 1, prefixes
    prefix = prefixes.pop()
    qs = sorted(it['query'].unique())
    if a.queries:
        qs = qs[:a.queries]
    it = it[it['query'].isin(qs)]
    pca = faiss.read_VectorTransform(str(PCAW))

    # query set: features, and each query's own items (q, rp, sp)
    with h5py.File(C / 'features/info/query_metadata.h5') as m:
        qb = m['query/basenames'][:].astype(str)
    qrow = {b: i for i, b in enumerate(qb)}
    with h5py.File(C / f'features/query/{MODEL}.h5') as f:
        Q = embed(f['features'][:], pca)
    assert len(Q) == len(qb)
    own, rp_of = {}, {}
    for q in qs:
        n = q[1:]
        rp = [i for i, b in enumerate(qb) if b.startswith(f'rp{n}/')]
        sp = [i for i, b in enumerate(qb) if b.startswith(f'sp{n}/')]
        own[q], rp_of[q] = np.array([qrow[f'{q}.png']] + rp + sp), np.array(rp)

    # gallery features of the candidates
    with h5py.File(C / 'features/info/gallery_metadata.h5') as m:
        gb = [b.strip("b'").rsplit('/', 1)[-1] for b in m['gallery/basenames'][:].astype(str)]
    grow = dict(zip(gb, range(len(gb))))
    assert len(grow) == len(gb), 'gallery basenames are not unique'
    cand = it[it['kind'] == 'cand']
    rows = np.array(sorted({grow[Path(s).name] for s in cand['source']}))
    with h5py.File(C / f'features/gallery/{MODEL}.h5') as f:
        G = embed(read_rows(f['features'], rows), pca)
    gi = {int(r): j for j, r in enumerate(rows)}
    print(f'{MODEL} + PCAw-256: {len(Q):,} query-set items, {len(G):,} candidate gallery images', flush=True)

    tar_path = a.out / 'sims_fn.tar'
    off_diag, base_c, base_k, held = [], [], [], []
    with tarfile.open(tar_path, 'w') as tar:
        for q in qs:
            g = it[(it['query'] == q) & it['kind'].isin(['cand', 'check'])].sort_values('pos')
            vec, selfrow = [], []
            for kind, src in zip(g['kind'], g['source']):
                if kind == 'cand':
                    vec.append(G[gi[grow[Path(src).name]]])
                    selfrow.append(-1)
                else:
                    r = qrow[str(Path(src).relative_to(QDIR))]
                    vec.append(Q[r])
                    selfrow.append(r)
            V = np.stack(vec)
            O = Q[own[q]]
            B = V @ O.T
            for t, r in enumerate(selfrow):
                if r >= 0:
                    B[t, own[q] == r] = -1
            base = B.max(1)
            S = V @ V.T
            n = len(V)
            ids = ''.join(g['item'])
            assert len(ids) == 16 * n and ids.isascii()
            blob = b'FNS1' + struct.pack('<I', n) + ids.encode() + q8(base).tobytes() + q8(S).tobytes()
            ti = tarfile.TarInfo(f'{prefix}/sim/{q}.bin')
            ti.size, ti.mode = len(blob), 0o644
            tar.addfile(ti, io.BytesIO(blob))

            is_c = (g['kind'] == 'cand').to_numpy()
            off_diag.append(S[np.triu_indices(n, 1)][::7])
            base_c.append(base[is_c])
            base_k.append(base[~is_c])
            # held-out known positives: each rp of this query against the page's candidates, scored by the query
            # alone, and by the query + every other own item (the held-out rp left out for everyone)
            Vc = V[is_c]
            R = Q[rp_of[q]]
            c_q, r_q = Vc @ O[0], R @ O[0]
            Bc, Br = Vc @ O.T, R @ O.T
            for j, r in enumerate(rp_of[q]):
                keep = own[q] != r
                bc, br = Bc[:, keep].max(1), Br[j, keep].max()
                held.append((1 + int((c_q > r_q[j]).sum()), 1 + int((bc > br).sum()), len(Vc)))
            print(f'{q}: {n} tiles', flush=True)

    md5 = hashlib.md5(tar_path.read_bytes()).hexdigest()
    (a.out / 'MD5SUMS').write_text(f'{md5}  sims_fn.tar\n')

    od, bc, bk, h = np.concatenate(off_diag), np.concatenate(base_c), np.concatenate(base_k), np.array(held)
    pct = [50, 90, 99, 99.9]
    print(f'\n{len(qs)} pages -> {tar_path} ({tar_path.stat().st_size / 1e6:.0f} MB), md5 {md5}')
    print(f'tile-to-tile cosine, percentiles {pct}: {np.round(np.percentile(od, pct), 3).tolist()}')
    print(f'base, candidates: {np.round(np.percentile(bc, pct), 3).tolist()}; '
          f'hidden checks: {np.round(np.percentile(bk, pct), 3).tolist()}')
    for name, col in (('query alone', 0), ('query + other known positives', 1)):
        rk = h[:, col]
        print(f'held-out rp ({len(h):,}) ranked among their page candidates by {name}: median {int(np.median(rk))}, '
              f'top-50 {np.mean(rk <= 50):.1%}, top-100 {np.mean(rk <= 100):.1%}, top-200 {np.mean(rk <= 200):.1%}')


if __name__ == '__main__':
    main()
