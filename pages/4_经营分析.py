"""Sales, loss, unmet demand, and forecast evaluation."""
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

import shop_ui
import viz
from core import api, board
from core.metrics import biz_day

shop_ui.page("经营分析", "📊")
user = shop_ui.guard()
shop_ui.need_owner(user, "经营分析")

with st.container(key="mis_analytics_head"):
    shop_ui.scene("经营分析", icon="board")
    with st.container(key="mis_period"):
        days = st.segmented_control("统计范围", [14, 28, 56], default=28, required=True,
                                    format_func=lambda value: f"近 {value} 天", key="analytics_days",
                                    label_visibility="collapsed", width="stretch")

trend = board.daily_trend(days)
if not trend:
    st.info("暂无销售数据。")
    st.stop()

start, end = trend[0]["day"], trend[-1]["day"]
trend_caption = f"{start} 至 {end}"
if end == biz_day():
    trend_caption += " · 含当日"
categories = board.category_loss(days)
waste_qty = sum(row["waste_qty"] for row in categories)
waste_cost = sum(row["waste_cost"] for row in categories)
arrived = sum(row["in_qty"] for row in categories)
waste_rate = waste_qty / arrived if arrived else None
revenue = sum(row["revenue"] for row in trend)
gross = sum(row["gross"] for row in trend)
stockouts = sum(row["stockouts"] for row in trend)
product_days = len(api.sku_rows()) * len(trend)
stockout_share = stockouts / product_days if product_days else None
inquiries = api.inquiry_totals(end, day_from=start)
inquiry_qty = sum(row["qty"] for row in inquiries)
inquiry_value = sum(row["amount"] for row in inquiries)

shop_ui.kpis([
    ("销售额", shop_ui.money(revenue, 0), "", ""),
    ("毛利额", shop_ui.money(gross, 0), f"毛利率 {shop_ui.pct(gross / revenue)}" if revenue else "", "sage"),
    ("报损率", shop_ui.pct(waste_rate) if waste_rate is not None else "—", "", "rust"),
    ("询价件数", f"{inquiry_qty:,} 件", "", ""),
])


@st.cache_data(ttl=600, scope="session", max_entries=4, show_spinner=False)
def evaluation(days, revision):
    return api.scoreboard(days)


with st.container(key="mis_analytics_grid"):
    with shop_ui.card("销量与到货趋势", detail=trend_caption, key="mis_sales_trend"):
        series = [{"name": "售出", "color": "#694631", "values": [row["sold"] for row in trend]},
                  {"name": "已到货", "color": "#9B7955", "dashed": True, "values": [row["ordered"] for row in trend]}]
        st.markdown(viz.line_chart([row["day"][5:] for row in trend], series, unit="件"), unsafe_allow_html=True)
        with st.expander("单品销售明细与导出"):
            rows = api.revenue_by_sku(start, end)
            if rows:
                data = pd.DataFrame([{"商品": row["name"], "销量": row["sold"], "正价销量": row["full_qty"],
                                      "正价收入": row["full_amt"], "临期销量": row["deal_qty"],
                                      "临期收入": row["deal_amt"], "报损件数": row["waste"],
                                      "毛利": row["gross"], "品类": row["category"], "编号": row["sku_id"]}
                                     for row in rows])
                shop_ui.table(data, height=325, column_config={field: st.column_config.NumberColumn(format="¥%.2f")
                                                         for field in ("正价收入", "临期收入", "毛利")})
                st.download_button("导出销售明细", data.to_csv(index=False).encode("utf-8-sig"),
                                   f"销售明细_{start}_{end}.csv", "text/csv", on_click="ignore")
            else:
                st.caption("暂无销售记录。")

    with st.container(border=True, key="mis_analysis_risks"):
        with shop_ui.card("报损分析", detail=f"{waste_qty:,} 件 · {shop_ui.money(waste_cost)}", key="mis_waste"):
            st.html(viz.loss_chart(categories))
            with st.expander("品类报损明细"):
                shop_ui.table([{"品类": row["category"], "报损": shop_ui.money(row["waste_cost"]),
                           "报损率": shop_ui.pct(row["waste_rate"]), "售罄次数": row["soldout_days"],
                           "入库件数": row["in_qty"]} for row in categories])

        with shop_ui.card("缺货与询价", key="mis_shortage"):
            shop_ui.facts([("售罄占比", shop_ui.pct(stockout_share) if stockout_share is not None else "—"),
                      ("售罄单品日", f"{stockouts:,} / {product_days:,}"),
                      ("询价件数", f"{inquiry_qty:,} 件"),
                      ("询价估算金额", shop_ui.money(inquiry_value))], css_class="mis_shortage_facts")
            if inquiries:
                with st.expander("询价登记明细"):
                    shop_ui.table([{"商品": row["name"], "询价件数": row["qty"], "对应金额": shop_ui.money(row["amount"]),
                               "品类": row["category"]} for row in inquiries])

    with shop_ui.card("备货代价回放", detail=f"近 {days} 天", key="mis_replay"):
        replay = evaluation(days, shop_ui.data_version())
        if replay["days"]:
            shop_ui.facts([("按实际备货", shop_ui.money(replay["money_actual"])),
                      ("按模型建议", shop_ui.money(replay["money_model"])),
                      ("估算差额", shop_ui.money(replay["money_saved"]))], css_class="mis_replay_facts")
        with st.expander("预测误差与归因"):
            report = Path(__file__).resolve().parents[1] / "docs" / "eval_wape.csv"
            if report.is_file():
                evidence = pd.read_csv(report)
                selected = evidence[evidence["口径"].str.contains("补齐|销量|干净日")]
                st.markdown("**仿真回测**")
                shop_ui.table([{"口径": row["口径"], "MAPE": f"{row['MAPE']:.1f}%", "WAPE": f"{row['WAPE']:.1f}%",
                           "偏差": f"{row['WPE']:+.1f}%", "样本": int(row["样本"])}
                          for _, row in selected.iterrows()])
            kinds = {"model": "预测偏差", "data": "售罄影响", "human": "人工调整", "none": "偏差较小"}
            shop_ui.table([{"商品": row["name"], "预测值": row["predicted"], "实售": row["actual"],
                       "误差率": "—" if row["kind"] == "data" else
                       f"{(row['actual'] - row['predicted']) / max(row['predicted'], 1):+.0%}",
                       "归因": kinds.get(row["kind"], "待核对")} for row in api.day_review(end)])
    with shop_ui.card("近期经营建议", key="mis_recommendations"):
        tips = board.headline(days)
        if tips:
            items = "".join(f'<li><div class="mis-insight-head"><strong>{escape(tip["sku"])}</strong>'
                            f'<small>{escape(tip["kind"])}</small></div>'
                            f'<p>{escape(tip["text"])}</p></li>' for tip in tips)
            st.html(f'<ul class="mis-insights">{items}</ul>')
        else:
            st.caption("暂无经营建议。")
