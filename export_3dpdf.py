#! python3
# -*- coding: utf-8 -*-
"""図面全体の配管を 3D PDF に書き出す。
1 ページ目：Acrobat で回して見られる 3D（左の一覧は 分類 ＞ 型番、下に「正面」「上面」「等角」のボタン）
2 ページ目から：部品表（画面に見えている部品だけを、部品表ボタンの CSV と同じ数え方で数える）

使い方: 押すと（分解図があれば、初めに「図面全体」「分解図だけ」を選ぶ）A4 横・縦を選ぶ → 保存先を選ぶ → 書き出して PDF を開く。
見る人の Acrobat では 3D の再生をオンにしておく（Ctrl+K →「3D とマルチメディア」→「3D コンテンツの再生を有効にする」）。
入れない物: 隠した物、非表示のレイヤの物、線・文字・札、「つなぎ忘れの口」「ぶつかり」「食い違い」のレイヤの物。
"""
import datetime
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
import System

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402  グループを 1 つの部品にまとめる処理を共用する
import line_number as ln  # noqa: E402  札や印のレイヤの一覧を共用する
import check_open_ports as cop  # noqa: E402  分解図のレイヤの判定を共用する
import export_bom as eb  # noqa: E402  部品表の数え方を共用する
import pdf3d_writer as pw  # noqa: E402
import explode_logic as el  # noqa: E402
import explode_view as ev  # noqa: E402  分解図の名前の一覧を共用する

STICKY = "rhino9_3dpdf_orientation"
CHOICES = ["A4 横", "A4 縦"]
SCOPES = ["図面全体", "分解図だけ"]
# 3D に入れる物の種類（面・ポリサーフェス・メッシュ・ブロック・SubD・押し出し）
SOLID_TYPES = (8, 16, 32, 4096, 262144, 1073741824)


def layer_shown(doc, index):
    """レイヤと、その親のレイヤがすべて表示されているか"""
    layer = doc.Layers[index]
    while layer is not None:
        if not layer.IsVisible:
            return False
        if layer.ParentLayerId == System.Guid.Empty:
            return True
        layer = doc.Layers.FindId(layer.ParentLayerId)
    return True


def visible_ids(doc):
    st = Rhino.DocObjects.ObjectEnumeratorSettings()
    st.NormalObjects, st.LockedObjects, st.HiddenObjects = True, True, False
    st.IncludeLights, st.IncludeGrips = False, False
    out = []
    for obj in doc.Objects.GetObjectList(st):
        layer = rs.ObjectLayer(obj.Id)
        if rs.ObjectType(obj.Id) not in SOLID_TYPES or layer in ln.NOT_PARTS or cop.is_explode_layer(layer):
            continue
        if layer_shown(doc, obj.Attributes.LayerIndex):
            out.append(obj.Id)
    return out


def view_ids(doc, name):
    """分解図の立体（レイヤを隠していても入れる）"""
    index = doc.Layers.FindByFullPath("{}::{}::立体".format(cop.EXPLODE, name), -1)
    if index < 0:
        return []
    return [o.Id for o in doc.Objects.FindByLayer(doc.Layers[index]) or [] if rs.ObjectType(o.Id) in SOLID_TYPES]


def collect_parts(ids):
    """グループはまとめて 1 部品にする（見えている物だけ）"""
    shown = set(str(i) for i in ids)
    seen, parts = set(), []
    for oid in ids:
        if str(oid) in seen:
            continue
        members = [i for i in cp.part_ids(oid) if str(i) in shown]
        seen.update(str(i) for i in members)
        parts.append(members)
    return parts


def label(ids, key):
    for i in ids:
        v = rs.GetUserText(i, key)
        if v:
            return v
    return ""


def mesh_params(doc):
    return doc.GetMeshingParameters(doc.MeshingParameterStyle)


def color_of(doc, obj, parent=None):
    """表示の色。ブロックの中の「親の色」の物は、ブロックの色（parent）にする"""
    a = obj.Attributes
    if a.ColorSource == Rhino.DocObjects.ObjectColorSource.ColorFromParent and parent is not None:
        return parent
    if a.ColorSource == Rhino.DocObjects.ObjectColorSource.ColorFromMaterial:
        c = obj.GetMaterial(True).DiffuseColor
    else:
        c = a.DrawColor(doc)
    return (c.R, c.G, c.B)


def object_meshes(doc, obj, mp, parent=None):
    """1 つの物を [(色, Mesh), ...] にする。面ごとの色があれば面ごとに分ける"""
    base = color_of(doc, obj, parent)
    if isinstance(obj, Rhino.DocObjects.InstanceObject):
        out = []
        for sub in obj.GetSubObjects() or []:
            out += object_meshes(doc, sub, mp, base)
        return out
    geo = obj.Geometry
    if isinstance(geo, Rhino.Geometry.Mesh):
        return [(base, geo)]
    if isinstance(geo, Rhino.Geometry.SubD):
        m = Rhino.Geometry.Mesh.CreateFromSubD(geo, 3)
        return [(base, m)] if m else []
    if isinstance(geo, (Rhino.Geometry.Extrusion, Rhino.Geometry.Surface)):
        geo = geo.ToBrep()
    if not isinstance(geo, Rhino.Geometry.Brep):
        return []
    meshes = list(Rhino.Geometry.Mesh.CreateFromBrep(geo, mp) or [])
    if len(meshes) != geo.Faces.Count:
        return [(base, m) for m in meshes]
    out = []
    for f, m in zip(geo.Faces, meshes):
        pc = f.PerFaceColor
        out.append((base if pc.IsEmpty or pc.A == 0 else (pc.R, pc.G, pc.B), m))
    return out


def part_chunks(doc, ids, mp):
    """1 部品の三角形を色ごとにまとめる: [(色, 頂点, 法線, 三角形), ...]"""
    by = {}
    for oid in ids:
        for rgb, mesh in object_meshes(doc, doc.Objects.FindId(oid), mp):
            if mesh is None or mesh.Faces.Count == 0:
                continue
            m = mesh.DuplicateMesh()
            m.Faces.ConvertQuadsToTriangles()
            m.Normals.ComputeNormals()
            m.Compact()
            v, n, t = by.setdefault(rgb, ([], [], []))
            off = len(v)
            v.extend((p.X, p.Y, p.Z) for p in m.Vertices)
            n.extend((q.X, q.Y, q.Z) for q in m.Normals)
            t.extend((f.A + off, f.B + off, f.C + off) for f in m.Faces)
    return [(rgb, v, n, t) for rgb, (v, n, t) in by.items()]


def make_groups(doc, parts, mp):
    """u3d に渡すまとまりを作る。(まとまり, 3D にできなかった部品の名前)"""
    items = [(label(ids, "分類"), label(ids, "型番"), label(ids, "サイズ"), k) for k, ids in enumerate(parts)]
    groups, skipped, done = [], [], 0
    for g, members in pw.name_parts(items):
        out = []
        for name, k in members:
            done += 1
            if done % 20 == 0 or done == len(parts):
                print("部品を読み取り中 {}/{}".format(done, len(parts)))
                Rhino.RhinoApp.Wait()
            chunks = part_chunks(doc, parts[k], mp)
            if chunks:
                out.append((name, chunks))
            else:
                skipped.append(name)
        if out:
            groups.append((g, out))
    return groups, skipped


def build_pdf(doc, orientation, title, ids=None, bom_title=pw.BOM_TITLE):
    if ids is None:
        ids = visible_ids(doc)
    groups, skipped = make_groups(doc, collect_parts(ids), mesh_params(doc))
    if not groups:
        return None
    head, body, thead, tbody, _ = eb.bom_table(ids)
    head = ["個数" if h == "Count" else h for h in head]
    u3d = pw.u3d_bytes(groups)
    data = pw.pdf_bytes(u3d, pw.views(*pw.bounds(groups)), title, orientation, (head, body, thead, tbody),
                        bom_title=bom_title)
    return data, sum(len(ps) for _, ps in groups), skipped


def title_of(doc, today, view=None):
    base = os.path.splitext(doc.Name)[0] if doc.Name else "無題"
    return "{}　{}　{}".format(base, view, today) if view else "{}　{}".format(base, today)


def default_target(doc, view=None):
    tail = "_" + el.safe_filename(view) if view else ""
    if doc.Path:
        return os.path.splitext(doc.Path)[0] + tail + ".pdf"
    return os.path.join(os.path.expanduser("~"), "Documents", "3D図面" + tail + ".pdf")


def write_file(path, data):
    """一時ファイルに書いてから置き換える。置き換えられなければ前の PDF はそのまま"""
    tmp = path + ".tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        return True
    except OSError as e:
        print(e)
        if os.path.exists(tmp):
            os.remove(tmp)
        return False


def ask_scope():
    """書き出す物：("全体", None) / ("分解図", 名前)。取り消しは None。分解図が無ければ聞かずに全体"""
    names = ev.view_names()
    if not names:
        return ("全体", None)
    pick = Rhino.UI.Dialogs.ShowListBox("3D PDF", "書き出す物を選んでください", SCOPES, SCOPES[0])
    if pick is None:
        return None
    if pick == SCOPES[0]:
        return ("全体", None)
    view = Rhino.UI.Dialogs.ShowListBox("3D PDF", "書き出す分解図を選んでください", names, names[0])
    return ("分解図", view) if view else None


def ask_orientation():
    pick = Rhino.UI.Dialogs.ShowListBox("3D PDF", "紙の向きを選んでください", CHOICES, sc.sticky.get(STICKY, CHOICES[0]))
    if pick is None:
        return None
    sc.sticky[STICKY] = pick
    return "横" if pick == CHOICES[0] else "縦"


def ask_path(doc, view=None):
    target = default_target(doc, view)
    dialog = Rhino.UI.SaveFileDialog()
    dialog.Filter = "PDF (*.pdf)|*.pdf"
    dialog.Title = "3D PDF の保存先"
    dialog.InitialDirectory = os.path.dirname(target)
    dialog.FileName = os.path.basename(target)
    if not dialog.ShowDialog():
        return None
    path = dialog.FileName
    return path if path.lower().endswith(".pdf") else path + ".pdf"


def main():
    doc = sc.doc
    scope = ask_scope()
    if scope is None:
        return
    view = scope[1]
    orientation = ask_orientation()
    if not orientation:
        return
    path = ask_path(doc, view)
    if not path:
        return
    today = datetime.date.today().strftime("%Y-%m-%d")
    if view:
        result = build_pdf(doc, orientation, title_of(doc, today, view), view_ids(doc, view),
                           "部品表（分解図：{}）".format(view))
    else:
        result = build_pdf(doc, orientation, title_of(doc, today))
    if result is None:
        rs.MessageBox("書き出せる立体がありません。", 0, "3D PDF")
        return
    data, count, skipped = result
    if not write_file(path, data):
        rs.MessageBox("PDF を閉じてからもう一度押してください。\n" + path, 0, "3D PDF")
        return
    msg = "部品 {} 個を書き出しました。\n{}".format(count, path)
    if skipped:
        msg += "\n\n3D にできなかったので飛ばした部品: " + "、".join(skipped)
    print(msg)
    rs.MessageBox(msg, 0, "3D PDF")
    os.startfile(path)


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("3D PDF", main)
