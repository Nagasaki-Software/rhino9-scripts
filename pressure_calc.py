# -*- coding: utf-8 -*-
"""圧損の計算のうち、Rhino を使わない部分（pressure_drop.py から使う）。fluids と CoolProp が要る。
単位は SI（m・Pa・kg/s・K）。fluids の Hooper2K だけは内径をインチで渡す決まりなので INCH で割る"""
import math

import fluids
from CoolProp.CoolProp import PhaseSI, PropsSI

INCH = 0.0254
P_ATM = 101325.0
T_NORMAL = 273.15
G = 9.80665
R_GAS = 8.314462618  # 気体定数（J/(mol·K)）
GAS_STEPS = 20  # 気体の管・チューブは、長さをこの数に刻んで密度を出し直す
FLUIDS = [("水", "Water"), ("空気", "Air"), ("窒素", "Nitrogen")]
LIQUID_UNITS = ["L/min", "m³/h", "kg/h"]
GAS_UNITS = ["NL/min", "Nm³/h", "kg/h"]
ROUGH_STAINLESS = 1.5e-6  # ステンレスの管・チューブの内面の粗さ（m）
STRAIGHT_MIN = 150.0  # 口の向きのなす角がこれ以上なら「まっすぐ」
ELBOW_MIN = 60.0      # これ以上なら「エルボ」、より小さいと「その他」（Y 字など）
ELBOW_WELD = "Elbow, 90°, Long-radius (R/D = 1.5), All types"
ELBOW_SCREWED = "Elbow, 90°, Standard (R/D = 1), Screwed"


def tube_id(od_mm):
    """チューブの内径（mm）。肉厚は 1 mm と 外径×0.2 の小さいほう"""
    return od_mm - 2.0 * min(1.0, od_mm * 0.2)


def parse_pipe_size(text):
    """'Sch40 50A' → ('Sch40', '50', None)、'Sch40 50A×25A' → ('Sch40', '50', '25')。読めなければ None"""
    words = (text or "").split()
    if len(words) < 2:
        return None
    sizes = words[1].split("×")
    if not all(s.endswith("A") and s[:-1].isdigit() for s in sizes):
        return None
    return words[0], sizes[0][:-1], (sizes[1][:-1] if len(sizes) > 1 else None)


def parse_bends(angles_text, r_text):
    """チューブの「曲げ角度(度)」「曲げR(mm)」→ [(角度, R), ...]。曲げが無い・読めないときは []"""
    try:
        r = float(r_text)
    except (TypeError, ValueError):
        return []
    out = []
    for a in (angles_text or "").split(","):
        try:
            out.append((float(a), r))
        except ValueError:
            pass
    return out


def shape_of(angle):
    if angle >= STRAIGHT_MIN:
        return "straight"
    if angle >= ELBOW_MIN:
        return "elbow"
    return "other"


def is_gas(name, T, P):
    """気体なら True。CoolProp が扱えない温度・圧力（融点より下など）は ValueError"""
    phase = PhaseSI("T", T, "P", P, name)
    if phase.startswith("unknown"):
        raise ValueError(phase)
    return phase not in ("liquid", "supercritical_liquid")


def normal_density(name):
    """0 ℃・1 気圧の密度。その状態で気体でないもの（水蒸気など）は理想気体として出す"""
    try:
        if is_gas(name, T_NORMAL, P_ATM):
            return PropsSI("D", "T", T_NORMAL, "P", P_ATM, name)
    except ValueError:
        pass
    return P_ATM * PropsSI("M", name) / (R_GAS * T_NORMAL)


def units_for(gas):
    return list(GAS_UNITS if gas else LIQUID_UNITS)


def mass_flow(name, value, unit, T, P):
    """入れた流量を質量流量（kg/s）にする。N の付く単位は 0 ℃・1 気圧の密度で換算する"""
    if unit == "kg/h":
        return value / 3600.0
    if unit in ("NL/min", "Nm³/h"):
        rho = normal_density(name)
    else:
        rho = PropsSI("D", "T", T, "P", P, name)
    per_s = value / 60000.0 if unit.endswith("L/min") else value / 3600.0
    return rho * per_s


def height_dp(name, T, P, dz):
    """dz（m）上ったときに下がる圧力（Pa）。下るときはマイナス"""
    return PropsSI("D", "T", T, "P", P, name) * G * dz


def own_diameters(e):
    k = e["kind"]
    if k in ("pipe", "tube", "elbow_weld") and e.get("d"):
        return e["d"], e["d"]
    if k == "tee_weld" and e.get("d"):
        return e["d"], (e["d"] if e.get("shape") == "straight" else e.get("d_branch") or e["d"])
    if k == "reducer_weld" and e.get("d_big") and e.get("d_small"):
        return e["d_big"], e["d_small"]
    return None


def fill_diameters(elems):
    """各要素に d_in・d_out（m）を入れる。自分で決まらない要素は、直前の出口（最初は最初に決まる内径）を入口にし、
    すぐ後ろの要素が自分で決まるならその入口を出口にする。どれも決まらなければ False"""
    known = [own_diameters(e) for e in elems]
    f = next((i for i, k in enumerate(known) if k), None)
    if f is None:
        return False
    if elems[f]["kind"] == "reducer_weld":
        # 前に内径の分かる要素が無いレジューサは、後ろの要素の入口に出口が近い向きにする
        nxt = next((k for k in known[f + 1:] if k), None)
        if nxt:
            big, small = known[f]
            known[f] = (big, small) if abs(small - nxt[0]) <= abs(big - nxt[0]) else (small, big)
    first = known[f][0]
    prev = first
    for i, e in enumerate(elems):
        k = known[i]
        if e["kind"] == "reducer_weld" and k:
            big, small = k
            k = (big, small) if abs(prev - big) <= abs(prev - small) else (small, big)
        if k is None:
            nxt = known[i + 1] if i + 1 < len(elems) and elems[i + 1]["kind"] != "reducer_weld" else None
            k = (prev, nxt[0] if nxt else prev)
        e["d_in"], e["d_out"] = k
        prev = k[1]
    return True


def _flow(d, rho, mu, mdot):
    V = mdot / (rho * math.pi * d * d / 4.0)
    return V, fluids.Reynolds(V=V, D=d, rho=rho, mu=mu)


def _size_change(d_in, d_out, Re, conical_l=None):
    """太さが変わる所の K（細いほうの流速に対する値）"""
    if d_in > d_out:
        if conical_l:
            return fluids.contraction_conical(Di1=d_in, Di2=d_out, l=conical_l, Re=Re)
        return fluids.contraction_sharp(Di1=d_in, Di2=d_out, Re=Re)
    if conical_l:
        return fluids.diffuser_conical(Di1=d_in, Di2=d_out, l=conical_l, Re=Re)
    return fluids.diffuser_sharp(Di1=d_in, Di2=d_out, Re=Re)


def element_loss(e, rho, mu, mdot):
    """1 つの要素の損失。K は d（基準の内径）の流速に対する値"""
    k, d_in, d_out = e["kind"], e["d_in"], e["d_out"]
    changes = abs(d_in - d_out) > 1e-9
    d = min(d_in, d_out) if (k == "reducer_weld" or (k == "fitting" and e["shape"] == "straight" and changes)) else d_in
    V, Re = _flow(d, rho, mu, mdot)
    if k in ("pipe", "tube"):
        fd = fluids.friction_factor(Re=Re, eD=e["rough"] / d)
        K = fluids.K_from_f(fd=fd, L=e["L"], D=d)
        for angle, rc in e.get("bends", []):
            K += fluids.bend_rounded(Di=d, angle=angle, fd=fd, rc=rc, Re=Re)
    elif k == "elbow_weld":
        K = fluids.Hooper2K(Di=d / INCH, Re=Re, name=ELBOW_WELD)
    elif k == "tee_weld":
        Q = mdot / rho
        db = e.get("d_branch") or e["d"]
        if e["shape"] == "straight":
            K = fluids.K_run_diverging_Crane(D_run=e["d"], D_branch=db, Q_run=Q, Q_branch=0.0)
        else:
            K = fluids.K_branch_diverging_Crane(D_run=e["d"], D_branch=db, Q_run=0.0, Q_branch=Q)
    elif k == "reducer_weld":
        K = _size_change(d_in, d_out, Re, e.get("l"))
    elif k == "fitting" and e["shape"] == "straight":
        K = _size_change(d_in, d_out, Re) if changes else 0.0
    elif k == "fitting" and e["shape"] == "elbow":
        K = fluids.Hooper2K(Di=d / INCH, Re=Re, name=ELBOW_SCREWED)
    else:
        K = 0.0
    K += 0.0  # fluids が返す -0.0 を 0.0 にする（CSV に「-0.000」と出ないように）
    return {"K": K, "d": d, "V": V, "Re": Re, "dP": fluids.dP_from_K(K=K, rho=rho, V=V)}


def _gas_run(e, name, T, P, P_stop, mdot):
    """気体の管・チューブ：長さを GAS_STEPS に刻み、刻みごとに密度を出し直す。曲げは最後に足す。
    K は刻みの K の合計、流速・レイノルズ数はいちばん速い（出口側の）値。P_stop を下回ったらそこで止める"""
    pieces = [dict(e, L=e["L"] / GAS_STEPS, bends=[]) for _ in range(GAS_STEPS)]
    if e.get("bends"):
        pieces.append(dict(e, L=0.0))
    out = {"K": 0.0, "d": e["d_in"], "V": 0.0, "Re": 0.0, "dP": 0.0}
    for piece in pieces:
        r = element_loss(piece, PropsSI("D", "T", T, "P", P, name), PropsSI("V", "T", T, "P", P, name), mdot)
        P -= r["dP"]
        out["K"] += r["K"]
        out["dP"] += r["dP"]
        if r["V"] > out["V"]:
            out["V"], out["Re"] = r["V"], r["Re"]
        if P < P_stop:
            break
    return out


def solve(elems, name, T, P_in, mdot):
    """要素を順に計算し、圧力を下げていく（P_in は絶対圧 Pa）。気体は要素ごとに密度を出し直し、
    管・チューブはさらに長さを刻む。圧力が P_in の半分より下がったら、その要素で止める。
    戻り値は (行の一覧, 止まった番号 or None)。CoolProp が扱えない温度・圧力は ValueError"""
    rows, P = [], P_in
    gas = is_gas(name, T, P_in)
    for i, e in enumerate(elems):
        if gas and e["kind"] in ("pipe", "tube"):
            r = _gas_run(e, name, T, P, P_in / 2.0, mdot)
        else:
            rho = PropsSI("D", "T", T, "P", P, name)
            mu = PropsSI("V", "T", T, "P", P, name)
            r = element_loss(e, rho, mu, mdot)
        P -= r["dP"]
        r["P_out"] = P
        rows.append(r)
        if P < P_in / 2.0:
            return rows, i
    return rows, None
