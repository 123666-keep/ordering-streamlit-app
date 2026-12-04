"""Prepare, confirm, and export the next day's orders."""
from datetime import date, timedelta
from html import escape

import pandas as pd
import streamlit as st

import shop_ui
from core import api
from core.metrics import biz_day
from core.readiness import readiness

shop_ui.page("备货决策", "🧮")
user = shop_ui.guard()
base = biz_day()
next_business_day = date.fromisoformat(base) + timedelta(days=1)
tomorrow = api.calendar_today() + timedelta(days=1)
selected_day = max(next_business_day, st.session_state.get("order_selected_day") or next_business_day)
target = selected_day.isoformat()

def select_day(day):
    st.session_state["order_selected_day"] = day


def target_date_input():
    date_key = f"order_date_{target}"
    day = st.date_input("备货日期", value=selected_day, min_value=next_business_day,
                        max_value=max(tomorrow, next_business_day) + timedelta(days=90), key=date_key)
    if day is not None and day != selected_day:
        select_day(day)
        st.rerun()
    if tomorrow >= next_business_day and selected_day != tomorrow:
        st.button("切到明日", on_click=select_day, args=(tomorrow,), width="stretch")


def confirmed_items(products, decisions):
    return [dict(row, qty=decisions[row["sku_id"]]["qty"]) for row in products
            if decisions.get(row["sku_id"], {}).get("qty", 0) > 0]


def show_confirmed_orders(confirmed, day):
    purchase, production = st.tabs(["外购备货单", "自制备货单"])
    with purchase:
        suppliers = {}
        for row in confirmed:
            if row["source"] in ("进货", "外购"):
                suppliers.setdefault(row["supplier"] or "未指定供货商", []).append(row)
        for supplier, rows in sorted(suppliers.items()):
            with st.expander(f"{supplier} · {len(rows)} 款 · {sum(row['qty'] for row in rows)} 件"):
                data = pd.DataFrame([{"品名": row["name"], "数量": row["qty"], "规格": row["spec"] or "—",
                                      "编号": row["sku_id"]} for row in rows])
                shop_ui.table(data)
                st.download_button("导出外购备货单", data.to_csv(index=False).encode("utf-8-sig"),
                                   f"外购备货单_{supplier}_{day}.csv", "text/csv", key=f"supplier_{supplier}")
        if not suppliers:
            st.caption("暂无已确认的外购备货。")
    with production:
        rows = [{"品名": row["name"], "产量": row["qty"], "规格": row["spec"] or "—", "编号": row["sku_id"]}
                for row in confirmed if row["source"] == "自制"]
        if rows:
            data = pd.DataFrame(rows)
            shop_ui.table(data)
            st.download_button("导出自制备货单", data.to_csv(index=False).encode("utf-8-sig"),
                               f"自制备货单_{day}.csv", "text/csv")
        else:
            st.caption("暂无已确认的自制备货。")


scene_detail = f"备货日 · {target}"
if user["role"] != "owner":
    condition = api.weather_condition(target)
    if condition:
        forecast = {"雨": "有雨", "雪": "有雪", "寒潮": "降温"}.get(condition, condition)
        prefix = "次日" if selected_day in (next_business_day, tomorrow) else "当日"
        scene_detail += f" · {prefix}{forecast}"
    shop_ui.scene("备货决策", detail=scene_detail, icon="order")
    with shop_ui.card("已确认备货单"):
        with st.popover("查看备货日", width="content"):
            target_date_input()
        decisions = api.decisions(target, quantities_only=True)
        confirmed = confirmed_items(api.sku_rows(user["role"]), decisions)
        if confirmed:
            total_qty = sum(row["qty"] for row in confirmed)
            shop_ui.facts([("确认合计", f"{total_qty:,} 件")], css_class="mis_summary")
            show_confirmed_orders(confirmed, target)
        else:
            st.caption("该日暂无已确认备货单。")
    st.stop()

with st.container(key="mis_order_top"):
    heading = st.container(key="mis_order_heading")
    conditions = st.container(key="mis_order_context")

with heading:
    shop_ui.scene("备货决策", detail=scene_detail, icon="order")


@st.cache_data(ttl=600, max_entries=8, scope="session", show_spinner=False)
def target_weather(day, revision):
    return api.weather_for_day(day, fetch=True)


@st.cache_data(ttl=600, max_entries=3, scope="session", show_spinner="正在测算备货量")
def build_plan(day, revision, weather_day):
    plan = []
    for row in api.sku_rows("owner"):
        item = {**row, "source": "外购" if row["source"] == "进货" else row["source"],
                "prediction": None, "tiers": [], "recommendation": round(float(row["mu"] or 0)),
                "basis": "按档案均量", "weather": api.weather_adjustment(weather_day)}
        cold = api.cold_start_qty(row["sku_id"])
        if cold:
            item.update(recommendation=int(cold["qty"]),
                        basis=f"新品参考 · 同类日销量中位数 {cold['median']:.0f} 件")
        else:
            try:
                advice = api.suggest(row["sku_id"], day, weather_day=weather_day)
                item["prediction"] = advice["prediction"]
                item["weather"] = advice["weather"]
                item["tiers"] = advice["tiers"]
                if advice.get("optimum"):
                    item.update(recommendation=int(round(advice["optimum"]["qty"])), basis="报童模型建议")
                elif item["tiers"]:
                    item.update(recommendation=int(item["tiers"][1]["qty"]), basis="取中档")
            except ValueError:
                pass
        plan.append(item)
    return plan


weather_day = target_weather(target, shop_ui.data_version())
plan = build_plan(target, shop_ui.data_version(), weather_day)

if not plan:
    st.info("在设置中建立商品档案，即可开始备货。")
    st.stop()

by_id = {row["sku_id"]: row for row in plan}
done = api.decisions(target)
confirmed_count = sum(entry["qty"] > 0 for sku, entry in done.items() if sku in by_id)
drafts = st.session_state.setdefault("order_drafts", {})
draft = drafts.setdefault(target, {})
versions = st.session_state.setdefault("order_qty_versions", {})


def edit_qty(day, sku_id, widget_key):
    st.session_state["order_drafts"][day][sku_id] = st.session_state[widget_key] or 0


def choose_tier(day, sku_id, value):
    st.session_state["order_drafts"][day][sku_id] = min(999, value)
    versions = st.session_state["order_qty_versions"]
    versions[day, sku_id] = versions.get((day, sku_id), 0) + 1


def saved_quantity(row):
    return done.get(row["sku_id"], {}).get("qty", row["recommendation"])


quantities = {sku_id: min(999, draft.get(sku_id, saved_quantity(row))) for sku_id, row in by_id.items()}
positive = {sku_id: qty for sku_id, qty in quantities.items() if qty > 0}
suppliers = {by_id[key]["supplier"] or "未指定" for key in positive if by_id[key]["source"] == "外购"}
total_qty = sum(positive.values())
total_cost = shop_ui.money(sum(qty * by_id[key]["cost"] for key, qty in positive.items()))
updates = {sku_id: qty for sku_id, qty in quantities.items()
           if done.get(sku_id, {}).get("qty", 0) != qty}
overview = [
    ("在售商品", f"{len(plan)} 款", "", ""),
    ("建议备货", f"{sum(row['recommendation'] for row in plan):,} 件", "", ""),
    ("建议备货成本", shop_ui.money(sum(row["recommendation"] * row["cost"] for row in plan)), "", "sage"),
    ("已确认", f"{confirmed_count} / {len(plan)} 款", "", ""),
]

status = {
    "manual": "人工设定", "forecast": "自动预报", "off": "未设天气",
    "location": "待配置门店位置", "out_of_range": "超出预报日期",
    "unavailable": "预报暂不可用", "pending": "等待预报",
}[weather_day["status"]]
description = [weather_day["condition"] or status]
if weather_day["temp_high"] is not None and weather_day["temp_low"] is not None:
    low, high = weather_day["temp_low"], weather_day["temp_high"]
    description.append(f"{high:g} °C" if low == high else f"{low:g}–{high:g} °C")
context = [weather_day["city"], status if weather_day["condition"] else ""]
factor_rows = sorted({(row["category"], row["weather"]["factor"]) for row in plan
                      if row["weather"]["factor"] != 1.0})
date_label = f"{selected_day.month}月{selected_day.day}日"
with conditions:
    with st.container(key="mis_weather_panel", border=True):
        st.html(f'<div class="mis-weather-lead"><h2>目标日天气</h2>'
                f'<strong>{escape(" · ".join(description))}</strong>'
                f'<small>{escape(" · ".join(filter(None, context)))}</small></div>')
        shop_ui.facts([(category, f"×{factor:.2f}") for category, factor in factor_rows]
                 or [("需求系数", "×1.00")], css_class="mis_weather_factors")
        with st.popover(date_label, help="日期与天气", width="content"):
            st.caption(" · ".join(filter(None, context)) or status)
            target_date_input()
            with st.container(key="mis_order_weather_detail"):
                shop_ui.facts([(category, f"×{factor:.2f}") for category, factor in factor_rows]
                              or [("需求系数", "×1.00")])
            manual = weather_day["condition"] if weather_day["source"] == "manual" else None
            default_option = "跟随系统设置"
            options = [default_option, *api.WEATHER_CONDITIONS]
            with st.form(f"order_weather_{target}_{manual}", border=False):
                choice = st.selectbox("目标日天气", options, index=options.index(manual or default_option))
                condition = None if choice == default_option else choice
                if st.form_submit_button("应用天气", type="primary", width="stretch") and condition != manual:
                    api.set_manual_weather(target, condition)
                    target_weather.clear()
                    build_plan.clear()
                    shop_ui.refresh_data()
                    st.session_state["order_weather_notice"] = (
                        "已切回自动预报" if condition is None else f"已应用天气：{condition}"
                    )
                    st.rerun()
            if weather_day["status"] == "unavailable" and st.button("重试预报", width="stretch"):
                shop_ui.refresh_data()
                st.rerun()

if weather_notice := st.session_state.pop("order_weather_notice", None):
    st.success(weather_notice)

with st.container(key="mis_order_overview"):
    shop_ui.kpis(overview)
    overview_rows = "".join(
        f'<div><span>{escape(label)}</span><strong>{escape(str(value))}</strong></div>'
        for label, value, detail, tone in overview
    )
    with st.expander("建议备货概况", expanded=False):
        st.html(f'<div class="mis-overview-rows mis-overview-mobile">{overview_rows}</div>')

with st.container(key="mis_order_mobile_navigation"):
    view = st.segmented_control("备货内容", ["list", "forecast", "confirmed"], default="list",
                                format_func=lambda value: {"list": "备货清单", "forecast": "预测依据",
                                                          "confirmed": "已确认单"}[value],
                                key="order_mobile_view", required=True, width="stretch",
                                label_visibility="collapsed")
    st.html(f'<span class="mis-order-view" data-view="{view}" aria-hidden="true"></span>')

ready = readiness()
issues = api.data_issues()
blocking = any(issue["severity"] == "block" for issue in issues)
if issues or ready["mode"] != "full":
    with st.expander(f"数据检查 · {len(issues)} 项提示", expanded=blocking):
        if ready["mode"] != "full":
            st.caption(f"{ready['label']} · {ready['advice']}")
        for issue in issues:
            st.text(" · ".join(filter(None, (issue["name"], issue["message"], issue["fix_hint"]))))

if last_confirmation := st.session_state.pop("order_confirmation", None):
    st.success(last_confirmation)


def save_plan():
    try:
        api.confirm_order_plan(updates, target, user["username"], plan=by_id)
    except (ValueError, KeyError) as error:
        st.error(str(error))
    else:
        st.session_state["order_confirmation"] = f"已确认 {len(positive)} 款 · {total_qty:,} 件"
        drafts.pop(target, None)
        st.rerun()


@st.dialog("核对备货单")
def review_plan():
    with st.container(key="mis_order_review_sheet"):
        source_items = []
        for source in ("外购", "自制"):
            rows = [(sku_id, qty) for sku_id, qty in positive.items() if by_id[sku_id]["source"] == source]
            if rows:
                source_items.append(
                    f'<div class="mis-review-source"><span class="mis-review-source-name">{source}</span>'
                    f'<span class="mis-review-source-meta">{len(rows)} 款 · {sum(qty for sku_id, qty in rows)} 件</span></div>')
        st.html(f'<div class="mis-order-review-summary"><p class="mis-order-review-date">'
                f'{escape(date_label)}备货 · 共 {len(positive)} 款商品</p>'
                '<div class="mis-order-review-totals">'
                '<div class="mis-review-metric"><div class="mis-review-label">备货合计</div>'
                f'<div class="mis-review-value-row"><span class="mis-review-value">{total_qty:,}</span><small> 件</small></div></div>'
                '<div class="mis-review-metric"><div class="mis-review-label">预计金额</div>'
                f'<div class="mis-review-value-row"><span class="mis-review-value">{escape(total_cost)}</span></div></div></div>'
                f'<div class="mis-order-review-sources">{"".join(source_items)}</div></div>')
        with st.expander(f"商品明细 · {len(positive)} 款"):
            lines = "".join(f'<li><span>{escape(by_id[sku_id]["name"])}</span><strong>{qty} 件</strong></li>'
                            for sku_id, qty in positive.items())
            st.html(f'<ul class="mis-order-review-items">{lines}</ul>')
        if blocking:
            st.warning("请先处理数据异常。")
        with st.container(key="mis_order_review_actions", horizontal=True):
            if st.button("返回修改", key="order_review_back", width="stretch"):
                st.rerun()
            if st.button("确认备货", key="order_dialog_confirm", type="primary",
                         width="stretch", disabled=blocking or not updates):
                save_plan()


with st.container(key="mis_order_workspace"):
    work = st.container(key="mis_order_list")
    sidebar = st.container(key="mis_order_side")

with work, shop_ui.card("备货工作单", key="mis_order_list_card"):
    with st.container(key="mis_filter_pair"):
        category = st.selectbox("品类", ["全部", *sorted({row["category"] for row in plan})], key="order_category")
        search = st.text_input("查找商品", placeholder="品名、编号或短码", key="order_search").strip().casefold()
    filtered = [
        row for row in plan
        if (category == "全部" or row["category"] == category) and
        any(search in str(row.get(field) or "").casefold() for field in ("name", "sku_id", "barcode"))
    ]
    if st.session_state.get("order_filter") != (category, search):
        st.session_state.update(order_filter=(category, search), order_page=1)
    st.html('<div class="mis-order-columns"><span>商品 / 建议</span><span>备货量</span></div>')
    for row in shop_ui.pager(filtered, "order"):
        sku_id = row["sku_id"]
        prediction = row["prediction"]
        with st.container(key=f"mis_order_row_{sku_id}"):
            shop_ui.product(row, f"{row['category']} · {row['source']}" + (f" · {row['spec']}" if row["spec"] else ""))
            shop_ui.facts([
                ("预测需求", f"{prediction['value']} 件" if prediction else "—"),
                ("建议备货", f"{row['recommendation']} 件"),
            ], css_class="mis_order_facts")
            version = versions.get((target, sku_id), 0)
            widget_key = f"order_qty_{target}_{sku_id}_{version}_{saved_quantity(row)}"
            st.number_input("备货量", min_value=0, max_value=999, step=1, key=widget_key,
                            value=min(999, draft.get(sku_id, saved_quantity(row))),
                            on_change=edit_qty, args=(target, sku_id, widget_key))
    if not filtered:
        st.caption("没有匹配的商品。")

with sidebar:
    with shop_ui.card("备货汇总", key="mis_order_summary"):
        shop_ui.facts([("备货合计", f"{total_qty:,} 件"), ("供货商", f"{len(suppliers)} 家"),
                  ("预计金额", total_cost)], css_class="mis_summary")
        with st.container(key="mis_order_action"):
            shop_ui.action_total(f"备货合计 · {total_qty:,} 件", total_cost)
            confirm = st.button("确认备货", type="primary", width="stretch", disabled=blocking or not updates)
        if confirm:
            save_plan()
        if blocking:
            st.caption("请先处理数据异常。")

    with st.container(key="mis_order_mobile_submit"):
        if st.button(f"核对备货单 · {len(positive)} 款", key="order_mobile_review",
                     type="primary", width="stretch"):
            review_plan()

    with st.container(key="mis_order_forecast"), st.expander(
            "单品预测依据", expanded=view == "forecast", key=f"order_forecast_{view}"):
        selected = st.selectbox("选择商品", list(by_id), index=list(by_id).index(
            next((row["sku_id"] for row in plan if row["name"] == "牛角包"), plan[0]["sku_id"])),
            format_func=lambda sku_id: f"{by_id[sku_id]['name']} · {sku_id}", key="order_detail")
        item = by_id[selected]
        shop_ui.product(item, item["basis"])
        prediction = item["prediction"]
        if prediction:
            shop_ui.facts([("需求预测", f"{prediction['value']} 件"),
                      ("预测区间", f"{prediction['lo']}–{prediction['hi']} 件"),
                      ("区间目标", shop_ui.pct(prediction["level"]))])
        adjustment = item["weather"]
        if adjustment["condition"]:
            if adjustment["factor"] != 1.0:
                shop_ui.facts([("基准需求", f"{prediction['base_value']} 件"),
                          ("天气系数", f"{adjustment['condition']} ×{adjustment['factor']:.2f}")])
            else:
                st.caption(f"{adjustment['condition']} · {adjustment['explanation']}")
        if item["tiers"]:
            st.html('<h3 class="mis-tier-heading">三档备货</h3>')
            with st.container(key="mis_tier_options"):
                for tier in item["tiers"]:
                    label = f"{tier['name']} · {tier['qty']}件"
                    st.button(label, key=f"tier_{tier['key']}", width="stretch",
                              help="填入备货量", on_click=choose_tier, args=(target, selected, tier["qty"]))

with sidebar, shop_ui.card("已确认备货单", key="mis_order_confirmed"):
    show_confirmed_orders(confirmed_items(plan, done), target)
