"""Create regular-price and clearance-price labels from a print worksheet."""
from datetime import timedelta
import json

import streamlit as st

import shop_ui
from core import api, labels
from core.hours import now

shop_ui.page("标签打印", "🏷️")
shop_ui.guard()
shop_ui.scene("打印商品标签", icon="labels")

if not labels.FONT_OK:
    st.warning("找不到中文字体。请检查应用自带的标签字体文件。")
    st.stop()


@st.cache_data(show_spinner="正在排版标签", max_entries=3, scope="session")
def render(items_json, paper_name):
    items = json.loads(items_json)
    return labels.to_png_bytes(items, paper_name), labels.to_pdf_bytes(items, paper_name)


rows = api.sku_rows()
if not rows:
    st.info("请先在设置中添加商品。")
    st.stop()

by_id = {row["sku_id"]: row for row in rows}
last = api.label_plan()
work = st.session_state.setdefault("label_work", {})
version = st.session_state.get("label_version", 0)
for sku_id, row in by_id.items():
    regular, clearance = shop_ui.unit_prices(row)
    work.setdefault(sku_id, {"regular_qty": last.get(sku_id, 0), "regular_price": regular,
                             "clearance_qty": 0, "clearance_price": clearance})


def apply_preset(mode):
    for sku_id in by_id:
        qty = last.get(sku_id, 0) if mode == "last" else int(mode == "one")
        work[sku_id].update(regular_qty=qty, clearance_qty=0)
    st.session_state["label_version"] = version + 1


def edit_label(sku_id, field, widget_key):
    st.session_state["label_work"][sku_id][field] = st.session_state[widget_key] or 0


def field(sku_id, title, name, *, is_price=False):
    widget_key = f"label_{version}_{sku_id}_{name}"
    st.number_input(title, min_value=0.0 if is_price else 0, max_value=999.0 if is_price else 200,
                    value=work[sku_id][name], step=.01 if is_price else 1, format="%.2f" if is_price else None,
                    key=widget_key, on_change=edit_label, args=(sku_id, name, widget_key))


with st.container(key="mis_label_workspace"):
    sheet = st.container(key="mis_label_sheet")
    summary = st.container(key="mis_label_summary")

with sheet, shop_ui.card("标签工作单"):
    with st.container(key="mis_label_filters"):
        categories = sorted({row["category"] for row in rows})
        selected = st.session_state.setdefault("label_categories", list(categories))
        with st.container(key="mis_label_category_group"):
            st.caption("品类")
            with st.container(key="mis_label_category_chips"):
                for category in categories:
                    active = category in selected
                    if st.button(category,
                                 key=f"label_cat_{category}",
                                 type="primary" if active else "secondary", width="content"):
                        selected = [item for item in selected if item != category] if active else selected + [category]
                        st.session_state["label_categories"] = selected
                        st.session_state["label_page"] = 1
                        st.rerun()
        with st.container(key="mis_label_paper_group"):
            st.caption("纸张与日期")
            with st.popover("选择", width="stretch"):
                paper_name = st.selectbox("纸张", list(labels.PAPERS),
                                          index=list(labels.PAPERS).index(labels.DEFAULT_PAPER))
                made = st.date_input("生产日期", value=now().date())
    with st.container(key="mis_label_actions"):
        st.caption("枚数预设")
        for title, preset in (("沿用上次", "last"), ("每款 1 枚", "one"), ("全部清零", "zero")):
            st.button(title, width="stretch", key=f"label_preset_{preset}",
                      on_click=apply_preset, args=(preset,))
    filtered = [row for row in rows if row["category"] in selected]
    for row in shop_ui.pager(filtered, "label", size=4):
        sku_id = row["sku_id"]
        with st.container(key=f"mis_label_row_{sku_id}"):
            shop_ui.product(row, f"{row['category']} · {row['barcode'] or sku_id}")
            with st.container(key=f"mis_label_fields_{sku_id}"):
                field(sku_id, "正价枚数", "regular_qty")
                field(sku_id, "售价（元）", "regular_price", is_price=True)
                field(sku_id, "临期枚数", "clearance_qty")
                field(sku_id, "临期价（元）", "clearance_price", is_price=True)
    if not filtered:
        st.caption("请选择要打印的品类。")

with summary, shop_ui.card("打印汇总"):
    config = labels.paper(paper_name)
    per_page = labels.per_page(paper_name)
    selected_work = {row["sku_id"]: work[row["sku_id"]] for row in filtered}
    regular_count = sum(entry["regular_qty"] for entry in selected_work.values())
    deal_count = sum(entry["clearance_qty"] for entry in selected_work.values())
    quantity = regular_count + deal_count
    page_count = (quantity + per_page - 1) // per_page
    amount = sum(entry["regular_qty"] * entry["regular_price"] +
                 entry["clearance_qty"] * entry["clearance_price"] for entry in selected_work.values())
    shop_ui.facts([("待打印", f"{quantity} 枚"), ("预计纸张", f"{page_count} 页"), ("标签面值", shop_ui.money(amount))],
             css_class="mis_summary")
    st.caption(f"正价 {regular_count} 枚 · 临期 {deal_count} 枚")
    signature = (paper_name, made, tuple((sku_id, tuple(entry.items())) for sku_id, entry in selected_work.items()))
    output = st.session_state.get("label_output")
    with st.container(key="mis_label_action"):
        if quantity:
            shop_ui.action_total("标签合计", f"{quantity} 枚", active=True)
        if output and output[0] == signature:
            st.download_button("下载标签 PDF", output[2], f"labels_{made.isoformat()}.pdf",
                               "application/pdf", width="stretch", type="primary", on_click="ignore")
            generate = False
        else:
            generate = st.button("生成标签", type="primary", width="stretch", disabled=quantity == 0)
    if generate:
        items, plan = [], {}
        for sku_id, entry in selected_work.items():
            normal_qty, deal_qty = entry["regular_qty"], entry["clearance_qty"]
            if not normal_qty and not deal_qty:
                continue
            row = by_id[sku_id]
            expires = made + timedelta(days=int(row["shelf_life_days"]))
            item = {"name": row["name"], "barcode": row["barcode"],
                    "shelf": row["shelf_life_days"], "expire": expires.isoformat()}
            items.extend(dict(item, price=entry["regular_price"]) for _ in range(normal_qty))
            items.extend(dict(item, price=entry["clearance_price"], tag="临期特价") for _ in range(deal_qty))
            plan[sku_id] = normal_qty + deal_qty
        png, pdf = render(json.dumps(items, ensure_ascii=False), paper_name)
        if pdf:
            api.save_label_plan(plan)
            st.session_state["label_output"] = (signature, png, pdf)
            st.rerun()
        else:
            st.error("生成失败，请检查商品条码和标签字体。")
    if output and output[0] == signature:
        with st.expander("首页预览"):
            if output[1]:
                st.image(output[1], width=min(640, round(config["page"][0] * 3)))
            st.caption("按实际大小（100%）打印。")
