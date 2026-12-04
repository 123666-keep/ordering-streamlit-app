# -*- coding: utf-8 -*-
"""接口契约层。

规则（两个人都要守）：
  1. pages/ 只准 import 这个文件，不准直接碰 sqlite、不准 import core 里其他模块。
  2. 这里返回的全是普通 dict / list，不是 sqlite3.Row —— 免得页面层依赖数据库细节。
  3. 改函数签名之前，必须在群里说一句。

现在的状态：签名已定死，函数体是「假数据」。
等 core 里的真算法接好，只换实现，不改签名。
"""
from __future__ import annotations

from contextlib import closing
from datetime import date as _date, datetime, timedelta

import json

from . import connect, metrics, pipeline, review, rules, importer, auth, catalog, weather
from . import hours
from .hours import OPEN_H, CLOSE_H

WEATHER_CONDITIONS = weather.CONDITIONS
WEATHER_FACTOR_RANGE = (weather.FACTOR_MIN, weather.FACTOR_MAX)
WEATHER_HISTORY_DAYS = weather.MIN_HISTORY_DAYS


def _today(d=None) -> str:
    return d or metrics.biz_day()


def _skus(conn):
    return [dict(r) for r in conn.execute(
        "SELECT sku_id, barcode, name, category, cost, price, salvage, mu, sigma, "
        "shelf_life_days, source, spec, supplier FROM sku ORDER BY sku_id")]


# ---------------------------------------------------------------- 数据异常
def data_issues(day: str | None = None) -> list[dict]:
    """12 条分支里属于「数据脏」的那几条。

    返回 [{"code", "sku_id", "name", "message", "fix_hint", "severity"}]
    severity: "block"（必须处理才能继续） | "warn"（提示即可）
    """
    # 数据异常检查的是「最后一个有数据的日子」，不是预测目标日
    return rules.data_issues(day)


# ---------------------------------------------------------------- 今日待决
def today_tasks(day: str | None = None) -> list[dict]:
    """今天需要老板拍板的几件事。

    返回 [{"sku_id", "name", "type", "title", "detail", "severity"}]
    type: high / low / soldout_streak / waste_repeat
    """
    day = _today(day)
    return rules.today_tasks(day)


def weather_settings():
    with closing(connect()) as conn:
        return weather.settings(conn)


def save_weather_settings(city, latitude, longitude, automatic):
    with closing(connect()) as conn:
        weather.save_settings(conn, city, latitude, longitude, automatic)


def weather_factors(category, settings):
    return {condition: weather.factor_for(category, condition, settings["overrides"])
            for condition in WEATHER_CONDITIONS}


def save_weather_factors(category, factors):
    with closing(connect()) as conn:
        weather.save_factors(conn, category, factors)


def weather_for_day(day, *, fetch=False):
    with closing(connect()) as conn:
        return weather.for_day(conn, day, fetch=fetch)


def weather_condition(day):
    with closing(connect()) as conn:
        return weather.for_day(conn, day)["condition"]


def set_manual_weather(day, condition):
    with closing(connect()) as conn:
        weather.set_manual(conn, day, condition)


def calendar_today():
    return weather.today()


def weather_adjustment(context, forecast=None):
    factor = forecast["weather_factor"] if forecast else 1.0
    if context["condition"] is None:
        explanation = "沿用基准预测"
    elif not forecast or not forecast["weather_eligible"]:
        explanation = "历史样本不足 · ×1.00"
    elif factor == 1.0:
        explanation = "天气不调整该品类 · ×1.00"
    else:
        explanation = f"天气修正 ×{factor:.2f}"
    return {"condition": context["condition"], "factor": factor, "source": context["source"],
            "fetched_at": context["fetched_at"], "explanation": explanation}


def _sku_weather(conn, sku_id, day, weather_day):
    sku = conn.execute("SELECT name, category FROM sku WHERE sku_id=?", (sku_id,)).fetchone()
    if sku is None:
        raise KeyError(f"没有这个商品: {sku_id}")
    context = weather_day if weather_day is not None else weather.for_day(conn, day)
    if context["day"] != day:
        raise ValueError("天气与备货日期不一致。")
    factor = weather.factor_for(sku["category"], context["condition"], context["overrides"])
    return sku, context, factor


def _prediction(sku_id, name, day, result, context):
    return {"sku_id": sku_id, "name": name, "day": day, "value": result["value"],
            "base_value": result["base_value"], "lo": result["lo"], "hi": result["hi"],
            "level": result["level"], "explain": result["explain"],
            "confidence": result["confidence"], "weather": weather_adjustment(context, result)}


def predict(sku_id: str, day: str | None = None, *, weather_day=None) -> dict:
    """返回单品需求预测及本次采用的天气。"""
    day = _today(day)
    weekday = _date.fromisoformat(day).weekday()
    with closing(connect()) as conn:
        sku, context, factor = _sku_weather(conn, sku_id, day, weather_day)
        result = pipeline.predict_sku(sku_id, weekday, conn, weather_factor=factor, before_day=day)
    if result is None:
        raise ValueError(f"{sku_id} 没有销售记录，无法预测")
    return _prediction(sku_id, sku["name"], day, result, context)


def suggest(sku_id: str, day: str | None = None, *, weather_day=None) -> dict:
    """同一份预测生成三档建议和报童最优量。"""
    day = _today(day)
    weekday = _date.fromisoformat(day).weekday()
    with closing(connect()) as conn:
        sku, context, factor = _sku_weather(conn, sku_id, day, weather_day)
        result = pipeline.suggest_sku(sku_id, weekday, conn, weather_factor=factor, before_day=day)
    if result is None:
        raise ValueError(f"{sku_id} 没有销售记录，无法给建议")
    prediction = _prediction(sku_id, sku["name"], day, result["prediction"], context)
    return {"sku_id": sku_id, "day": day,
            "tiers": result["tiers"], "recommend": result["recommend"],
            "optimum": result["optimum"], "prediction": prediction,
            "weather": prediction["weather"]}


# ---------------------------------------------------------------- 记录
def record_decision(sku_id: str, qty: int, reason: str | None = None,
                    day: str | None = None, user: str = "boss") -> dict:
    """老板拍板。reason 是手改时的原因（天气/活动/经验/其他），没改可以留空。

    落两处：decision_log 记「谁、建议多少、实际多少、为什么改」；
    stock_move 记一张「在途」的入库单，第二天到货时转成已到货。
    """
    day = _today(day)
    ts = datetime.now().isoformat(timespec="seconds")
    with closing(connect()) as conn, conn:
        suggested = _write_order(conn, sku_id, qty, reason, day, user, ts)
    return {"ok": True, "sku_id": sku_id, "day": day, "qty": qty,
            "reason": reason or "", "ts": ts, "suggested": suggested}


def _write_order(conn, sku_id, qty, reason, day, user, ts, plan_item=None):
    row = conn.execute("SELECT cost FROM sku WHERE sku_id=?", (sku_id,)).fetchone()
    if row is None:
        raise KeyError(f"没有这个商品: {sku_id}")
    if plan_item is None:
        _, context, factor = _sku_weather(conn, sku_id, day, None)
        forecast = pipeline.predict_sku(sku_id, _date.fromisoformat(day).weekday(), conn,
                                        weather_factor=factor, before_day=day)
        adjustment = weather_adjustment(context, forecast)
        suggested = forecast["value"] if forecast else qty
    else:
        forecast = plan_item["prediction"]
        adjustment = plan_item["weather"]
        suggested = plan_item["recommendation"]
    params = {"reason": reason or "", "target_day": day,
              "weather_condition": adjustment["condition"], "weather_factor": adjustment["factor"],
              "weather_source": adjustment["source"], "weather_fetched_at": adjustment["fetched_at"],
              "weather_explanation": adjustment["explanation"],
              "baseline_demand": forecast["base_value"] if forecast else None,
              "adjusted_demand": forecast["value"] if forecast else None}
    conn.execute(
        "DELETE FROM stock_move WHERE sku_id=? AND day=? AND status='在途'",
        (sku_id, day))
    if qty > 0:
        conn.execute(
            "INSERT INTO stock_move (sku_id, day, type, qty, unit_cost, status) "
            "VALUES (?,?,'入库',?,?,'在途')",
            (sku_id, day, qty, row["cost"]))
    conn.execute(
        "INSERT INTO decision_log (ts, username, sku_id, params_json, q_star, "
        "adopted_qty, adopted) VALUES (?,?,?,?,?,?,?)",
        (ts, user, sku_id,
         json.dumps(params, ensure_ascii=False),
         suggested, qty, 0 if reason else 1))
    return suggested


def confirm_order_plan(quantities, day, user, *, plan=None):
    """Save the complete work order atomically, including cancellations."""
    if any(int(qty) != qty or not 0 <= qty <= 999 for qty in quantities.values()):
        raise ValueError("备货量须为 0 至 999 的整数。")
    ts = datetime.now().isoformat(timespec="seconds")
    with closing(connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for sku_id, qty in quantities.items():
            _write_order(conn, sku_id, int(qty), None, day, user, ts,
                         plan_item=plan[sku_id] if plan is not None else None)


def decisions(day: str | None = None, *, quantities_only: bool = False) -> dict:
    """按商品读取目标日最后一次确认，执行视图只取确认数量。

    只读取 params_json 中带 target_day 的备货记录。
    """
    day = _today(day)
    columns = "sku_id, adopted_qty"
    if not quantities_only:
        columns += ", q_star, ts, username, params_json"
    with closing(connect()) as conn:
        rows = conn.execute(
            f"SELECT {columns} FROM decision_log WHERE CASE WHEN json_valid(params_json) "
            "THEN json_extract(params_json, '$.target_day') END = ? ORDER BY id DESC",
            (day,)).fetchall()
    out = {}
    for row in rows:
        if row["sku_id"] in out:
            continue
        decision = {"qty": int(row["adopted_qty"] or 0)}
        if not quantities_only:
            reason = json.loads(row["params_json"]).get("reason") or ""
            decision.update(suggested=row["q_star"], ts=row["ts"], user=row["username"], reason=reason)
        out[row["sku_id"]] = decision
    return out


def record_arrival(sku_id: str, qty: int, day: str | None = None,
                   user: str = "boss") -> dict:
    """到货登记。把同一天的在途单转成已到货，数量以实收为准。

    顺带记一笔差异：昨天订的是 30、送来 25，差的那 5 件要让老板知道
    （少送、漏送、或者司机没送到位）。差异不为 0 时在 decision_log 留痕，
    params_json 里 kind='arrival_diff'，好和订货决策分开查。
    """
    day = _today(day)
    conn = connect()
    row = conn.execute("SELECT cost FROM sku WHERE sku_id=?", (sku_id,)).fetchone()
    if row is None:
        raise KeyError(f"没有这个商品: {sku_id}")

    order = conn.execute(
        "SELECT COALESCE(SUM(qty),0) q, COUNT(*) n FROM stock_move "
        "WHERE sku_id=? AND day=? AND status='在途'", (sku_id, day)).fetchone()
    expected = int(order["q"]) if order["n"] else None
    diff = (qty - expected) if expected is not None else None

    conn.execute(
        "DELETE FROM stock_move WHERE sku_id=? AND day=? AND status='在途'",
        (sku_id, day))
    conn.execute(
        "INSERT INTO stock_move (sku_id, day, type, qty, unit_cost, status) "
        "VALUES (?,?,'入库',?,?,'已到货')",
        (sku_id, day, qty, row["cost"]))
    if diff:
        ts = datetime.now().isoformat(timespec="seconds")
        conn.execute(
            "INSERT INTO decision_log (ts, username, sku_id, params_json, q_star, "
            "adopted_qty, adopted) VALUES (?,?,?,?,?,?,1)",
            (ts, user, sku_id,
             json.dumps({"kind": "arrival_diff", "expected": expected,
                         "received": qty, "day": day}, ensure_ascii=False),
             expected, qty))
    conn.commit()
    return {"ok": True, "sku_id": sku_id, "day": day, "qty": qty,
            "expected": expected, "diff": diff}


def record_waste(sku_id: str, qty: int, day: str | None = None) -> dict:
    """报损登记。qty 是报废件数（正数），存进库时转成负数。"""
    day = _today(day)
    conn = connect()
    row = conn.execute("SELECT cost FROM sku WHERE sku_id=?", (sku_id,)).fetchone()
    if row is None:
        raise KeyError(f"没有这个商品: {sku_id}")

    conn.execute(
        "INSERT INTO stock_move (sku_id, day, type, qty, unit_cost, status) "
        "VALUES (?,?,'报损',?,?,'已到货')",
        (sku_id, day, -abs(qty), row["cost"]))
    conn.commit()
    return {"ok": True, "sku_id": sku_id, "day": day, "qty": -abs(qty)}


def record_soldout(sku_id: str, hour: int | None = None, day: str | None = None) -> dict:
    """卖光了，点一下。hour 不传就取当前北京时间；同一天重复点会覆盖。"""
    day = _today(day)
    hour = hours.now_hour() if hour is None else int(hour)
    conn = connect()
    conn.execute("DELETE FROM stockout_mark WHERE sku_id=? AND day=?", (sku_id, day))
    conn.execute(
        "INSERT INTO stockout_mark (sku_id, day, start_hour, end_hour) VALUES (?,?,?,?)",
        (sku_id, day, int(hour), CLOSE_H))
    conn.commit()
    return {"ok": True, "sku_id": sku_id, "day": day, "hour": hour}


def record_inquiry(sku_id: str, qty: int = 1, hour: int | None = None,
                   day: str | None = None) -> dict:
    """记一次「有人来问，但没货」。qty 传 -1 表示记错了，撤回一笔。

    这不是销量：不进 sales、不动库存，只作为被压住的需求进需求序列。
    """
    day = _today(day)
    conn = connect()
    if conn.execute("SELECT 1 FROM sku WHERE sku_id=?", (sku_id,)).fetchone() is None:
        raise KeyError(f"没有这个商品: {sku_id}")
    q = int(qty)
    if q == 0:
        raise ValueError("件数不能为 0")
    h = hours.now_hour() if hour is None else max(OPEN_H, min(CLOSE_H - 1, int(hour)))
    cur = conn.execute(
        "SELECT COALESCE(SUM(qty),0) FROM lost_sale WHERE sku_id=? AND day=?",
        (sku_id, day)).fetchone()[0]
    cur = max(0, int(cur))
    if q < 0:
        q = -min(cur, -q)          # 撤回只撤到 0，不写负值
        if q == 0:
            return {"ok": True, "sku_id": sku_id, "day": day, "qty": 0, "total": 0}
    conn.execute(
        "INSERT INTO lost_sale (sku_id, day, hour, qty) VALUES (?,?,?,?)",
        (sku_id, day, h, q))
    conn.commit()
    total = conn.execute(
        "SELECT COALESCE(SUM(qty),0) FROM lost_sale WHERE sku_id=? AND day=?",
        (sku_id, day)).fetchone()[0]
    return {"ok": True, "sku_id": sku_id, "day": day, "qty": q, "total": max(0, int(total))}


def inquiry_totals(day: str | None = None, *, day_from: str | None = None) -> list[dict]:
    """当天各款被询价（想买没货）的件数与金额，按件数从多到少。"""
    day = _today(day)
    rows = connect().execute(
        "SELECT l.sku_id, k.name, k.category, k.price, SUM(l.qty) AS qty "
        "FROM lost_sale l JOIN sku k ON k.sku_id = l.sku_id "
        "WHERE l.day BETWEEN ? AND ? GROUP BY l.sku_id HAVING SUM(l.qty) > 0 "
        "ORDER BY qty DESC", (day_from or day, day)).fetchall()
    return [{"sku_id": r["sku_id"], "name": r["name"], "category": r["category"],
             "qty": int(r["qty"]), "amount": round(r["qty"] * r["price"], 2)}
            for r in rows]


def inquiry_of(sku_id: str, day: str | None = None) -> int:
    """某款当天累计询价件数，收银页显示用。"""
    day = _today(day)
    v = connect().execute(
        "SELECT COALESCE(SUM(qty),0) FROM lost_sale WHERE sku_id=? AND day=?",
        (sku_id, day)).fetchone()[0]
    return max(0, int(v))


def record_sale(sku_id: str, qty: int, hour: int | None = None,
                day: str | None = None) -> dict:
    """记一笔销量。一天可以记多次，累加进 sales。

    返回该品类当天的累计销量，页面直接显示，免得重复录。
    """
    day = _today(day)
    conn = connect()
    row = conn.execute("SELECT price FROM sku WHERE sku_id=?", (sku_id,)).fetchone()
    if row is None:
        raise KeyError(f"没有这个商品: {sku_id}")

    h = max(OPEN_H, min(CLOSE_H - 1, int(hour if hour is not None else hours.now_hour())))
    wd = _date.fromisoformat(day).weekday()
    conn.execute(
        "INSERT INTO sales (sku_id, day, hour, weekday, qty, unit_price) "
        "VALUES (?,?,?,?,?,?)",
        (sku_id, day, h, wd, int(qty), row["price"]))
    conn.commit()

    total = conn.execute(
        "SELECT COALESCE(SUM(qty),0) FROM sales WHERE sku_id=? AND day=?",
        (sku_id, day)).fetchone()[0]
    return {"ok": True, "sku_id": sku_id, "day": day,
            "qty": int(qty), "total": int(total)}


def record_count(sku_id: str, real_qty: int, day: str | None = None) -> dict:
    """盘点：把账面累计结余调成实盘数，差额写成一条「盘点」流水。"""
    day = _today(day)
    conn = connect()
    row = conn.execute("SELECT cost FROM sku WHERE sku_id=?", (sku_id,)).fetchone()
    if row is None:
        raise KeyError(f"没有这个商品: {sku_id}")

    book = 0
    for r in metrics.stock_rows(conn, day):
        if r["sku_id"] == sku_id:
            book = r["qty"]
            break
    diff = int(real_qty) - int(book)

    if diff != 0:
        conn.execute(
            "INSERT INTO stock_move (sku_id, day, type, qty, unit_cost, status) "
            "VALUES (?,?,'盘点',?,?,'已到货')",
            (sku_id, day, diff, row["cost"]))
        conn.commit()

    return {"ok": True, "sku_id": sku_id, "day": day,
            "book": int(book), "real": int(real_qty), "diff": diff}


# ---------------------------------------------------------------- 记分板
def scoreboard(days: int = 30) -> dict:
    """反事实回放：同样的需求，按实际订货 vs 按建议订货，各亏多少钱。"""
    return review.scoreboard(days)


# ---------------------------------------------------------------- 复盘
def day_review(day: str | None = None) -> list[dict]:
    """次日的复盘清单：昨天每一件，预测多少、实际多少、算谁的错。

    返回 [{"sku_id","name","predicted","actual","kind"}]  kind: model/data/human/none
    """
    return review.day_review(day)


# ---------------------------------------------------------------- 自动下单
def auto_lines(day: str | None = None) -> list[dict]:
    """按常规量排出的全部备货量，页面之外也用得到。"""
    day = _today(day)
    conn = connect()
    return [{"sku_id": s["sku_id"], "name": s["name"], "source": s["source"],
             "qty": round(float(s["mu"])), "price": s["price"]} for s in _skus(conn)]


# ---------------------------------------------------------------- 订货清单
def order_list(day: str | None = None) -> dict:
    """明天的备货清单，按「进货」「自制」分开，进货再按供货商分组。

    进货的发给供货商，自制的交给后厨排产。系统不下单，只给量。
    返回 {"day", "purchase", "make", "by_supplier", "summary"}，
    每项 {sku_id, name, category, spec, qty, price, supplier}
    """
    day = _today(day)
    conn = connect()
    wd = _date.fromisoformat(day).weekday()
    context = weather.for_day(conn, day)
    out = {"day": day, "purchase": [], "make": []}
    for s in _skus(conn):
        try:
            factor = weather.factor_for(s["category"], context["condition"], context["overrides"])
            q = int(pipeline.suggest_sku(s["sku_id"], wd, conn, weather_factor=factor,
                                         before_day=day)["tiers"][1]["qty"])
        except Exception:
            q = int(round(float(s["mu"] or 0)))
        item = {"sku_id": s["sku_id"], "name": s["name"], "category": s["category"],
                "spec": s["spec"] or "", "qty": q, "price": float(s["price"]),
                "supplier": (s.get("supplier") or "").strip()}
        if s["source"] == "进货":
            item["supplier"] = item["supplier"] or "未指定供货商"
            out["purchase"].append(item)
        else:
            out["make"].append(item)

    groups = {}
    for x in out["purchase"]:
        groups.setdefault(x["supplier"], []).append(x)
    out["by_supplier"] = [
        {"supplier": k, "kinds": len(v), "qty": sum(i["qty"] for i in v), "items": v}
        for k, v in sorted(groups.items(), key=lambda kv: -sum(i["qty"] for i in kv[1]))
    ]
    out["summary"] = {
        "purchase_kinds": len(out["purchase"]), "purchase_qty": sum(x["qty"] for x in out["purchase"]),
        "make_kinds": len(out["make"]), "make_qty": sum(x["qty"] for x in out["make"]),
        "suppliers": len(out["by_supplier"]),
    }
    return out


def pending_arrivals(day: str | None = None) -> list[dict]:
    """订了还没到的入库单。day 留空就查全部，按到货日排。

    返回 [{day, sku_id, name, spec, supplier, source, qty, amount}]
    """
    conn = connect()
    sql = ("SELECT m.day, m.sku_id, m.qty, m.unit_cost, "
           "s.name, s.spec, s.supplier, s.source, s.category "
           "FROM stock_move m JOIN sku s ON s.sku_id=m.sku_id "
           "WHERE m.status='在途' AND m.type='入库'")
    args = ()
    if day:
        sql += " AND m.day=?"
        args = (day,)
    rows = conn.execute(sql + " ORDER BY m.day, s.category, m.sku_id", args).fetchall()
    return [{"day": r["day"], "sku_id": r["sku_id"], "name": r["name"],
             "spec": r["spec"] or "", "supplier": (r["supplier"] or "").strip(),
             "source": r["source"], "qty": int(r["qty"]),
             "amount": int(r["qty"]) * float(r["unit_cost"] or 0)} for r in rows]


def order_csv(kind: str = "purchase", day: str | None = None,
              supplier: str | None = None) -> bytes:
    """把清单导成 CSV，店长直接发给供货商或后厨。

    进货单默认按供货商分块，一块一张单；指定 supplier 时只出这一家的单。
    """
    import csv
    import io

    data = order_list(day)
    buf = io.StringIO()
    w = csv.writer(buf)
    if kind == "make":
        rows = data["make"]
        w.writerow(["自制备货单", data["day"]])
        w.writerow(["品名", "规格", "数量", "单位"])
        for x in rows:
            w.writerow([x["name"], x["spec"] or "-", x["qty"], "件"])
        w.writerow(["合计", "", sum(x["qty"] for x in rows), "件"])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    blocks = data["by_supplier"]
    if supplier:
        blocks = [b for b in blocks if b["supplier"] == supplier]
    w.writerow(["外购备货单", data["day"], f"共 {sum(b['kinds'] for b in blocks)} 款"])
    for b in blocks:
        w.writerow([])
        w.writerow([f"供货商：{b['supplier']}"])
        w.writerow(["品名", "规格", "数量", "单位"])
        for x in b["items"]:
            w.writerow([x["name"], x["spec"] or "-", x["qty"], "件"])
        w.writerow(["小计", "", b["qty"], "件"])
    if not supplier:
        w.writerow([])
        w.writerow(["合计", "", sum(x["qty"] for x in data["purchase"]), "件"])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


# ---------------------------------------------------------------- 标签打印量
def label_plan(day: str | None = None) -> dict:
    """每款最近一次印的数量，第二天打开默认沿用。返回 {sku_id: qty}。"""
    conn = connect()
    out = {}
    for r in conn.execute(
            "SELECT sku_id, qty FROM label_print ORDER BY id DESC"):
        out.setdefault(r["sku_id"], int(r["qty"]))
    return out


def save_label_plan(plan: dict, day: str | None = None) -> dict:
    """记住这一批打印量。plan 只记大于 0 的款。"""
    day = _today(day)
    conn = connect()
    conn.execute("DELETE FROM label_print WHERE day=?", (day,))
    n = 0
    for sku_id, qty in plan.items():
        if int(qty) > 0:
            conn.execute("INSERT INTO label_print (day, sku_id, qty) VALUES (?,?,?)",
                         (day, sku_id, int(qty)))
            n += 1
    conn.commit()
    return {"ok": True, "day": day, "skus": n}


# ---------------------------------------------------------------- 收银结账
def checkout(cart: list, hour: int | None = None, day: str | None = None) -> dict:
    """一单结账。cart 每项是 (sku_id, 件数) 或 (sku_id, 件数, 成交价)。

    第三项用于临期处理：同一天同一款既可以按正价卖，也可以按处理价卖，
    两笔在 sales.unit_price 上分开记，报表按成交价区分正价收入与处理收入。
    """
    day = _today(day)
    conn = connect()
    h = max(OPEN_H, min(CLOSE_H - 1, int(hour if hour is not None else hours.now_hour())))
    wd = datetime.strptime(day, "%Y-%m-%d").weekday()
    amount = 0.0
    items = 0
    ids = []
    for line in cart:
        sku_id, qty = line[0], int(line[1])
        deal = float(line[2]) if len(line) > 2 and line[2] is not None else None
        if qty <= 0:
            continue
        row = conn.execute("SELECT price, name FROM sku WHERE sku_id=?", (sku_id,)).fetchone()
        if row is None:
            raise KeyError(f"没有这个商品: {sku_id}")
        unit = deal if deal is not None else float(row["price"])
        cur = conn.execute(
            "INSERT INTO sales (sku_id, day, hour, weekday, qty, unit_price) "
            "VALUES (?,?,?,?,?,?)",
            (sku_id, day, h, wd, qty, unit))
        ids.append(int(cur.lastrowid))
        amount += qty * unit
        items += qty
    conn.commit()
    return {"ok": True, "day": day, "items": items, "amount": amount,
            "hour": h, "lines": len(cart), "ids": ids}


def void_sale(ids: list[int], reason: str = "") -> dict:
    """作废一单：把刚写进去的那几行销售删掉（只允许删本单自己的 id）。"""
    ids = [int(i) for i in ids or []]
    if not ids:
        return {"ok": False, "removed": 0}
    conn = connect()
    holes = ",".join("?" * len(ids))
    n = conn.execute(f"DELETE FROM sales WHERE id IN ({holes})", ids).rowcount
    conn.commit()
    return {"ok": True, "removed": int(n or 0)}


# ---------------------------------------------------------------- 商品档案维护
def sku_rows(role: str = "owner") -> list[dict]:
    """列出商品档案。价格、成本、残值和预测参数仅用于店主档案。"""
    columns = "sku_id, barcode, name, category, shelf_life_days, source, spec, supplier"
    if role == "owner":
        columns += ", cost, price, salvage, mu"
    with closing(connect()) as conn:
        return [dict(row) for row in conn.execute(f"SELECT {columns} FROM sku ORDER BY category, sku_id")]


def set_sku_meta(sku_id: str, source: str | None = None,
                 spec: str | None = None, supplier: str | None = None) -> dict:
    """改商品的来源（自制/进货）、规格备注与供货商，决定它进哪张清单。"""
    conn = connect()
    if conn.execute("SELECT 1 FROM sku WHERE sku_id=?", (sku_id,)).fetchone() is None:
        raise KeyError(f"没有这个商品: {sku_id}")
    if source:
        if source not in ("自制", "进货"):
            raise ValueError("来源请选择「自制」或「外购」")
        conn.execute("UPDATE sku SET source=? WHERE sku_id=?", (source, sku_id))
    if spec is not None:
        conn.execute("UPDATE sku SET spec=? WHERE sku_id=?", (spec.strip() or None, sku_id))
    if supplier is not None:
        conn.execute("UPDATE sku SET supplier=? WHERE sku_id=?",
                     (supplier.strip() or None, sku_id))
    conn.commit()
    return {"ok": True, "sku_id": sku_id}


# ---------------------------------------------------------------- 商品档案维护
def update_sku(sku_id: str, cost: float | None = None, price: float | None = None,
               salvage: float | None = None, shelf_life_days: int | None = None) -> dict:
    """改商品档案里的价格与保质期。

    进价、售价、残值决定临界比，保质期决定报废口径，所以这四项必须能改，
    否则换一家店就得改数据库。校验规则：都为正数，售价高于进价，残值低于进价。
    """
    conn = connect()
    row = conn.execute(
        "SELECT cost, price, salvage, shelf_life_days FROM sku WHERE sku_id=?",
        (sku_id,)).fetchone()
    if row is None:
        raise KeyError(f"没有这个商品: {sku_id}")

    new = {
        "cost": float(cost if cost is not None else row["cost"]),
        "price": float(price if price is not None else row["price"]),
        "salvage": float(salvage if salvage is not None else row["salvage"]),
        "shelf_life_days": int(shelf_life_days if shelf_life_days is not None
                               else row["shelf_life_days"]),
    }
    if min(new["cost"], new["price"], new["salvage"]) <= 0:
        raise ValueError("进价、售价、残值都必须大于 0")
    if new["price"] <= new["cost"]:
        raise ValueError("售价必须高于进价，否则每卖一件都在亏")
    if new["salvage"] >= new["cost"]:
        raise ValueError("临期价必须低于成本。")
    if not 1 <= new["shelf_life_days"] <= 7:
        raise ValueError("保质期只支持 1 至 7 天")

    conn.execute(
        "UPDATE sku SET cost=?, price=?, salvage=?, shelf_life_days=? WHERE sku_id=?",
        (new["cost"], new["price"], new["salvage"], new["shelf_life_days"], sku_id))
    conn.commit()
    return {"ok": True, "sku_id": sku_id, **new}


# ---------------------------------------------------------------- 账号
def change_password(username: str, old: str, new: str) -> dict:
    """用户改自己的口令；旧口令不对或新口令不合规抛 ValueError。"""
    auth.change_password(connect(), username, old, new)
    return {"ok": True}


def reset_password(username: str, new: str) -> dict:
    """店主给店员重置口令。"""
    auth.reset_password(connect(), username, new)
    return {"ok": True}


# ---------------------------------------------------------------- 数据导入
def import_read(raw: bytes) -> dict:
    """解一个 CSV 文件，顺手把字段猜出来。

    返回 {"headers", "rows", "guess"}；guess 是 {字段: 列号}，页面里可以改。
    """
    headers, rows = importer.read_bytes(raw)
    return {"headers": headers, "rows": rows, "guess": importer.guess_map(headers)}


def import_check(headers: list, rows: list, mapping: dict) -> dict:
    """逐行校验，不写库。返回 {"ok", "bad", "summary"}。"""
    ok, bad = importer.check(headers, rows, mapping)
    return {
        "ok": ok, "bad": bad,
        "summary": {
            "rows": len(ok) + len(bad), "ok": len(ok), "bad": len(bad),
            "units": sum(r["qty"] for r in ok),
            "days": sorted({r["day"] for r in ok}),
            "skus": len({r["sku_id"] for r in ok}),
        },
    }


def import_commit(ok_rows: list, replace_range: tuple | None = None) -> dict:
    """真正写库。replace_range=(起, 止) 时先清空该区间的销售再写。"""
    return importer.commit(ok_rows, replace_range)


def import_reconcile(day_from: str, day_to: str) -> dict:
    """对账：期初 + 进货 − 报损 = 余额，跟售出、售罄标记对不上的挑出来。"""
    return importer.reconcile(day_from, day_to)


def import_template() -> bytes:
    return importer.template_csv()


# ---------------------------------------------------------------- 商品档案导入
def catalog_template() -> bytes:
    return catalog.template_csv()


def catalog_read(raw: bytes) -> dict:
    """读商品档案表，返回表头、数据行与猜出的字段。"""
    headers, rows = importer.read_bytes(raw)
    return {"headers": headers, "rows": rows, "guess": catalog.guess(headers)}


def catalog_check(headers: list, rows: list) -> dict:
    """逐行校验商品档案，不写库。"""
    mapping = catalog.guess(headers)
    ok, bad = catalog.check(headers, rows, mapping)
    return {"ok": ok, "bad": bad,
            "missing": [k for k in catalog.REQUIRED if k not in mapping]}


def catalog_commit(ok_rows: list) -> dict:
    return catalog.commit(ok_rows)


def add_sku(name: str, category: str, cost: float, price: float, shelf: int,
            spec: str = "", source: str = "", salvage: float = 0,
            supplier: str = "", barcode: str = "") -> dict:
    """手工上架一款新品，编号与条码自动生成。"""
    return catalog.add_one(name, category, cost, price, shelf, spec=spec,
                           source=source, salvage=salvage, supplier=supplier,
                           barcode=barcode)


# ---------------------------------------------------------------- 收工日报
def day_close(day: str | None = None) -> dict:
    """一天的收工账：进多少、卖多少、报损多少、剩多少、几点卖光。

    短保店"卖完"是常态，所以报警的是另外两种情况：
      剩不少 —— 临打烊还剩一堆，明天该少做（报损风险）
      账不平 —— 余额算出负数，说明流水有漏记，要去盘点
    """
    day = _today(day)
    conn = connect()
    mu = {r["sku_id"]: float(r["mu"] or 0)
          for r in conn.execute("SELECT sku_id, mu FROM sku")}
    sold = {r["sku_id"]: int(r["q"] or 0) for r in conn.execute(
        "SELECT sku_id, SUM(qty) q FROM sales WHERE day=? GROUP BY sku_id", (day,))}
    waste = {r["sku_id"]: int(r["q"] or 0) for r in conn.execute(
        "SELECT sku_id, SUM(-qty) q FROM stock_move "
        "WHERE day=? AND type='报损' GROUP BY sku_id", (day,))}
    hour = {r["sku_id"]: int(r["start_hour"]) for r in conn.execute(
        "SELECT sku_id, MIN(start_hour) start_hour FROM stockout_mark "
        "WHERE day=? GROUP BY sku_id", (day,))}

    rows = []
    for r in metrics.stock_rows(conn, day):
        left = int(r["qty"] or 0)
        n_in = left + sold.get(r["sku_id"], 0) + waste.get(r["sku_id"], 0)
        mu_v = mu.get(r["sku_id"], 0) or 1
        if left < 0:
            flag = "账实不符"
        elif left >= mu_v * 0.5:
            flag = "剩余偏多"
        elif hour.get(r["sku_id"], 24) <= 13 and left <= 0:
            flag = "提前售罄"
        else:
            flag = "正常"
        rows.append({
            "sku_id": r["sku_id"], "name": r["name"], "category": r["category"],
            "in": n_in, "sold": sold.get(r["sku_id"], 0),
            "waste": waste.get(r["sku_id"], 0), "left": left,
            "hour": hour.get(r["sku_id"]), "flag": flag,
        })

    summary = {
        "day": day,
        "in": sum(x["in"] for x in rows),
        "sold": sum(x["sold"] for x in rows),
        "waste": sum(x["waste"] for x in rows),
        "left": sum(x["left"] for x in rows),
        "skus": len(rows),
    }
    tips = []
    no_stock = summary["in"] == 0
    summary["no_stock"] = no_stock
    if no_stock:
        # 店家第一次导入多半只有销售流水，没有进货登记。
        # 这时候余额必然是负数，但不能说成「账实不符」，只能说进货没录。
        for x in rows:
            x["flag"] = "未录进货"
        tips.append("当天没有进货登记，剩余与售罄不作判定")
        return {"summary": summary, "rows": rows, "tips": tips}
    if summary["sold"] == 0:
        tips.append("当日无销售记录，请确认门店是否营业")
        return {"summary": summary, "rows": rows, "tips": tips}
    if summary["in"] and summary["sold"] < summary["in"] * 0.1:
        for x in rows:
            if x["flag"] in ("剩余偏多", "提前售罄"):
                x["flag"] = "账未结清"
        tips.append(f"当日仅记录 {summary['sold']} 件，为进货量的 "
                    f"{summary['sold'] / summary['in']:.0%}，账目未结清，剩余与售罄暂不判定")
    else:
        off = [x for x in rows if x["flag"] == "账实不符"]
        if off:
            tips.append(f"{len(off)} 个品类账面为负，存在漏记，建议盘点核对")
        hi = [x for x in rows if x["flag"] == "剩余偏多"]
        if hi:
            tips.append(f"{len(hi)} 个品类收工时剩余偏多（{hi[0]['name']} 等），次日可适度减量")
        early = [x for x in rows if x["flag"] == "提前售罄"]
        if early:
            tips.append(f"{len(early)} 个品类 13 点前售罄（{early[0]['name']} 等），次日可适度增量")
    return {"summary": summary, "rows": rows, "tips": tips}


# ---------------------------------------------------------------- 单品营收
def revenue_by_sku(day_from: str, day_to: str) -> list[dict]:
    """按单品算这段时间的钱：销量、正价收入、处理收入、报损、毛利。

    「正价」与「处理」按成交单价区分：等于档案售价算正价，低于售价算处理。
    """
    conn = connect()
    rows = []
    for r in conn.execute(
        """
        SELECT s.sku_id, s.name, s.category, s.price, s.cost,
               SUM(x.qty) AS sold,
               SUM(CASE WHEN x.unit_price >= s.price - 0.001 THEN x.qty ELSE 0 END) AS full_qty,
               SUM(CASE WHEN x.unit_price >= s.price - 0.001 THEN x.qty * x.unit_price ELSE 0 END) AS full_amt,
               SUM(CASE WHEN x.unit_price < s.price - 0.001 THEN x.qty ELSE 0 END) AS deal_qty,
               SUM(CASE WHEN x.unit_price < s.price - 0.001 THEN x.qty * x.unit_price ELSE 0 END) AS deal_amt,
               SUM(x.qty * s.cost) AS cost_amt
        FROM sales x JOIN sku s ON s.sku_id = x.sku_id
        WHERE x.day BETWEEN ? AND ?
        GROUP BY s.sku_id, s.name, s.category, s.price, s.cost
        ORDER BY full_amt + deal_amt DESC
        """, (day_from, day_to)):
        waste = conn.execute(
            "SELECT COALESCE(SUM(-qty),0) FROM stock_move WHERE sku_id=? AND type='报损' "
            "AND day BETWEEN ? AND ?", (r["sku_id"], day_from, day_to)).fetchone()[0]
        revenue = float(r["full_amt"] or 0) + float(r["deal_amt"] or 0)
        rows.append({
            "sku_id": r["sku_id"], "name": r["name"], "category": r["category"],
            "sold": int(r["sold"] or 0),
            "full_qty": int(r["full_qty"] or 0), "full_amt": float(r["full_amt"] or 0),
            "deal_qty": int(r["deal_qty"] or 0), "deal_amt": float(r["deal_amt"] or 0),
            "waste": int(waste or 0),
            "gross": revenue - float(r["cost_amt"] or 0),
        })
    return rows


# ---------------------------------------------------------------- 新品参考量
def cold_start_qty(sku_id: str, weeks: int = 4) -> dict | None:
    """还没卖过的新品，给一个「参考同类」的量。

    取同品类在售单品最近 weeks 周的日均销量中位数，乘以星期系数（不乘，保持简单），
    只作参考，界面上必须标明是冷启动，不是模型预测。
    """
    conn = connect()
    row = conn.execute("SELECT category, mu FROM sku WHERE sku_id=?", (sku_id,)).fetchone()
    if row is None:
        return None
    if float(row["mu"] or 0) > 0:
        return None
    if conn.execute("SELECT 1 FROM sales WHERE sku_id=? LIMIT 1", (sku_id,)).fetchone():
        return None
    peers = [r[0] for r in conn.execute(
        "SELECT sku_id FROM sku WHERE category=? AND sku_id<>? AND mu>0",
        (row["category"], sku_id))]
    if not peers:
        return None
    start = (_date.fromisoformat(metrics.biz_day())
             - timedelta(days=weeks * 7)).isoformat()
    means = []
    for p in peers:
        q = conn.execute("SELECT COALESCE(SUM(qty),0) FROM sales WHERE sku_id=? AND day>=?",
                         (p, start)).fetchone()[0]
        means.append(float(q) / (weeks * 7))
    means.sort()
    mid = means[len(means) // 2]
    return {"qty": max(1, int(round(mid))), "peers": len(means),
            "category": row["category"], "median": mid}

