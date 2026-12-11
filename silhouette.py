"""Encode a locally supplied BC7 silhouette into the S11.5 UI vector texture."""
from collections import defaultdict
import numpy as np
from PIL import Image
from scipy import ndimage as nd
from scipy.spatial import Delaunay

def clean(mask, size):
    lab, n = nd.label(mask)
    z = np.bincount(lab.ravel())
    z[0] = 0
    return z[lab] >= size


def rdp(pts, eps):
    if len(pts) < 3:
        return pts
    d = pts[-1] - pts[0]
    m = np.sum(d * d)
    x = pts - pts[0]
    proj = np.clip((x * d).sum(1) / max(m, 1e-15), 0, 1)
    er = np.linalg.norm(x - proj[:, None] * d, axis=1)
    k = np.argmax(er)
    if er[k] <= eps:
        return pts[[0, -1]]
    return np.vstack((rdp(pts[:k + 1], eps)[:-1], rdp(pts[k:], eps)))


def outlines(mask, eps):
    mat = np.pad(nd.gaussian_filter(mask.astype(float), 0.65), 1)
    part = (mat[:-1, :-1] > 0.5).astype(int) + 2 * (mat[:-1, 1:] > 0.5) + 4 * (mat[1:, 1:] > 0.5) + 8 * (mat[1:, :-1] > 0.5)
    Y, X = np.where((part > 0) & (part < 15))
    adj = defaultdict(list)
    coords = {}
    for y, x in zip(Y, X):
        vv = [mat[y, x], mat[y, x + 1], mat[y + 1, x + 1], mat[y + 1, x]]
        base = [(x, y), (x + 1, y), (x + 1, y + 1), (x, y + 1)]
        keys = [(x, y, 0), (x + 1, y, 1), (x, y + 1, 0), (x, y, 1)]
        es = []
        for i in range(4):
            j = (i + 1) % 4
            if (vv[i] > 0.5) == (vv[j] > 0.5):
                continue
            k = keys[i]
            es.append(k)
            if k not in coords:
                a = np.array(base[i])
                b = np.array(base[j])
                ft = (0.5 - vv[i]) / (vv[j] - vv[i])
                coords[k] = a + ft * (b - a) - 0.5
        if len(es) == 4:
            pairs = [es[:2], es[2:]] if (sum(vv) / 4 > 0.5) == (part[y, x] == 5) else [[es[0], es[3]], [es[1], es[2]]]
        else:
            assert len(es) == 2
            pairs = [es]
        for k, l in pairs:
            adj[k].append(l)
            adj[l].append(k)
    loops = []
    while adj:
        first = next(iter(adj))
        cur = first
        old = None
        poly = []
        while True:
            neighbors = adj.pop(cur)
            assert len(neighbors) == 2
            poly.append(coords[cur])
            nx = neighbors[0] if neighbors[0] != old else neighbors[1]
            old, cur = (cur, nx)
            if cur == first:
                break
        pp = np.asarray(poly)
        cut = np.argmax(np.sum((pp - pp[0]) ** 2, axis=1))
        a = rdp(pp[:cut + 1], eps)
        b = rdp(np.vstack((pp[cut:], pp[:1])), eps)
        pts = np.vstack((a[:-1], b))
        area = abs(np.sum(pts[:-1, 0] * pts[1:, 1] - pts[1:, 0] * pts[:-1, 1])) * 0.5
        if len(pts) >= 4 and area >= 4:
            loops.append(pts)
    return loops


def edge_bank(A, groups, res):
    allseg = []
    counts = []
    for k, polys in enumerate(groups):
        seg = np.vstack([np.hstack((p[:-1], p[1:])) for p in polys]) / res - 0.5
        seg = seg.astype('float16').astype(float)
        x1, y1, x2, y2 = seg.T
        lo = np.minimum(seg[:, :2], seg[:, 2:])
        hi = np.maximum(seg[:, :2], seg[:, 2:])
        start = len(allseg)
        for y in range(16):
            for x in range(16):
                X = x / 16 - 0.5
                Y = y / 16 - 0.5
                with np.errstate(invalid='ignore', divide='ignore'):
                    cr = ((y1 > Y) != (y2 > Y)) & (x1 + (Y - y1) * (x2 - x1) / (y2 - y1) > X)
                near = (hi[:, 0] >= X - 1e-06) & (lo[:, 0] <= X + 1 / 16 + 1e-06) & (hi[:, 1] >= Y - 1e-06) & (lo[:, 1] <= Y + 1 / 16 + 1e-06)
                pick = seg[near]
                A[y, x + k // 2 * 16, 2 * (k % 2):2 * (k % 2) + 2] = [len(allseg), 2 * len(pick) + int(cr.sum() % 2)]
                allseg.extend(pick)
        counts.append(len(allseg) - start)
    if len(allseg) <= 2048:
        A[16:32].reshape(-1, 4)[:len(allseg)] = allseg
    return counts


def filltri(A, points, colors, simp):
    ntr = len(simp)
    assert ntr < 1024
    sign0 = 1
    uv = points[simp].astype('float16').astype(float)
    a = uv[:, 1] - uv[:, 0]
    b = uv[:, 2] - uv[:, 0]
    cross = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    simp = np.array(simp)
    flip = cross * sign0 < 0
    simp[flip] = simp[flip][:, [0, 2, 1]]
    uv = points[simp].astype('float16').astype(float)
    ac = A[32:48].reshape(-1, 2, 4)
    ac[:ntr, 0, :2] = uv[:, 0]
    ac[:ntr, 0, 2:] = uv[:, 1]
    ac[:ntr, 1, :2] = uv[:, 2]
    for i, o in enumerate((48, 56, 64)):
        A[o:o + 8].reshape(-1, 4)[:ntr] = colors[simp[:, i]]
    imin = uv.min(1)
    imax = uv.max(1)
    rows = []
    for y in range(16):
        for x in range(16):
            lo = np.array([x / 16 - 0.5, y / 16 - 0.5])
            hi = lo + 1 / 16
            sel = np.flatnonzero((imax >= lo - 1e-06).all(1) & (imin <= hi + 1e-06).all(1))
            take = np.ones(len(sel), bool)
            tri = uv[sel]
            for e in range(3):
                v = tri[:, (e + 1) % 3] - tri[:, e]
                nv = np.stack((-v[:, 1], v[:, 0]), axis=1)
                pr = (tri * nv[:, None, :]).sum(2)
                rc = ((lo + hi) * 0.5 * nv).sum(1)
                radius = (np.abs(nv) * (hi - lo) * 0.5).sum(1)
                take &= (pr.max(1) >= rc - radius - 1e-07) & (pr.min(1) <= rc + radius + 1e-07)
            sel = sel[take]
            A[y, 32 + x, :2] = [len(rows), len(sel)]
            padded = np.pad(sel, (0, -len(sel) % 4))
            rows.extend(padded.reshape(-1, 4))
    assert len(rows) <= 1024, len(rows)
    A[72:80].reshape(-1, 4)[:len(rows)] = rows
    return len(rows)


def color_mesh(img, mask, white):
    n = len(mask)
    Z = img.copy()
    ctx = mask & ~white
    near = nd.distance_transform_edt(~ctx, return_distances=False, return_indices=True)
    rgb = Z[:, :, :3].copy()
    rgb[~ctx] = rgb[tuple(near)][~ctx]
    Z[:, :, :3] = rgb
    am = nd.distance_transform_edt(~mask, return_distances=False, return_indices=True)
    Z[:, :, 3][~mask] = Z[:, :, 3][tuple(am)][~mask]
    y, x = np.mgrid[:n, :n]
    take = ctx & (x % 3 == 1) & (y % 3 == 1)
    yp, xp = np.where(take)
    samples = np.c_[xp + 0.5, yp + 0.5] / n - 0.5
    dist = nd.distance_transform_edt(~mask)
    vertices = [[i, j] for i in np.linspace(-0.501, 0.501, 15) for j in np.linspace(-0.501, 0.501, 15) if dist[int(np.clip((j + 0.5) * n, 0, n - 1)), int(np.clip((i + 0.5) * n, 0, n - 1))] < 11 or (abs(i) > 0.5 and abs(j) > 0.5)]
    for v in (*outlines(mask, 2.2), *outlines(white, 0.9)):
        vertices.extend(v[:-1] / n - 0.5)
    points = np.unique(np.asarray(vertices).round(7), axis=0)

    def colors(p):
        ij = np.clip(np.rint((p + 0.5) * n - 0.5).astype(int), 0, n - 1)
        return Z[ij[:, 1], ij[:, 0]]
    for it in range(15):
        triang = Delaunay(points)
        v = colors(points)
        ix = triang.find_simplex(samples)
        assert np.all(ix >= 0)
        co = triang.transform[ix]
        b = np.einsum('nij,nj->ni', co[:, :2], samples - co[:, 2])
        ws = np.c_[b, 1 - b.sum(1)]
        calc = np.einsum('ni,nij->nj', ws, v[triang.simplices[ix]])
        tar = img[yp, xp]
        loss = np.max(np.abs(calc[:, :3] * calc[:, 3:4] - tar[:, :3] * tar[:, 3:4]), 1) + 0.4 * np.abs(calc[:, 3] - tar[:, 3])
        if len(points) >= 505:
            break
        chosen = []
        for k in np.argsort(-loss):
            if loss[k] < 0.045:
                break
            pt = samples[k]
            if np.min(np.sum((points - pt) ** 2, axis=1)) < (1.1 / n) ** 2 or any((np.sum((q - pt) ** 2) < (8 / n) ** 2 for q in chosen)):
                continue
            chosen.append(pt)
            if len(chosen) >= min(38, 505 - len(points)):
                break
        if not chosen:
            break
        points = np.vstack((points, chosen))
    assert len(points) <= 515, (len(points), 'too many vertices')
    triang = Delaunay(points)
    return (points, colors(points), triang.simplices)


def fit(A, img, mask, white, points, simp):
    n = len(img)
    yy, xx = np.where(mask)
    xy = np.c_[(xx + 0.5) / n - 0.5, (yy + 0.5) / n - 0.5]
    dt = Delaunay(points)
    assert np.array_equal(dt.simplices, simp)
    idx = dt.find_simplex(xy)
    order = np.argsort(idx)
    sidx = idx[order]
    cut = np.searchsorted(sidx, np.arange(len(simp) + 1))
    tr = A[32:48].reshape(-1, 2, 4)
    co = [A[o:o + 8].reshape(-1, 4) for o in (48, 56, 64)]
    edge = nd.binary_dilation(white, iterations=1)
    for i in range(len(simp)):
        o = order[cut[i]:cut[i + 1]]
        if not len(o):
            continue
        verts = np.stack([tr[i, 0, :2], tr[i, 0, 2:], tr[i, 1, :2]])
        cxy = xy[o] - verts[0]
        M = verts[1:] - verts[0]
        if abs(np.linalg.det(M)) < 1e-12:
            continue
        b = cxy @ np.linalg.inv(M)
        B = np.c_[1 - b.sum(1), b]
        tone = img[yy[o], xx[o]]
        light = edge[yy[o], xx[o]]
        prior = np.stack([v[i] for v in co])
        result = prior.copy()
        for h in range(4):
            weight = ~light * np.maximum(0.025, tone[:, 3]) ** 2 if h < 3 else np.ones(len(o))
            if weight.sum() < 0.3:
                continue
            orig = weight.copy()
            tar = tone[:, h]
            strength = max(0.03, min(1, weight.sum() * 0.001))
            obs = prior[:, h]
            for it in range(3):
                xB = B.T * weight
                mat = xB @ B + strength * np.eye(3)
                rhs = xB @ tar + strength * obs
                xx0 = np.linalg.solve(mat, rhs)
                if np.any((xx0 < 0) | (xx0 > 1)):
                    from scipy.optimize import lsq_linear
                    L = np.linalg.cholesky(mat).T
                    xx0 = lsq_linear(L, np.linalg.solve(L.T, rhs), bounds=(0, 1), tol=1e-05, method='bvls').x
                err = np.abs(B @ xx0 - tar)
                weight = orig * np.minimum(1, 0.075 / (err + 1e-05))
            result[:, h] = xx0
        for k in range(3):
            co[k][i] = np.clip(result[k], 0, 1)


def render(source):
    """Create the contour, triangle colors and per-tile lookup from the user's original pixels."""
    if len(source) < 2048 * 2048:
        raise ValueError("Incomplete 2048 px BC7 image")
    size = 512
    bitmap = Image.frombytes("RGBA", (2048, 2048), source[:2048 * 2048], "bcn", 7)
    img = np.asarray(bitmap.resize((size, size), Image.Resampling.LANCZOS)).astype(float) / 255
    mask = clean(img[:, :, 3] > .028, 12)
    white = clean((img[:, :, :3].min(2) > .67) & (img[:, :, 3] > .42), 4)
    left = np.maximum.accumulate(mask, axis=1)
    for tolerance in (1, 1.2, 1.4, 1.7, 2, 2.5):
        atlas = np.zeros((128, 128, 4), dtype=float)
        atlas[0, 64, :2] = [1.2001953125, 1.150390625]
        atlas[:16, 48:64, 1:] = 1
        layers = [(left, 1.25), (mask, 1.15), (mask, .62), (white, .57)]
        contours = [outlines(layer, epsilon * tolerance) for layer, epsilon in layers]
        if sum(edge_bank(atlas, contours, size)) <= 2048:
            break
    else:
        raise ValueError("Contour table exceeds available slots")
    color = np.median(img[mask & ~white & (img[:, :, 3] > .94), :3], axis=0)
    atlas[0, 64, 3] = color[0]
    atlas[0, 65, :2] = color[1:]
    points, colors, triangles = color_mesh(img, mask, white)
    filltri(atlas, points, colors, triangles)
    fit(atlas, img, mask, white, points, triangles)
    if not np.isfinite(atlas).all():
        raise ValueError("Non-finite vector data")
    return atlas.astype("<f2").tobytes()
