#! python3
# -*- coding: utf-8 -*-
"""Parts フォルダの部品を一覧で選び、立体で見て、図面の口につないで置く

使い方:
  1. 左のフォルダの木から部品を選ぶ（右に立体で出る。ドラッグで回す・ホイールで拡大）
  2. 「置く」を押す（部品をダブルクリックでも同じ）
  3. 図面の、つなぎたい口の近くをクリック（図面に部品が無いときは Enter → 置く場所をクリック）
  4. そばに仮に置かれた部品の、つなぎたい口の近くをクリック → 口どうしがつながる
  5. 「回転90」「反転」「すき間」などで向き・間隔を直して Enter（connect_parts.py と同じ）
つないだあとは、同じ部品を選んだ状態で一覧がまた出る。やめるときは「閉じる」。
途中の Esc では、仮に置いた部品を消して一覧に戻る。
Parts フォルダは、このスクリプトと同じ場所のもの。中のフォルダ分けは自由（.3dm だけを出す）。
"""
import os
import sys
import traceback

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
import Eto.Drawing as drawing
import Eto.Forms as forms
import System.Drawing as sd
from Rhino.Geometry import BoundingBox, Mesh, MeshingParameters, Transform, Vector3d

FOLDER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FOLDER)
import connect_parts as cp  # noqa: E402  口の見つけ方・つなぎ方を共用する

PARTS = os.path.join(FOLDER, "Parts")
LABELS = ("型番", "メーカ", "サイズ", "分類")
STICKY = "part_browser_last"
VIEW_DIR = Vector3d(1.0, -1.3, 0.8)  # 斜め上の手前から見る


# ---------- 部品ファイルを読む ----------

def list_tree(folder):
    """(フォルダ名, [子フォルダの木...], [.3dm のパス...])。.3dm が1つも無いフォルダは除く"""
    subs, files = [], []
    try:
        names = sorted(os.listdir(folder), key=lambda n: n.lower())
    except OSError:
        return None
    for n in names:
        p = os.path.join(folder, n)
        if os.path.isdir(p):
            t = list_tree(p)
            if t is not None:
                subs.append(t)
        elif n.lower().endswith(".3dm"):
            files.append(p)
    if not subs and not files:
        return None
    return os.path.basename(folder), subs, files


def read_part(path):
    """部品の (メッシュ一覧, 縁を描く立体の一覧, 部品の情報)。ブロックは入れ子まで中身を出す"""
    f = Rhino.FileIO.File3dm.Read(path)
    if f is None:
        return [], [], {}
    geos, info = [], {}

    def expand(g, xf, depth):
        if isinstance(g, Rhino.Geometry.InstanceReferenceGeometry):
            idef = f.AllInstanceDefinitions.FindId(g.ParentIdefId)
            if idef is None or depth > 10:
                return
            for oid in idef.GetObjectIds():
                sub = f.Objects.FindId(oid)
                if sub is not None:
                    expand(sub.Geometry, xf * g.Xform, depth + 1)
        else:
            d = g.Duplicate()
            d.Transform(xf)
            geos.append(d)

    for o in f.Objects:
        if o.Attributes.IsInstanceDefinitionObject:
            continue
        expand(o.Geometry, Transform.Identity, 0)
        for k in LABELS:
            v = o.Attributes.GetUserString(k)
            if v and k not in info:
                info[k] = v
    meshes, breps = [], []
    mp = MeshingParameters.FastRenderMesh
    for g in geos:
        b = g.ToBrep() if isinstance(g, Rhino.Geometry.Extrusion) else g
        if isinstance(b, Rhino.Geometry.Brep):
            m = Mesh()
            for x in Mesh.CreateFromBrep(b, mp) or []:
                m.Append(x)
            if m.Vertices.Count:
                meshes.append(m)
            breps.append(b)
        elif isinstance(b, Mesh):
            meshes.append(b)
    return meshes, breps, info


# ---------- 小さな3D画面に部品を描く ----------

class PreviewConduit(Rhino.Display.DisplayConduit):
    __namespace__ = "RhinoPiping.PartBrowser"

    def __init__(self):
        super().__init__()
        self.viewport_id = None
        self.meshes, self.breps = [], []
        self.bbox = BoundingBox.Empty
        self.material = Rhino.Display.DisplayMaterial(sd.Color.FromArgb(120, 150, 190))
        self.wire = sd.Color.FromArgb(38, 38, 38)

    def mine(self, e):
        return self.viewport_id is not None and e.Viewport.Id == self.viewport_id

    def ObjectCulling(self, e):
        if self.mine(e):
            e.CullObject = True  # 図面の物は出さない

    def CalculateBoundingBox(self, e):
        if self.mine(e) and self.bbox.IsValid:
            e.IncludeBoundingBox(self.bbox)

    def PostDrawObjects(self, e):
        if not self.mine(e):
            return
        for m in self.meshes:
            e.Display.DrawMeshShaded(m, self.material)
        for b in self.breps:
            e.Display.DrawBrepWires(b, self.wire, 0)


# ---------- 一覧の画面 ----------

def safe(fn):
    """画面の出来事（クリック・選択など）で呼ばれる処理。ここでエラーが外に出ると Rhino ごと落ちるので、
    コマンド欄にエラーを出して、その処理だけ止める"""
    def wrapper(*args):
        try:
            return fn(*args)
        except Exception:
            print("部品を選ぶ：画面の処理でエラーが起きました。")
            traceback.print_exc()
    return wrapper


class BrowserDialog(forms.Dialog[bool]):
    def __init__(self, tree, conduit, last):
        super().__init__()
        self.Title = "部品を選ぶ（Parts フォルダ）"
        self.Padding = drawing.Padding(8)
        self.Resizable = True
        self.ClientSize = drawing.Size(900, 560)
        self.chosen = None
        self.conduit = conduit
        self.items = {}  # パス → (TreeGridItem, 上のフォルダの項目)

        self.tree = forms.TreeGridView()
        self.tree.ShowHeader = False
        col = forms.GridColumn()
        col.DataCell = forms.TextBoxCell(0)
        col.Expand = True
        self.tree.Columns.Add(col)
        root = forms.TreeGridItemCollection()
        self.kids = []
        self.add_folder(root, tree, self.kids)
        self.tree.DataStore = root
        self.tree.Size = drawing.Size(300, 480)
        self.tree.SelectedItemChanged += safe(self.on_select)
        self.tree.CellDoubleClick += safe(self.on_double)

        self.vc = Rhino.UI.Controls.ViewportControl()
        self.vc.Size = drawing.Size(560, 440)
        vp = self.vc.Viewport
        vp.DisplayMode = Rhino.Display.DisplayModeDescription.GetDisplayMode(
            Rhino.Display.DisplayModeDescription.ShadedId)
        vp.ConstructionGridVisible = False
        vp.ConstructionAxesVisible = False
        vp.WorldAxesVisible = False
        conduit.viewport_id = vp.Id

        self.info = forms.Label()
        self.info.Text = "左の一覧から部品を選んでください。"
        place = forms.Button()
        place.Text = "置く"
        place.Click += safe(self.on_place)
        close = forms.Button()
        close.Text = "閉じる"
        close.Click += lambda s, e: self.Close(False)
        self.DefaultButton = place
        self.AbortButton = close

        right = forms.DynamicLayout()
        right.Spacing = drawing.Size(6, 6)
        right.AddRow(self.vc)
        right.AddRow(self.info)
        buttons = forms.DynamicLayout()
        buttons.Spacing = drawing.Size(6, 6)
        buttons.AddRow(None, place, close)
        layout = forms.DynamicLayout()
        layout.Spacing = drawing.Size(8, 8)
        layout.AddRow(self.tree, right)
        layout.AddRow(None, buttons)
        self.Content = layout

        self.LoadComplete += safe(lambda s, e: self.restore(last))

    def add_folder(self, coll, node, kids, folders=()):
        """木に足す。kids には Python 側の控え [(項目, 子の控え または None), ...] を作る"""
        name, subs, files = node
        for sub in subs:
            item = forms.TreeGridItem()
            item.Values = [sub[0]]
            coll.Add(item)
            sub_kids = []
            kids.append((item, sub_kids))
            self.add_folder(item.Children, sub, sub_kids, folders + (item,))
        for p in files:
            it = forms.TreeGridItem()
            it.Values = [os.path.splitext(os.path.basename(p))[0]]
            it.Tag = p
            coll.Add(it)
            kids.append((it, None))
            self.items[p] = (it, folders)

    def restore(self, last):
        """前回選んだ部品のフォルダを開いて、その部品を選ぶ"""
        found = self.items.get(last)
        if found is None:
            return
        it, folders = found
        for f in folders:
            f.Expanded = True
        self.tree.ReloadData()
        row = self.row_of(self.kids, it, [0])
        if row is not None:
            self.tree.SelectRow(row)
            self.tree.ScrollToRow(row)
        self.show(last)

    def row_of(self, kids, target, counter):
        """開いているフォルダの中身も数えた、上からの行の番号"""
        for item, sub in kids:
            if item is target:
                return counter[0]
            counter[0] += 1
            if sub is not None and item.Expanded:
                r = self.row_of(sub, target, counter)
                if r is not None:
                    return r
        return None

    def selected_path(self):
        it = self.tree.SelectedItem
        return getattr(it, "Tag", None) if it is not None else None

    def on_select(self, sender, e):
        p = self.selected_path()
        if p:
            self.show(p)

    def show(self, path):
        try:
            meshes, breps, info = read_part(path)
        except Exception:
            traceback.print_exc()
            self.info.Text = "読み込めませんでした: " + os.path.basename(path)
            return
        bb = BoundingBox.Empty
        for m in meshes:
            bb.Union(m.GetBoundingBox(True))
        c = self.conduit
        c.meshes, c.breps, c.bbox = meshes, breps, bb
        if bb.IsValid:
            vp = self.vc.Viewport
            center = bb.Center
            vp.SetCameraLocations(center, center + VIEW_DIR * (bb.Diagonal.Length * 2.0))
            vp.ZoomBoundingBox(bb)
        self.vc.Refresh()
        name = os.path.splitext(os.path.basename(path))[0]
        rows = ["{}：{}".format(k, info[k]) for k in LABELS if info.get(k)]
        self.info.Text = "　".join(rows) if rows else name + "（部品の情報なし）"

    def on_place(self, sender, e):
        p = self.selected_path()
        if not p:
            forms.MessageBox.Show(self, "置く部品を左の一覧から選んでください。", "部品を選ぶ")
            return
        self.chosen = p
        self.Close(True)

    def on_double(self, sender, e):
        if self.selected_path():
            self.on_place(sender, e)


def choose(tree, last):
    """一覧を出して、置く部品のパスを返す（閉じたら None）"""
    # 画面を出しているあいだ、コマンド欄に前の問い（「向き・間隔を調整」など）が残って入力待ちに見えるので書き換える
    Rhino.RhinoApp.SetCommandPrompt("部品を選ぶ画面で部品を選び「置く」を押してください（やめるときは「閉じる」）")
    conduit = PreviewConduit()
    conduit.Enabled = True
    try:
        dlg = BrowserDialog(tree, conduit, last)
        ok = dlg.ShowModal(Rhino.UI.RhinoEtoApp.MainWindow)
        return dlg.chosen if ok else None
    finally:
        conduit.Enabled = False


# ---------- 図面に置いてつなぐ ----------

def import_part(path):
    """部品を図面に読み込み、物の ID 一覧を返す（2つ以上ならグループにする）"""
    before = set(rs.AllObjects() or [])
    rs.Command('_-Import "{}" _Enter'.format(path), echo=False)
    ids = [i for i in (rs.AllObjects() or []) if i not in before]
    rs.UnselectAllObjects()
    if len(ids) > 1 and not rs.ObjectGroups(ids[0]):
        g = rs.AddGroup()
        rs.AddObjectsToGroup(ids, g)
    return ids


def move_center_to(ids, pt):
    bb = rs.BoundingBox(ids)
    c = (bb[0] + bb[6]) / 2.0
    rs.MoveObjects(ids, pt - c)


def show_both(all_ids, new_ids):
    """仮に置いた部品が画面に入っていないビューだけ、つなぐ相手と一緒に見えるように引いて見る"""
    new_bb = rs.BoundingBox(new_ids)
    both = rs.BoundingBox(all_ids)
    if not new_bb or not both:
        return
    nb = BoundingBox(new_bb[0], new_bb[6])
    bb = BoundingBox(both[0], both[6])
    bb.Inflate(bb.Diagonal.Length * 0.15)
    for view in sc.doc.Views.GetViewList(True, False):
        vp = view.ActiveViewport
        if not vp.IsVisible(nb):
            vp.ZoomBoundingBox(bb)


def place(path):
    """部品を置いてつなぐ。戻り値は 置いた／やめた（Esc）"""
    name = os.path.splitext(os.path.basename(path))[0]
    fixed = cp.pick_part_port("{} をつなぐ、図面の口の近くをクリック（図面に部品が無いときは Enter）".format(name),
                              accept_nothing=True)
    if fixed is None:
        return False
    ids = import_part(path)
    if not ids:
        print("部品を読み込めませんでした: " + path)
        return False
    if fixed == cp.NOTHING:
        # つなぐ相手が無いとき：クリックした場所に置く
        pt = rs.GetPoint("{} を置く場所をクリック".format(name))
        if pt is None:
            rs.DeleteObjects(ids)
            return False
        move_center_to(ids, pt)
        sc.doc.Views.Redraw()
        print("完了: {} を置きました。".format(name))
        return True

    # つなぐ口のそば（口の外向きに、部品の大きさぶん離した所）に仮に置く。図面の単位によらないよう、大きさだけで決める
    bb = rs.BoundingBox(ids)
    size = (bb[6] - bb[0]).Length
    c, n = fixed[1]
    move_center_to(ids, c + n * (size * 1.2))
    show_both(fixed[0] + ids, ids)
    sc.doc.Views.Redraw()
    want = set(str(i) for i in ids)
    while True:
        moving = cp.pick_part_port("置いた {} の、つなぎたい口の近くをクリック".format(name))
        if moving is None:
            rs.DeleteObjects(ids)
            sc.doc.Views.Redraw()
            print("取り消しました。仮に置いた部品を消しました。")
            return False
        if set(str(i) for i in moving[0]) <= want:
            break
        print("いま置いた {} の口をクリックしてください。".format(name))
    if not cp.join(fixed, moving):
        rs.DeleteObjects(ids)
        sc.doc.Views.Redraw()
        print("仮に置いた部品を消しました。")
        return False
    return True


def part_browser():
    tree = list_tree(PARTS)
    if tree is None:
        print("部品が見つかりません。このフォルダに Parts フォルダを置き、.3dm を入れてください: " + PARTS)
        return
    last = sc.sticky.get(STICKY)
    while True:
        path = choose(tree, last)
        if not path:
            return
        last = path
        sc.sticky[STICKY] = path
        place(path)


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("部品を選ぶ", part_browser)
