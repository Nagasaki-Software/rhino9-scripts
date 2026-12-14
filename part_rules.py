# -*- coding: utf-8 -*-
"""ファイル名の型番から、部品の情報（型番・メーカ・分類・サイズ・材質）と置き場所の下書きを作る規則
part_import.py が使う。Rhino の機能は使わないので、普通の Python でも動く。

対応しているメーカと型番：
  ピスコ   PC・PCF・PL・PB・PU・PV・PE・PG・PGJ・PEG・PIJ・PIG・PP・PPF（ファイル名の ' は /）
  Swagelok SS-（チューブ）-（種類）…（例 SS-400-1-2RT・SS-10M0-6）
  フジキン VUWF・VUWT・VUWL・VUWH・VUW-PC（例 VUWL-635B-V）
  ミスミ   SUTNR・STUNPS・SUTPS・SUTSD・SUTPE・SUTPT・SUTPTD・SUTPB・SUTPU・SUTPC・SUTCS・SUTFR・SUPPP・GBUCL・BSCSF・BSFFA
書き方は Parts に入っている部品に合わせてある。規則に無い型番は、型番（＝ファイル名）だけの下書きになる。
"""
import re
from fractions import Fraction

MIXED = "インチーミリ"  # ミリとインチのチューブが両方ある部品の置き場所（Parts の既存フォルダ名）


def _frac(n, d):
    """n/d インチを「1/4」「1」「1 1/4」の形にする"""
    f = Fraction(n, d)
    whole, rest = divmod(f.numerator, f.denominator)
    if not rest:
        return str(whole)
    part = "{}/{}".format(rest, f.denominator)
    return "{} {}".format(whole, part) if whole else part


def _unit(tubes):
    """チューブの単位（"mm" か "in"）の並びから、置き場所の最後のフォルダ名"""
    s = set(tubes)
    return MIXED if len(s) > 1 else ("インチ" if "in" in s else "ミリ")


def _blank(stem):
    return {"型番": stem, "メーカ": "", "分類": "", "サイズ": "", "材質": "", "置き場所": ""}


# ---- ピスコ ----
PISCO = {  # 記号: (分類, 置き場所のフォルダ, サイズの書き方)
    "PC": ("ストレート", "ストレート", "R"),
    "PL": ("エルボ", "エルボ", "R"),
    "PB": ("ティー", "ティー", "R"),
    "PCF": ("めねじストレート", "めねじストレート", "Rc"),
    "PU": ("ユニオンストレート", "ユニオンストレート", "tube"),
    "PV": ("ユニオンエルボ", "ユニオンエルボ", "tube"),
    "PE": ("ユニオンティー", "ユニオンティー", "tube"),
    "PPF": ("キャップ", "キャップ", "tube"),
    "PIJ": ("ニップル", "ニップル", "fit"),
    "PP": ("プラグ", "プラグ", "fit"),
    "PG": ("違径ユニオンストレート", "異形ユニオンストレート", "tube2"),
    "PGJ": ("レデューサ", "レジューサ", "fit_tube"),
    "PIG": ("違径ニップル", "異径ニップル", "fit2"),
    "PEG": ("違径ユニオンティー", "異径ユニオンティー", "tee"),
}
PISCO_THREAD = {"01": "1/8", "02": "1/4", "03": "3/8", "04": "1/2"}


def _pisco_tube(s):
    """"6"→("ø6","mm")、"1'4"→("1/4インチ","in")"""
    if "'" in s:
        return s.replace("'", "/") + "インチ", "in"
    if re.match(r"^\d+(\.\d+)?$", s):
        return "ø" + s, "mm"
    return None


def pisco(stem):
    m = re.match(r"^(PCF|PEG|PGJ|PIG|PIJ|PPF|PC|PL|PB|PU|PV|PE|PG|PP)(\d.*?)_?$", stem)
    if not m:
        return None
    ser, rest = m.group(1), m.group(2)
    kind, folder, how = PISCO[ser]
    parts = rest.split("-")
    if how in ("R", "Rc"):
        if len(parts) != 2:
            return None
        t, th = _pisco_tube(parts[0]), PISCO_THREAD.get(parts[1])
        if not t or not th:
            return None
        size, units = "チューブ外径 {}×{}{}".format(t[0], how, th), [t[1]]
    elif how in ("tube", "fit"):
        t = _pisco_tube(rest) if len(parts) == 1 else None
        if not t:
            return None
        size = ("チューブ外径 " if how == "tube" else "適用継手径 ") + t[0]
        units = [t[1]]
    else:
        if len(parts) != 2:
            return None
        a, b = _pisco_tube(parts[0]), _pisco_tube(parts[1])
        if not a or not b:
            return None
        form = {"tube2": "チューブ外径 {}×{}", "fit_tube": "適用継手径 {}×チューブ外径 {}",
                "fit2": "適用継手径 {}×{}", "tee": "チューブ外径 {}（両端）×{}（枝）"}[how]
        size, units = form.format(a[0], b[0]), [a[1], b[1]]
    return {"型番": (ser + rest).replace("'", "/"), "メーカ": "ピスコ", "分類": "チューブ継手 " + kind,
            "サイズ": size, "材質": "", "置き場所": "02_ワンタッチ継手\\{}\\{}".format(folder, _unit(units))}


# ---- Swagelok ----
def _swg_tube(code):
    """"10M0"・"10M1"→("ø10","mm")、"400"・"401"・"810"・"811"→("1/4インチ","in")（数字は 1/16 インチ）"""
    m = re.match(r"^(\d+)M[01]$", code)
    if m:
        return "ø" + m.group(1), "mm"
    m = re.match(r"^(\d{1,2}?)(00|01|10|11)$", code)
    if m and m.group(1):
        return _frac(int(m.group(1)), 16) + "インチ", "in"
    return None


def _swg_small(code):
    """枝のチューブ。"4"→1/4インチ、"6M"→ø6"""
    m = re.match(r"^(\d+)M$", code)
    if m:
        return "ø" + m.group(1)
    return _frac(int(code), 16) + "インチ" if code.isdigit() else None


SWG = {"C": "キャップ", "P": "プラグ", "PC": "ポート・コネクター", "6": "ユニオン", "9": "ユニオン・エルボ",
       "4": "ユニオン・クロス", "3": "ユニオン・ティー"}


def swagelok(stem):
    m = re.match(r"^SS-(\d+M[01]|\d{3,4})-(.+)$", stem)
    if not m:
        return None
    main = _swg_tube(m.group(1))
    if not main:
        return None
    rest = m.group(2)
    t, unit = main
    size = kind = None
    m2 = re.match(r"^([127])-(\d+)RT$", rest)
    if m2:
        kind = {"1": "おすコネクター", "2": "おすエルボ", "7": "めすコネクター"}[m2.group(1)]
        size = "チューブ外径 {}×{}{}".format(t, "Rc" if m2.group(1) == "7" else "R", _frac(int(m2.group(2)), 16))
    elif rest in SWG:
        kind, size = SWG[rest], "チューブ外径 " + t
    else:
        m2 = re.match(r"^(PC|6|R)-(\d+M?)$", rest)
        m3 = re.match(r"^3-(\d+)-(\d+)$", rest)
        if m2 and _swg_small(m2.group(2)):
            kind = {"PC": "レデューシング・ポート・コネクター", "R": "レデューサー",
                    "6": "ユニオン（ミリ・インチ接続用）" if unit == "mm" else "レデューシング・ユニオン"}[m2.group(1)]
            size = "チューブ外径 {}×{}".format(t, _swg_small(m2.group(2)))
        elif m3:
            kind = "レデューシング・ユニオン・ティー"
            size = "チューブ外径 {}×{}".format(t, _swg_small(str(min(int(m3.group(1)), int(m3.group(2))))))
    if not kind:
        return None
    return {"型番": stem, "メーカ": "Swagelok", "分類": "チューブ継手 " + kind, "サイズ": size, "材質": "ステンレス",
            "置き場所": "03_Swagelok継手\\{}\\{}".format(kind, "インチ" if unit == "in" else "ミリ")}


# ---- フジキン V-Lok ----
VLOK_IN = {"635": ("6.35", "1/4インチ"), "952": ("9.52", "3/8インチ"), "127": ("12.7", "1/2インチ")}
VLOK_THREAD = {"A": "1/8", "B": "1/4", "C": "3/8", "D": "1/2", "E": "3/4", "F": "1"}


def _vlok_tube(code):
    """"635"→("6.35","1/4インチ","in")、"10"→("10","ø10","mm")"""
    if code in VLOK_IN:
        return VLOK_IN[code] + ("in",)
    if code.isdigit():
        return code, "ø" + code, "mm"
    return None


def vlok(stem):
    m = re.match(r"^(VUWF|VUWT|VUWL|VUWH|VUW-PC)-([0-9X]+?)([A-F]?)-V$", stem)
    if not m:
        return None
    ser, codes, th = m.group(1), m.group(2).split("X"), m.group(3)
    tubes = [_vlok_tube(c) for c in codes]
    if not all(tubes):
        return None
    model = "{}-{}{}-V".format(ser, "X".join(x[0] for x in tubes), th)
    size = "チューブ外径 " + "×".join(x[1] for x in tubes)
    units = [x[2] for x in tubes]
    if th:
        if len(tubes) != 1 or ser not in ("VUWL", "VUWH"):
            return None
        kind = "エルボハーフユニオン" if ser == "VUWL" else "ハーフユニオン"
        folder = kind + "（R）"
        size += "×R" + VLOK_THREAD[th]
    else:
        base = {"VUWF": "ストレートユニオン", "VUWT": "ティーユニオン", "VUWL": "エルボユニオン", "VUW-PC": "ポートコネクター"}.get(ser)
        if not base or len(tubes) > (3 if ser == "VUWT" else 2) or (len(tubes) == 2 and ser == "VUWT"):
            return None
        kind = folder = ("異径" if len(tubes) > 1 else "") + base
    return {"型番": model, "メーカ": "フジキン", "分類": "チューブ継手 " + kind, "サイズ": size, "材質": "ステンレス",
            "置き場所": "04_V-Lok継手\\{}\\{}".format(folder, _unit(units))}


# ---- ミスミ（ねじ込み継手・バルブ） ----
A_TO_B = {6: "1/8", 8: "1/4", 10: "3/8", 15: "1/2", 20: "3/4", 25: "1", 32: "1 1/4", 40: "1 1/2", 50: "2",
          65: "2 1/2", 80: "3", 100: "4"}
EIGHTHS_TO_A = {1: 6, 2: 8, 3: 10, 4: 15, 6: 20, 8: 25, 10: 32, 12: 40, 16: 50}  # 異径の記号（1/8 インチ単位）
MISUMI = [  # (記号, 分類, 置き場所, 異径の並び: None=同径 / "big"=太い方が先 / "small"=細い方が先)
    ("SUTPTD", "ねじ込み継手 異径チーズ", "01_ねじ込み継手\\04_チーズ\\異径チーズ", "small"),
    ("STUNPS", "ねじ込み継手 異径ニップル", "01_ねじ込み継手\\01_ニップル\\異径ニップル", "big"),
    ("SUTNR", "ねじ込み継手 六角ニップル", "01_ねじ込み継手\\01_ニップル\\同径ニップル", None),
    ("SUTPS", "ねじ込み継手 ソケット", "01_ねじ込み継手\\02_ソケット\\同径ソケット", None),
    ("SUTSD", "ねじ込み継手 異径ソケット", "01_ねじ込み継手\\02_ソケット\\異径ソケット", "small"),
    ("SUTPE", "ねじ込み継手 90°エルボ", "01_ねじ込み継手\\03_エルボ", None),
    ("SUTPT", "ねじ込み継手 チーズ", "01_ねじ込み継手\\04_チーズ\\同径チーズ", None),
    ("SUTPB", "ねじ込み継手 異径ブッシング", "01_ねじ込み継手\\05_ブッシング", "small"),
    ("SUTPU", "ねじ込み継手 ユニオン", "01_ねじ込み継手\\06_ユニオン", None),
    ("SUTPC", "ねじ込み継手 キャップ", "01_ねじ込み継手\\キャップ", None),
    ("SUTCS", "ねじ込み継手 クロス", "01_ねじ込み継手\\クロス", None),
    ("SUTFR", "ねじ込み継手 フランジ", "01_ねじ込み継手\\フランジ", None),
    ("SUPPP", "ねじ込み継手 プラグ", "01_ねじ込み継手\\プラグ", None),
    ("GBUCL", "グローブバルブ", "10_バルブ\\01_ねじ込み\\グローブバルブ", None),
    ("BSCSF", "ボールバルブ フルボア", "10_バルブ\\01_ねじ込み\\ボールバルブ（フルボア）", None),
    ("BSFFA", "ボールバルブ レデューストボア", "10_バルブ\\01_ねじ込み\\ボールバルブ（レデューストボア）", None),
]


def _nominal(a):
    return "{}B({}A)".format(A_TO_B[a], a)


def _split_pair(digits):
    """"1012"→(10,12)。1/8 インチ単位の2つの記号（前が小さい）に分ける"""
    for i in range(1, len(digits)):
        x, y = int(digits[:i]), int(digits[i:])
        if digits[i] != "0" and x in EIGHTHS_TO_A and y in EIGHTHS_TO_A and x < y:
            return EIGHTHS_TO_A[x], EIGHTHS_TO_A[y]
    return None


def misumi(stem):
    for code, kind, place, order in MISUMI:
        if not stem.startswith(code):
            continue
        rest = stem[len(code):]
        if order is None:
            m = re.match(r"^(\d+)A$", rest)
            if not m or int(m.group(1)) not in A_TO_B:
                return None
            size = _nominal(int(m.group(1)))
        else:
            pair = _split_pair(rest) if rest.isdigit() else None
            if not pair:
                return None
            a, b = pair if order == "small" else pair[::-1]
            size = "{}×{}".format(_nominal(a), _nominal(b))
        return {"型番": stem, "メーカ": "ミスミ", "分類": kind, "サイズ": size, "材質": "", "置き場所": place}
    return None


def draft(stem):
    """ファイル名（拡張子なし）から下書き。規則に無い型番は型番だけ入れる"""
    for rule in (pisco, swagelok, vlok, misumi):
        d = rule(stem)
        if d:
            return d
    return _blank(stem)
