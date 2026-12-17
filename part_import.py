#! python3
# -*- coding: utf-8 -*-
"""メーカーの STEP を、部品の情報を入れた 3dm にして、Parts の決まったフォルダに置く（取り込み表を使う）

1回目：STEP（または STEP 入りの ZIP）を入れたフォルダを選ぶ。ファイル名の型番から部品の情報を下書きした
       「取り込み表.csv」をそのフォルダに作り、Excel で開く。
       Excel で確かめ、空欄や違う所を直して上書き保存し、Excel を閉じる。
2回目：同じフォルダを選ぶ。表のとおりに 3dm を作り、Parts\\<置き場所> に置く。結果は表の「結果」の列に書く。
変換は見えない別の図面で行うので、開いている図面はそのまま。置き場所に同じ名前の 3dm が既にある部品は飛ばす。
下書きの規則は part_rules.py。
"""
import csv
import glob
import io
import os
import re
import sys
import traceback
import zipfile

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino

FOLDER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, FOLDER)
import part_rules  # noqa: E402
import connect_parts as cp  # noqa: E402  口とねじの判定を共用する
import tube_route as tr  # noqa: E402

PARTS = os.path.join(FOLDER, "Parts")
TABLE = "取り込み表.csv"
COLS = ("ファイル", "型番", "メーカ", "分類", "サイズ", "材質", "置き場所", "結果")
KEYS = ("型番", "メーカ", "分類", "サイズ", "材質")  # 部品に入れる情報（材質は空なら入れない）
NEED = ("型番", "メーカ", "分類", "サイズ", "置き場所")
DONE = "済"
STEP_EXT = (".stp", ".step")
MB_OK, MB_OKCANCEL, MB_QUESTION, MB_INFO = 0, 1, 32, 64


def unzip_steps(folder):
    """フォルダの ZIP から STEP だけを、同じフォルダに出す（同じ名前があれば出さない）。出した数"""
    n = 0
    for z in sorted(glob.glob(os.path.join(folder, "*.zip"))):
        try:
            with zipfile.ZipFile(z) as f:
                for info in f.infolist():
                    name = os.path.basename(info.filename.replace("\\", "/"))  # ZIP の中のフォルダは無視する
                    if not name.lower().endswith(STEP_EXT):
                        continue
                    dst = os.path.join(folder, name)
                    if os.path.exists(dst):
                        continue
                    with open(dst, "wb") as out:
                        out.write(f.read(info))
                    n += 1
        except zipfile.BadZipFile:
            print("ZIP を開けませんでした: " + z)
    return n


def step_files(folder):
    return sorted(f for f in os.listdir(folder) if f.lower().endswith(STEP_EXT))


def parts_files():
    return glob.glob(os.path.join(PARTS, "**", "*.3dm"), recursive=True)


def labels_of(path):
    """3dm の最初の物の部品の情報。読めなければ None"""
    f = Rhino.FileIO.File3dm.Read(path)
    objs = list(f.Objects) if f else []
    if not objs:
        return None
    a = objs[0].Attributes
    return {k: a.GetUserString(k) or "" for k in KEYS}


def learn(stem, existing):
    """規則に無い型番は、頭の英字が同じ既存の部品から、メーカ・分類・材質・置き場所を写す（全部そろうものだけ）"""
    m = re.match(r"[A-Za-z]+", stem)
    if not m:
        return {}
    head = m.group(0).upper()
    vals = {}
    same = [p for p in existing if (re.match(r"[A-Za-z]+", os.path.basename(p)) or [""])[0].upper() == head]
    for p in same[:20]:
        lab = labels_of(p)
        if not lab:
            continue
        lab["置き場所"] = os.path.relpath(os.path.dirname(p), PARTS)
        for k in ("メーカ", "分類", "材質", "置き場所"):
            vals.setdefault(k, set()).add(lab[k])
    return {k: v.pop() for k, v in vals.items() if len(v) == 1}


def drafts(files):
    existing = parts_files()
    names = {}
    for p in existing:
        names.setdefault(os.path.splitext(os.path.basename(p))[0].lower(), os.path.relpath(os.path.dirname(p), PARTS))
    rows = []
    for f in files:
        stem = os.path.splitext(f)[0]
        row = dict(part_rules.draft(stem), ファイル=f, 結果="")
        if not row["分類"]:
            row.update(learn(stem, existing))
        if stem.lower() in names:
            row["結果"] = "注意：Parts に同じ名前の 3dm あり（{}）".format(names[stem.lower()])
        rows.append(row)
    return rows


def write_table(path, rows):
    """表を Excel で開ける形（UTF-8 の BOM 付き）で書く。Excel で開いたままなら、閉じてもらってやり直す"""
    while True:
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fp:
                w = csv.DictWriter(fp, fieldnames=COLS, extrasaction="ignore")
                w.writeheader()
                for r in rows:
                    w.writerow({k: r.get(k, "") for k in COLS})
            return True
        except PermissionError:
            if rs.MessageBox("取り込み表.csv に書き込めません。Excel で開いたままなら、Excel を閉じてから OK を押してください。",
                             MB_OKCANCEL | MB_QUESTION, "部品の取り込み") != 1:
                print("表を書けませんでした: " + path)
                return False


def read_table(path):
    data = open(path, "rb").read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        rs.MessageBox("取り込み表.csv が「CSV UTF-8」以外の形で保存されています（ø などの文字が消えます）。\n"
                      "Excel の「名前を付けて保存」で「CSV UTF-8 (コンマ区切り)」を選んで保存し直してください。",
                      MB_OK, "部品の取り込み")
        return None
    rows = list(csv.DictReader(io.StringIO(text)))
    missing = [c for c in COLS if rows and c not in rows[0]]
    if missing:
        rs.MessageBox("取り込み表.csv に「{}」の列がありません。表を消すか名前を変えて、もう一度押すと作り直します。".format("・".join(missing)),
                      MB_OK, "部品の取り込み")
        return None
    for r in rows:
        for k in COLS:
            r[k] = (r.get(k) or "").strip()
    return rows


def check(doc, row):
    """口の数・ねじ・チューブの口を調べて、結果の列に書く言葉を返す。おかしいときは「要確認」を付ける"""
    old = sc.doc
    sc.doc = doc  # 口とねじの判定は rhinoscriptsyntax で今の図面を見るので、変換中の図面に向ける
    try:
        ids = [o.Id for o in doc.Objects]
        breps = cp.breps_of(ids)
        ports = cp.detect_ports(breps, cp.min_circles_for(ids), ids)
        threads = [cp.thread_of(ids, p) for p in ports]
        tubes = [tr.tube_port(breps, p) for p in ports]
    finally:
        sc.doc = old
    words = ["口{}".format(len(ports))]
    words += ["{} {}".format(*t) for t in threads if t]
    words += ["チューブ {}".format(t[0]) for t in tubes if t]
    warn = []
    if not ports:
        warn.append("口が見つからない")
    elif re.search(r"Rc?\d|\dB\(", row["サイズ"]) and not any(threads):
        warn.append("ねじが見つからない")
    return words, warn


def convert(step, dst, row):
    """STEP を見えない図面に読み込み、部品の情報を入れて dst に保存する。結果の列に書く言葉を返す"""
    doc = Rhino.RhinoDoc.CreateHeadless(None)
    try:
        doc.ModelUnitSystem = Rhino.UnitSystem.Millimeters
        doc.ModelAbsoluteTolerance = 0.001
        if not doc.Import(step):
            return "失敗：STEP を読めなかった"
        objs = list(doc.Objects)
        if not objs:
            return "失敗：中身が空"
        for o in objs:
            for k in KEYS:
                if row[k]:
                    o.Attributes.SetUserString(k, row[k])
            o.CommitChanges()
        words, warn = check(doc, row)
        if not doc.Write3dmFile(dst, Rhino.FileIO.FileWriteOptions()):
            return "失敗：保存できなかった"
    finally:
        doc.Dispose()
    lab = labels_of(dst)
    bad = [k for k in KEYS if row[k] and (not lab or lab[k] != row[k])]
    if bad:
        return "失敗：保存した部品の{}が表と違う".format("・".join(bad))
    head = DONE + ("・要確認：" + "・".join(warn) if warn else "")
    return "{}（{}）".format(head, "・".join(words))


def place_dir(place):
    """置き場所（Parts の中のフォルダ）を絶対パスに。Parts の外を指すものは None"""
    d = os.path.normpath(os.path.join(PARTS, place.strip().strip("\\/")))
    return d if os.path.isabs(place) is False and d.startswith(os.path.normpath(PARTS) + os.sep) else None


def import_rows(folder, rows):
    todo = [r for r in rows if not r["結果"].startswith(DONE)]
    for i, r in enumerate(todo):
        print("[{}/{}] {}".format(i + 1, len(todo), r["ファイル"]))
        Rhino.RhinoApp.Wait()  # 画面が止まって見えないように
        empty = [k for k in NEED if not r[k]]
        step = os.path.join(folder, r["ファイル"])
        d = place_dir(r["置き場所"]) if r["置き場所"] else None
        if empty:
            r["結果"] = "未記入：" + "・".join(empty)
        elif not os.path.isfile(step):
            r["結果"] = "失敗：STEP が無い"
        elif d is None:
            r["結果"] = "失敗：置き場所は Parts の中のフォルダを書く（例 02_ワンタッチ継手\\ユニオンエルボ\\ミリ）"
        else:
            dst = os.path.join(d, os.path.splitext(r["ファイル"])[0] + ".3dm")
            if os.path.exists(dst):
                r["結果"] = "飛ばした：置き場所に同じ名前の 3dm がある"
                continue
            try:
                os.makedirs(d, exist_ok=True)
                r["結果"] = convert(step, dst, r)
            except Exception:
                r["結果"] = "失敗：" + traceback.format_exc().strip().splitlines()[-1]
    return todo


def part_import():
    if not os.path.isdir(PARTS):
        rs.MessageBox("Parts フォルダが見つかりません: " + PARTS, MB_OK, "部品の取り込み")
        return
    folder = rs.BrowseForFolder(message="取り込む STEP（または STEP 入りの ZIP）が入っているフォルダを選んでください")
    if not folder:
        return
    n = unzip_steps(folder)
    if n:
        print("ZIP から STEP を {} 個出しました。".format(n))
    files = step_files(folder)
    if not files:
        rs.MessageBox("このフォルダに STEP（.stp・.step）も、STEP 入りの ZIP もありません。", MB_OK, "部品の取り込み")
        return
    path = os.path.join(folder, TABLE)
    if not os.path.exists(path):
        rows = drafts(files)
        if write_table(path, rows):
            blank = sum(1 for r in rows if not r["分類"])
            rs.MessageBox("取り込み表を作りました（{} 行、下書きできなかった行 {}）。\n\n"
                          "Excel で開きます。確かめて、空欄や違う所を直し、上書き保存して Excel を閉じてください。\n"
                          "そのあと、もう一度このボタンを押して同じフォルダを選ぶと取り込みます。".format(len(rows), blank),
                          MB_INFO, "部品の取り込み")
            os.startfile(path)
        return
    rows = read_table(path)
    if rows is None:
        return
    known = set(r["ファイル"] for r in rows)
    new = [f for f in files if f not in known]
    if new:
        if write_table(path, rows + drafts(new)):
            rs.MessageBox("表に無い STEP が {} 個あったので、表の最後に下書きを足しました。\n"
                          "確かめて保存し、Excel を閉じてから、もう一度押してください。".format(len(new)), MB_INFO, "部品の取り込み")
            os.startfile(path)
        return
    todo = [r for r in rows if not r["結果"].startswith(DONE)]
    if not todo:
        rs.MessageBox("表の部品は全部取り込み済みです。", MB_INFO, "部品の取り込み")
        return
    if rs.MessageBox("{} 個を Parts に取り込みます（取り込み済みの {} 個は飛ばします）。".format(len(todo), len(rows) - len(todo)),
                     MB_OKCANCEL | MB_QUESTION, "部品の取り込み") != 1:
        return
    import_rows(folder, rows)
    write_table(path, rows)
    ok = [r for r in todo if r["結果"].startswith(DONE)]
    warn = [r for r in ok if "要確認" in r["結果"]]
    skip = [r for r in todo if r["結果"].startswith("飛ばした")]
    ng = [r for r in todo if r not in ok and r not in skip]
    for r in warn + ng:
        print("  {}: {}".format(r["ファイル"], r["結果"]))
    msg = "取り込み {} 個（うち要確認 {}）／飛ばした {} 個／できなかった {} 個".format(len(ok), len(warn), len(skip), len(ng))
    print("完了: " + msg)
    rs.MessageBox(msg + "\n\nくわしくは取り込み表.csv の「結果」の列を見てください。", MB_INFO, "部品の取り込み")


if __name__ == "__main__":
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("部品の取り込み", part_import)
