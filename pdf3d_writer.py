# -*- coding: utf-8 -*-
"""3D PDF の中身を作る（Rhino を使わない部分。export_3dpdf.py から使う）

部品の渡し方（u3d_bytes）:
  groups = [(まとまりの名前, [(部品の名前, [(色, 頂点, 法線, 三角形), ...]), ...]), ...]
  色は (r, g, b) 0〜255。頂点・法線は [(x, y, z), ...] で同じ番号どうしが対。三角形は [(a, b, c), ...]
形のデータは U3D（ECMA-363）の無圧縮の書き方で書く。
"""
import math
import struct
import zlib

VIEWS = (("正面", (0, 1, 0), (0, 0, 1)), ("上面", (0, 0, -1), (0, 1, 0)), ("等角", (1, 1, -1), (0, 0, 1)))
FIRST_VIEW = 2  # 開いたときの向き（等角）


# ---------- U3D ----------
def _u32(v):
    return struct.pack("<I", v)


def _f32(v):
    return struct.pack("<f", v)


def _s(text):
    b = text.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def _pad(b):
    return b + b"\0" * ((4 - len(b) % 4) % 4)


def _block(btype, data):
    return _u32(btype) + _u32(len(data)) + _u32(0) + _pad(data)


_IDENT = struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)


def _chain(name, ctype, mods):
    return _block(0xFFFFFF14, _pad(_s(name) + _u32(ctype) + _u32(0)) + _u32(len(mods)) + b"".join(mods))


def _group_node(name):
    return _chain(name, 0, [_block(0xFFFFFF21, _s(name) + _u32(1) + _s("") + _IDENT)])


def _model_node(name, parent, res, shaders):
    node = _s(name) + _u32(1) + _s(parent) + _IDENT + _s(res) + _u32(3)
    shade = _s(name) + _u32(1) + _u32(1) + _u32(len(shaders))
    for sh in shaders:
        shade += _u32(1) + _s(sh)
    return _chain(name, 0, [_block(0xFFFFFF22, node), _block(0xFFFFFF45, shade)])


def _mesh_decl(res, nf, nv, nshade):
    d = _s(res) + _u32(0) + _u32(0) + _u32(nf) + _u32(nv) + _u32(nv) + _u32(0) * 3 + _u32(nshade)
    for k in range(nshade):
        d += _u32(0) + _u32(0) + _u32(k)
    d += _u32(nv) * 2 + _u32(300) * 3 + _f32(0.01) * 5 + _f32(0.9) + _f32(0.5) + _f32(0.985) + _u32(0)
    return _chain(res, 1, [_block(0xFFFFFF31, d)])


def _mesh_cont(res, verts, norms, tris):
    d = _s(res) + _u32(0) + _u32(len(tris)) + _u32(len(verts)) + _u32(len(norms)) + _u32(0) * 3
    d += b"".join(struct.pack("<3f", *p) for p in verts)
    d += b"".join(struct.pack("<3f", *n) for n in norms)
    d += b"".join(struct.pack("<7I", k, a, a, b, b, c, c) for k, a, b, c in tris)
    return _block(0xFFFFFF3B, d)


def _shader(name, mat):
    return _block(0xFFFFFF53, _s(name) + _u32(1) + _f32(0) + _u32(0x617) + _u32(0x605) + _u32(1) + _u32(0) + _u32(0) + _s(mat))


def _material(name, rgb):
    r, g, b = [c / 255.0 for c in rgb]
    d = _s(name) + _u32(0x3F) + struct.pack("<3f", r * 0.5, g * 0.5, b * 0.5) + struct.pack("<3f", r, g, b)
    d += _f32(0.25) * 3 + _f32(0) * 3 + _f32(0.1) + _f32(1.0)
    return _block(0xFFFFFF54, d)


def u3d_bytes(groups):
    colors = {}
    for _, parts in groups:
        for _, chunks in parts:
            for ch in chunks:
                colors.setdefault(tuple(ch[0]), len(colors))
    decl = [_group_node(g) for g, _ in groups]
    meshes = []
    for g, parts in groups:
        for name, chunks in parts:
            res = "M{}".format(len(meshes))
            decl.append(_model_node(name, g, res, ["S{}".format(colors[tuple(ch[0])]) for ch in chunks]))
            verts, norms, tris = [], [], []
            for k, (_, v, n, t) in enumerate(chunks):
                off = len(verts)
                verts.extend(v)
                norms.extend(n)
                tris.extend((k, a + off, b + off, c + off) for a, b, c in t)
            meshes.append((res, verts, norms, tris, len(chunks)))
    decl += [_mesh_decl(res, len(t), len(v), ns) for res, v, n, t, ns in meshes]
    order = sorted(colors.items(), key=lambda kv: kv[1])
    decl += [_shader("S{}".format(k), "C{}".format(k)) for _, k in order]
    decl += [_material("C{}".format(k), rgb) for rgb, k in order]
    cont = [_mesh_cont(res, v, n, t) for res, v, n, t, _ in meshes]
    body_decl, body_cont = b"".join(decl), b"".join(cont)
    decl_size = 36 + len(body_decl)  # 見出しの箱（12 + 24 バイト）を含む
    head = _block(0x00443355, _u32(0) + _u32(0x4) + _u32(decl_size) + struct.pack("<Q", decl_size + len(body_cont)) + _u32(106))
    return head + body_decl + body_cont


# ---------- 部品の名前 ----------
def name_parts(items):
    named = []
    for kind, model, size, key in items:
        base = model or ("{} {}".format(kind, size).strip() if size else "") or "名前なし"
        named.append((kind or "分類なし", base, key))
    named.sort(key=lambda x: (x[0], x[1]))
    count, groups = {}, []
    for group, base, key in named:
        count[base] = count.get(base, 0) + 1
        if not groups or groups[-1][0] != group:
            groups.append((group, []))
        groups[-1][1].append(("{} ({})".format(base, count[base]), key))
    return groups


# ---------- 向き ----------
def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _unit(a):
    n = math.sqrt(sum(v * v for v in a))
    return [v / n for v in a]


def bounds(groups):
    lo, hi = [float("inf")] * 3, [float("-inf")] * 3
    for _, parts in groups:
        for _, chunks in parts:
            for _, verts, _, _ in chunks:
                for i in range(3):
                    lo[i] = min(lo[i], min(p[i] for p in verts))
                    hi[i] = max(hi[i], max(p[i] for p in verts))
    return lo, hi


def views(lo, hi):
    c = [(lo[i] + hi[i]) / 2.0 for i in range(3)]
    r = max(math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3))) / 2.0, 1.0)
    d = r / math.sin(math.radians(15)) * 1.1   # 視野 30 度に全体が収まる距離
    out = []
    for name, fwd, up in VIEWS:
        z = _unit(fwd)            # 画面の奥
        x = _unit(_cross(z, up))  # 画面の右
        y = _cross(z, x)          # 画面の下
        out.append((name, x + y + z + [c[i] - z[i] * d for i in range(3)], d))
    return out


# ---------- PDF ----------
PAGE = {"横": (842, 595), "縦": (595, 842)}   # A4（pt）
FONT = "KozGoPr6N-Medium"
POSTER = "3D を表示するには、ここをクリックしてください"
BOM_TITLE = "部品表（表示中の部品のみ）"
NO_BOM = "部品の情報（分類・サイズ・メーカ・型番）が入った部品はありません"
ROW_H, FONT_SIZE = 13, 8
WEIGHTS = {"分類": 14, "サイズ": 14, "メーカ": 10, "型番": 18, "個数": 5, "材質": 9, "切断長さ(mm)": 10,
           "合計長さ(mm)": 10, "ライン番号": 9, "本数": 5, "合計長さ(m)": 9}


def _hex(text):
    return "<" + text.encode("utf-16-be").hex().upper() + ">"


def _pstr(text):
    return "<FEFF" + text.encode("utf-16-be").hex().upper() + ">"


def _text(x, y, size, text):
    return "BT /F1 %g Tf %.1f %.1f Td %s Tj ET" % (size, x, y, _hex(text))


def text_width(text, size):
    """半角（ASCII）は 0.5 文字、それ以外は 1 文字の幅とみる（/W [1 95 500] と同じ）"""
    return sum(0.5 if 0x20 <= ord(ch) < 0x7F else 1.0 for ch in text) * size


def fit(text, width, size):
    if text_width(text, size) <= width:
        return text
    while text and text_width(text + "…", size) > width:
        text = text[:-1]
    return text + "…"


class _Doc:
    def __init__(self):
        self.objs = []

    def new(self):
        self.objs.append(None)
        return len(self.objs)

    def put(self, n, body, stream=None):
        if stream is not None:
            body = "<< %s /Length %d >>" % (body, len(stream))
        self.objs[n - 1] = (body, stream)

    def add(self, body, stream=None):
        n = self.new()
        self.put(n, body, stream)
        return n

    def bytes(self, root):
        out, offs = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), []
        for i, (body, stream) in enumerate(self.objs, 1):
            offs.append(len(out))
            out += ("%d 0 obj\n" % i).encode("ascii") + body.encode("latin-1")
            if stream is not None:
                out += b"\nstream\n" + stream + b"\nendstream"
            out += b"\nendobj\n"
        xref = len(out)
        out += ("xref\n0 %d\n0000000000 65535 f \n" % (len(offs) + 1)).encode("ascii")
        out += "".join("%010d 00000 n \n" % o for o in offs).encode("ascii")
        out += ("trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offs) + 1, root, xref)).encode("ascii")
        return bytes(out)


def _page_3d(doc, parent, res, size, u3d, view_list, title):
    W, H = size
    page = doc.new()
    r = (20, 70, W - 20, H - 40)
    rw, rh = r[2] - r[0], r[3] - r[1]
    poster = "0.95 0.95 0.95 rg 0 0 %d %d re f 0.2 0.2 0.2 rg %s" % (rw, rh, _text(20, rh / 2.0, 14, POSTER))
    ap = doc.add("/Type /XObject /Subtype /Form /BBox [0 0 %d %d] /Resources %s" % (rw, rh, res), poster.encode("ascii"))
    va = " ".join(
        "<< /Type /3DView /XN %s /IN %s /MS /M /C2W [%s] /CO %.3f /P << /Subtype /P /FOV 30 /PS /Min >> "
        "/BG << /Type /3DBG /C [1 1 1] >> /RM << /Type /3DRenderMode /Subtype /SolidOutline >> "
        "/LS << /Type /3DLightingScheme /Subtype /CAD >> >>" % (_pstr(n), _pstr(n), " ".join("%.6f" % v for v in m), d)
        for n, m, d in view_list)
    s3d = doc.add("/Type /3D /Subtype /U3D /Filter /FlateDecode /DV %d /VA [%s]" % (FIRST_VIEW, va), zlib.compress(u3d))
    annot = doc.add("<< /Type /Annot /Subtype /3D /P %d 0 R /F 4 /Rect [%d %d %d %d] /Contents %s /3DD %d 0 R "
                    "/3DA << /A /PO /DIS /I >> /AP << /N %d 0 R >> >>" % ((page,) + r + (_pstr("3D モデル"), s3d, ap)))
    content, links = ["0 0 0 rg", _text(30, H - 28, 12, fit(title, W - 60, 12))], []
    for i, (n, _, _) in enumerate(view_list):
        x0, y0 = 30 + i * 130, 20
        content.append("0.92 0.94 0.97 rg 0.4 0.45 0.55 RG 1 w %d %d 110 35 re B 0 0 0 rg" % (x0, y0))
        content.append(_text(x0 + 14, y0 + 12, 13, n))
        links.append(doc.add("<< /Type /Annot /Subtype /Link /P %d 0 R /Rect [%d %d %d %d] /Border [0 0 0] "
                             "/A << /S /GoTo3DView /TA %d 0 R /V %d >> >>" % (page, x0, y0, x0 + 110, y0 + 35, annot, i)))
    c = doc.add("", "\n".join(content).encode("ascii"))
    doc.put(page, "<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R /Resources %s /Annots [%s] >>"
            % (parent, W, H, c, res, " ".join("%d 0 R" % a for a in [annot] + links)))
    return page


def _widths(head, total):
    w = [WEIGHTS.get(h, 10) for h in head]
    return [total * v / float(sum(w)) for v in w]


def bom_lines(bom, W):
    head, body, thead, tbody = bom
    if not body:
        return [("label", NO_BOM)]
    w1 = _widths(head, W - 40)
    lines = [("head", head, w1)] + [("row", r, w1) for r in body]
    if tbody:
        w2 = _widths(thead, W - 40)
        lines += [("gap",), ("label", "長さの合計"), ("head", thead, w2)] + [("row", r, w2) for r in tbody]
    return lines


def paginate(lines, per_page):
    pages, cur, head = [], [], None
    for ln in lines:
        if ln[0] == "head":
            head = ln
        need = 2 if ln[0] == "head" else 1   # 見出しだけがページの最後に残らないように
        if cur and len(cur) + need > per_page:
            pages.append(cur)
            cur = [head] if ln[0] == "row" and head else []
        if ln[0] == "gap" and not cur:
            continue
        cur.append(ln)
    if cur:
        pages.append(cur)
    return pages


def _bom_content(lines, W, H, heading):
    out = ["0 0 0 rg", _text(20, H - 28, 11, fit(heading, W - 40, 11))]
    y = H - 50
    for ln in lines:
        if ln[0] == "label":
            out.append("0 0 0 rg " + _text(20, y - 10, 9, ln[1]))
        elif ln[0] in ("head", "row"):
            cells, widths = ln[1], ln[2]
            if ln[0] == "head":
                out.append("0.88 0.9 0.93 rg 20 %.1f %.1f %d re f" % (y - ROW_H, sum(widths), ROW_H))
            out.append("0.6 0.6 0.6 RG 0.4 w 20 %.1f m %.1f %.1f l S 0 0 0 rg" % (y - ROW_H, 20 + sum(widths), y - ROW_H))
            x = 20.0
            for cell, w in zip(cells, widths):
                t = fit("" if cell is None else str(cell), w - 4, FONT_SIZE)
                if t:
                    out.append(_text(x + 2, y - ROW_H + 3.5, FONT_SIZE, t))
                x += w
        y -= ROW_H
    return "\n".join(out)


def pdf_bytes(u3d, view_list, title, orientation, bom, bom_title=BOM_TITLE):
    W, H = PAGE[orientation]
    doc = _Doc()
    cat, pages = doc.new(), doc.new()
    desc = doc.add("<< /Type /FontDescriptor /FontName /%s /Flags 4 /FontBBox [-149 -374 1254 1008] /ItalicAngle 0 "
                   "/Ascent 880 /Descent -120 /CapHeight 742 /StemV 116 >>" % FONT)
    cid = doc.add("<< /Type /Font /Subtype /CIDFontType0 /BaseFont /%s /CIDSystemInfo << /Registry (Adobe) "
                  "/Ordering (Japan1) /Supplement 6 >> /FontDescriptor %d 0 R /DW 1000 /W [1 95 500] >>" % (FONT, desc))
    font = doc.add("<< /Type /Font /Subtype /Type0 /BaseFont /%s-UniJIS-UTF16-H /Encoding /UniJIS-UTF16-H "
                   "/DescendantFonts [%d 0 R] >>" % (FONT, cid))
    res = "<< /Font << /F1 %d 0 R >> >>" % font
    kids = [_page_3d(doc, pages, res, (W, H), u3d, view_list, title)]
    bom_pages = paginate(bom_lines(bom, W), int((H - 75) / ROW_H))
    for i, lines in enumerate(bom_pages):
        heading = "{}　{}　{}/{}".format(bom_title, title, i + 1, len(bom_pages))
        c = doc.add("", _bom_content(lines, W, H, heading).encode("ascii"))
        kids.append(doc.add("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R /Resources %s >>"
                            % (pages, W, H, c, res)))
    doc.put(pages, "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join("%d 0 R" % k for k in kids), len(kids)))
    doc.put(cat, "<< /Type /Catalog /Pages %d 0 R >>" % pages)
    return doc.bytes(cat)
