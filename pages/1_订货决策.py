"""Prepare, confirm, and export the next day's orders."""
from datetime import date, timedelta
from html import escape

import pandas as pd
import streamlit as st

import ui
from core import api
from core.metrics import biz_day
from core.readiness import readiness

ui.page("订货决策", "🧮")
user = ui.guard()
owner = user["role"] == "owner"
base = biz_day()
target = (date.fromisoformat(base) + timedelta(days=1)).isoformat()

ui.scene("订货决策", "核对需求和实订量，确认后导出采购单或生产计划。",
         detail=f"计划到货日 · {target}", icon="order")


@st.cache_data(ttl=600, max_entries=3, scope="session", show_spinner="正在测算订货量")
def build_plan(day, revision, role):
    plan = []
    for row in api.sku_rows("owner"):
        item = {**row, "source": "外购" if row["source"] == "进货" else row["source"],
                "prediction": None, "tiers": [], "recommendation": round(float(row["mu"] or 0)),
                "basis": "按档案均量"}
        cold = api.cold_start_qty(row["sku_id"])
        if cold:
            item.update(recommendation=int(cold["qty"]),
                        basis=f"新品参考 · 同类日销量中位数 {cold['median']:.0f} 件")
        else:
            try:
                item["prediction"] = api.predict(row["sku_id"], day)
                advice = api.suggest(row["sku_id"], day)
                item["tiers"] = advice["tiers"]
                if advice.get("optimum"):
                    item.update(recommendation=int(round(advice["optimum"]["qty"])), basis="报童模型建议")
                elif item["tiers"]:
                    item.update(recommendation=int(item["tiers"][1]["qty"]), basis="取中档")
            except ValueError:
                pass
        if role != "owner":
            for field in ("cost", "salvage", "mu"):
                item.pop(field, None)
        plan.append(item)
    return plan


plan = build_plan(target, ui.data_version(), user["role"])
if not plan:
    st.info("在设置中建立商品档案，即可开始备货。")
    st.stop()

by_id = {row["sku_id"]: row for row in plan}
done = api.decisions(target)
confirmed_count = sum(entry["qty"] > 0 for sku, entry in done.items() if sku in by_id)
summary = [
    ("在售商品", f"{len(plan)} 款", "本次工作单", ""),
    ("建议订货", f"{sum(row['recommendation'] for row in plan):,} 件", "全店建议合计", ""),
]
if owner:
    summary.append(("建议进货成本", ui.money(sum(row["recommendation"] * row["cost"] for row in plan)),
                    "按商品档案进价", "sage"))
else:
    summary.append(("已确认件数", f"{sum(entry['qty'] for sku, entry in done.items() if sku in by_id):,} 件",
                    "店主确认的数量", "sage"))
summary.append(("已确认", f"{confirmed_count} / {len(plan)} 款", "按实订数量统计", ""))
ui.kpis(summary)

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

if st.session_state.get("order_day") != target:
    st.session_state.update(order_day=target, order_draft={}, order_qty_versions={})
draft = st.session_state["order_draft"] if owner else {}


def edit_qty(sku_id, widget_key):
    st.session_state["order_draft"][sku_id] = st.session_state[widget_key] or 0


def choose_tier(sku_id, value):
    st.session_state["order_draft"][sku_id] = min(999, value)
    versions = st.session_state["order_qty_versions"]
    versions[sku_id] = versions.get(sku_id, 0) + 1


def saved_quantity(row):
    return done.get(row["sku_id"], {}).get("qty", row["recommendation"])


with st.container(key="mis_order_workspace"):
    work = st.container()
    sidebar = st.container()

with work, ui.card("备货工作单", "调整实订量，筛选和翻页会保留本次修改。" if owner else "查阅建议与店主已确认的备货安排。"):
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
    for row in ui.pager(filtered, "order"):
        sku_id = row["sku_id"]
        prediction = row["prediction"]
        with st.container(key=f"mis_order_row_{sku_id}"):
            ui.product(row, f"{row['category']} · {row['source']}" + (f" · {row['spec']}" if row["spec"] else ""))
            ui.facts([
                ("预测需求", f"{prediction['value']} 件" if prediction else "—"),
                ("建议订货", f"{row['recommendation']} 件"),
            ], css_class="mis_order_facts")
            if owner:
                version = st.session_state["order_qty_versions"].get(sku_id, 0)
                widget_key = f"order_qty_{target}_{sku_id}_{version}"
                st.number_input("实订量", min_value=0, max_value=999, step=1, key=widget_key,
                                value=min(999, draft.get(sku_id, saved_quantity(row))),
                                on_change=edit_qty, args=(sku_id, widget_key))
            else:
                actual = done.get(sku_id)
                ui.facts([("实订量", f"{actual['qty']} 件" if actual else "待确认")])
    if not filtered:
        st.caption("没有匹配的商品。")

with sidebar:
    with ui.card("备货汇总"):
        if owner:
            quantities = {sku_id: min(999, draft.get(sku_id, saved_quantity(row))) for sku_id, row in by_id.items()}
        else:
            quantities = {sku_id: entry["qty"] for sku_id, entry in done.items() if sku_id in by_id}
        positive = {sku_id: qty for sku_id, qty in quantities.items() if qty > 0}
        suppliers = {by_id[key]["supplier"] or "未指定" for key in positive if by_id[key]["source"] == "外购"}
        total_qty = sum(positive.values())
        fields = [("实订合计" if owner else "确认合计", f"{sum(positive.values()):,} 件"),
                  ("供货商", f"{len(suppliers)} 家")]
        if owner:
            total_cost = ui.money(sum(qty * by_id[key]["cost"] for key, qty in positive.items()))
            fields.append(("预计金额", total_cost))
        ui.facts(fields, css_class="mis_summary")
        if owner:
            updates = {sku_id: qty for sku_id, qty in quantities.items()
                       if done.get(sku_id, {}).get("qty", 0) != qty}
            with st.container(key="mis_order_action"):
                if updates and not blocking:
                    ui.action_total(f"实订合计 · {total_qty:,} 件", total_cost, active=True)
                confirm = st.button("确认订货", type="primary", width="stretch", disabled=blocking or not updates)
            if confirm:
                try:
                    api.confirm_order_plan(updates, target, user["username"])
                except (ValueError, KeyError) as error:
                    st.error(str(error))
                else:
                    st.session_state["order_confirmation"] = f"已确认 {len(positive)} 款 · {total_qty:,} 件"
                    st.session_state["order_draft"] = {}
                    st.rerun()
            if blocking:
                st.caption("处理数据检查中的必填事项后即可确认。")
        else:
            st.caption("店主可以修改和确认订货。")

    with st.expander("单品预测依据"):
        selected = st.selectbox("选择商品", list(by_id), index=list(by_id).index(
            next((row["sku_id"] for row in plan if row["name"] == "牛角包"), plan[0]["sku_id"])),
            format_func=lambda sku_id: f"{by_id[sku_id]['name']} · {sku_id}", key="order_detail")
        item = by_id[selected]
        ui.product(item, item["basis"])
        prediction = item["prediction"]
        if prediction:
            ui.facts([("需求预测", f"{prediction['value']} 件"),
                      ("预测区间", f"{prediction['lo']}–{prediction['hi']} 件"),
                      ("区间目标", ui.pct(prediction["level"]))])
        if item["tiers"]:
            st.html('<h3 class="mis-tier-heading">三档备货</h3>')
            with st.container(key="mis_tier_options"):
                for tier in item["tiers"]:
                    label = f"{tier['name']} · {tier['qty']} 件"
                    if owner:
                        st.button(label, key=f"tier_{tier['key']}", width="stretch",
                                  on_click=choose_tier, args=(selected, tier["qty"]))
                    else:
                        st.html(f'<div class="mis-tier-choice">{escape(label)}</div>')
            if owner:
                st.caption("点击档位可填入该商品的实订量。")

with ui.card("订货单", f"{target} · 按已确认实订量生成"):
    confirmed = [dict(row, qty=done[row["sku_id"]]["qty"]) for row in plan
                 if done.get(row["sku_id"], {}).get("qty", 0) > 0]
    purchase, production = st.tabs(["外购采购单", "自制生产计划"])
    with purchase:
        suppliers = {}
        for row in confirmed:
            if row["source"] == "外购":
                suppliers.setdefault(row["supplier"] or "未指定供货商", []).append(row)
        for supplier, rows in sorted(suppliers.items()):
            with st.expander(f"{supplier} · {len(rows)} 款 · {sum(row['qty'] for row in rows)} 件"):
                data = pd.DataFrame([{"品名": row["name"], "数量": row["qty"], "规格": row["spec"] or "—",
                                      "编号": row["sku_id"]} for row in rows])
                ui.table(data)
                st.download_button("导出采购单", data.to_csv(index=False).encode("utf-8-sig"),
                                   f"采购单_{supplier}_{target}.csv", "text/csv", key=f"supplier_{supplier}")
        if not suppliers:
            st.caption("暂无已确认的外购订单。")
    with production:
        rows = [{"品名": row["name"], "产量": row["qty"], "规格": row["spec"] or "—", "编号": row["sku_id"]}
                for row in confirmed if row["source"] == "自制"]
        if rows:
            data = pd.DataFrame(rows)
            ui.table(data)
            st.download_button("导出生产计划", data.to_csv(index=False).encode("utf-8-sig"),
                               f"生产计划_{target}.csv", "text/csv")
        else:
            st.caption("暂无已确认的自制计划。")
