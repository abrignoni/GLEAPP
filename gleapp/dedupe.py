"""Duplicate stacking and near-duplicate clustering.

Scales to tens of thousands of files: exact stacking is a single hash-group
pass, and near-duplicate clustering uses LSH banding (split the 64-bit pHash
into 8 bands of 8 bits; only files sharing a band are compared) instead of the
naive O(n^2) all-pairs check.
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from .db import CaseDB
from .hashing import hamming

_BANDS = 8  # 8 x 8-bit bands over the 16-hex-char pHash


def _write_col(db: CaseDB, col: str, pairs: list[tuple[int | None, int]]) -> None:
    """Bulk ``UPDATE files SET <col>=? WHERE id=?`` for many rows."""
    if not pairs:
        return
    with db.lock:
        db.conn.executemany(f"UPDATE files SET {col}=? WHERE id=?", pairs)
        db.conn.commit()


def stack_exact(db: CaseDB, *, progress=None) -> int:
    """Group files with identical SHA-256 (fall back to MD5) into stacks.

    ``stack_id`` is set to the lowest ``files.id`` in the group (the "stack
    head").  Returns the number of redundant duplicates found.
    """
    where = "sha256 IS NOT NULL OR md5 IS NOT NULL"
    total = db.conn.execute(f"SELECT COUNT(*) n FROM files WHERE {where}").fetchone()["n"]
    groups: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(db.conn.execute(
        f"SELECT id, sha256, md5 FROM files WHERE {where}"
    ), 1):
        key = r["sha256"] or f"md5:{r['md5']}"
        groups[key].append(r["id"])
        if progress and (i % 500 == 0 or i == total):
            progress(i, total)

    updates: list[tuple[int, int]] = []
    redundant = 0
    for ids in groups.values():
        head = min(ids)
        for fid in ids:
            updates.append((head, fid))
        redundant += len(ids) - 1
    _write_col(db, "stack_id", updates)
    return redundant


_MAX_BUCKET = 1500


def _rows_for_grouping(db: CaseDB) -> list:
    return db.conn.execute(
        "SELECT id, phash, dhash FROM files "
        "WHERE phash IS NOT NULL AND (stack_id IS NULL OR stack_id = id)"
    ).fetchall()


def _perceptual_groups(rows, threshold: int, *, progress=None) -> dict[int, list[int]]:
    """Union-find over perceptual similarity, via LSH banding on the pHash.

    A pair only merges when **both** pHash and dHash are within ``threshold``
    bits - agreement of two independent hashes rejects the false matches you get
    from near-uniform images (gradients, screenshots, dark frames) whose pHash
    collapses to almost all-zero.  Near-featureless images are skipped outright.

    Returns {head_id: [member_ids]} (head = lowest id in the group).
    """
    HEX = _BANDS * 2
    ph, dh = {}, {}
    for r in rows:
        p = r["phash"]
        if not p or len(p) < HEX:
            continue
        pv = int(p, 16)
        bits = pv.bit_count()
        if bits < 12 or bits > 52:        # nearly uniform -> pHash meaningless
            continue
        ph[r["id"]] = pv
        dv = r["dhash"]
        dh[r["id"]] = int(dv, 16) if dv and len(dv) >= HEX else None

    parent: dict[int, int] = {fid: fid for fid in ph}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    def close(a: int, b: int) -> bool:
        if (ph[a] ^ ph[b]).bit_count() > threshold:
            return False
        da, db_ = dh.get(a), dh.get(b)
        if da is not None and db_ is not None:
            return (da ^ db_).bit_count() <= threshold + 2
        return True

    # bucket by pHash byte-bands; only compare within a bucket
    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    hexof = {fid: f"{v:0{HEX}x}" for fid, v in ph.items()}
    for fid, hx in hexof.items():
        for bi in range(_BANDS):
            buckets[(bi, hx[bi * 2:bi * 2 + 2])].append(fid)

    # The pairwise comparisons below are where the time goes on a large case: a
    # bucket holds about n/256 files, so the pairs grow with the square of the
    # case. Compared one pair at a time in Python, one call took 0.9 s on 16,000
    # files and 225 s on 218,000. Each bucket's pairs are now compared together
    # as 64-bit integers; a bucket holding a hash wider than 64 bits keeps the
    # loop. The groups are the connected pairs either way, so the order the
    # pairs are found in does not change them. Progress is per bucket.
    wide = {fid for fid, v in ph.items()
            if v >> 64 or (dh[fid] is not None and dh[fid] >> 64)}
    total_buckets = len(buckets)
    for bi, ids in enumerate(buckets.values(), 1):
        if len(ids) >= 2 and len(ids) <= _MAX_BUCKET:
            if wide.isdisjoint(ids):
                for a, b in _close_pairs(ids, ph, dh, threshold):
                    union(a, b)
            else:
                for i in range(len(ids)):
                    a = ids[i]
                    for j in range(i + 1, len(ids)):
                        b = ids[j]
                        if find(a) != find(b) and close(a, b):
                            union(a, b)
        if progress:
            progress(bi, total_buckets)

    out: dict[int, list[int]] = defaultdict(list)
    for fid in parent:
        out[find(fid)].append(fid)
    return out


def _close_pairs(ids: list[int], ph: dict, dh: dict, threshold: int):
    """Every pair in one bucket that ``_perceptual_groups``' ``close`` accepts:
    pHash within ``threshold`` bits and, when both files have a dHash, dHash
    within ``threshold + 2``. Every value here fits in 64 bits."""
    p = np.array([ph[i] for i in ids], dtype=np.uint64)
    has_d = np.array([dh[i] is not None for i in ids])
    d = np.array([dh[i] or 0 for i in ids], dtype=np.uint64)
    ok = np.bitwise_count(p[:, None] ^ p[None, :]) <= threshold
    ok &= ((np.bitwise_count(d[:, None] ^ d[None, :]) <= threshold + 2)
           | ~(has_d[:, None] & has_d[None, :]))
    rows, cols = np.nonzero(np.triu(ok, 1))
    return [(ids[i], ids[j]) for i, j in zip(rows.tolist(), cols.tolist())]


def cluster_near(db: CaseDB, *, threshold: int = 10, progress=None) -> int:
    """Looser near-duplicate clusters (browsable via the cluster filter)."""
    groups = _perceptual_groups(_rows_for_grouping(db), threshold, progress=progress)

    updates: list[tuple[int | None, int]] = []
    propagate: list[tuple[int, int]] = []
    n = 0
    for root, ids in groups.items():
        if len(ids) < 2:
            updates.append((None, root))
            continue
        n += 1
        for fid in ids:
            updates.append((root, fid))
            propagate.append((root, fid))
    _write_col(db, "cluster_id", updates)
    if propagate:
        with db.lock:
            db.conn.executemany(
                "UPDATE files SET cluster_id=? WHERE stack_id=? AND id!=stack_id",
                propagate)
            db.conn.commit()
    return n


def stack_visual(db: CaseDB, *, threshold: int = 6, progress=None) -> int:
    """Tight "same picture to the eye" stacks.

    Groups exact-stack heads (and unstacked files) whose pHash differs by at most
    ``threshold`` bits and collapses them like exact-dup stacks - but they stay
    distinguishable (a stack whose members don't all share one MD5 is 'visual').
    ``vstack_id`` is set on every member (including files exact-stacked under a
    head).  Returns the number of visual stacks that merge >1 distinct image.

    Videos are left out. A video has the pHash of one picture, so two clips of one
    scene, or a video and a photo of it, look the same here, and a category given
    to the tile of a stack goes to every file in it. Exact copies of a video still
    stack, and ``cluster_near`` still lists videos that look alike.
    """
    videos = {r["id"]: r["vstack_id"] for r in db.conn.execute(
        "SELECT id, vstack_id FROM files WHERE kind = 'video'")}
    rows = [r for r in _rows_for_grouping(db) if r["id"] not in videos]
    groups = _perceptual_groups(rows, threshold, progress=progress)

    # a video an earlier version stacked is taken out again
    updates: list[tuple[int | None, int]] = [(None, i) for i, v in videos.items() if v is not None]
    propagate: list[tuple[int, int]] = []
    n = 0
    for root, ids in groups.items():
        if len(ids) < 2:
            updates.append((None, root))
            continue
        n += 1
        for fid in ids:
            updates.append((root, fid))
            propagate.append((root, fid))
    _write_col(db, "vstack_id", updates)
    if propagate:
        with db.lock:
            db.conn.executemany(
                "UPDATE files SET vstack_id=? WHERE stack_id=? AND id!=stack_id",
                propagate)
            db.conn.commit()
    return n
