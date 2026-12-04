"""Register sales, mark sellouts, and record unmet demand."""
from collections import Counter

import streamlit as st

import shop_ui
from core import api
from core.hours import now_hm, now_hour
from core.metrics import biz_day

shop_ui.page("收银结算", "🧾")
shop_ui.guard()
day = biz_day()
shop_ui.scene("收银结算", detail=f"营业日 · {day}", icon="register")

rows = api.sku_rows()
if not rows:
    st.info("请先在设置中添加商品。")
    st.stop()

products = {row["sku_id"]: row for row in rows}
codes = {row["barcode"].upper(): row["sku_id"] for row in rows if row["barcode"]}
cart = st.session_state.setdefault("pos_cart", {})
deals = st.session_state.setdefault("pos_deal", {})
scan_version = st.session_state.get("scan_version", 0)


def product_option(sku_id):
    row = products[sku_id]
    return f"{row['name']} · {row['barcode'] or sku_id}"


def add_items(items):
    for sku_id, qty in items.items():
        if cart.get(sku_id, 0) + qty > 999:
            st.error(f"{products[sku_id]['name']}单笔最多 999 件。")
            return False
    for sku_id, qty in items.items():
        cart[sku_id] = cart.get(sku_id, 0) + qty
        st.session_state.pop(f"pos_qty_{sku_id}", None)
    return True


def remove_item(sku_id):
    cart.pop(sku_id, None)
    deals.pop(sku_id, None)
    st.session_state.pop(f"pos_qty_{sku_id}", None)
    st.session_state.pop(f"pos_discount_{sku_id}", None)


def clear_cart():
    for sku_id in list(cart):
        remove_item(sku_id)


if notice := st.session_state.pop("pos_notice", None):
    st.success(notice)

with st.container(key="mis_pos_workspace"):
    entry = st.container(key="mis_pos_entry")
    bill = st.container(key="mis_pos_bill")
    logs = st.container(key="mis_pos_logs")

with entry, shop_ui.card("加入商品"):
    with st.form("scan", border=False):
        raw = st.text_area("条码或短码", height=88, key=f"scan_{scan_version}",
                           placeholder="\n".join(list(codes)[:2]),
                           help="每行一个条码。")
        if st.form_submit_button("加入本单", type="primary", width="stretch"):
            scanned = [value.strip().upper() for value in raw.splitlines() if value.strip()]
            unknown = sorted(set(scanned) - codes.keys())
            if not scanned:
                st.info("请输入条码或短码。")
            elif unknown:
                st.error("未识别的条码：" + "、".join(unknown))
            elif add_items(Counter(codes[code] for code in scanned)):
                st.session_state["scan_version"] = scan_version + 1
                st.rerun()

    with st.expander("手动选择商品"):
        with st.form("manual_add", border=False):
            sku_id = st.selectbox("商品", list(products), format_func=product_option)
            qty = st.number_input("加入件数", min_value=1, max_value=999, value=1)
            if st.form_submit_button("加入", width="stretch") and add_items({sku_id: qty}):
                st.rerun()

with bill, shop_ui.card("本单小票", key="mis_bill"):
    lines, receipt_items = [], []
    for sku_id in list(cart):
        if sku_id not in products:
            remove_item(sku_id)
            continue
        row = products[sku_id]
        regular, discounted = shop_ui.unit_prices(row)
        with st.container(key=f"mis_cart_row_{sku_id}"):
            shop_ui.product(row, f"正价 {shop_ui.money(regular)}" + (f" · {row['spec']}" if row["spec"] else ""))
            qty = st.number_input("件数", 0, 999, cart[sku_id], key=f"pos_qty_{sku_id}")
            use_deal = st.checkbox(f"临期 {shop_ui.money(discounted)}", value=deals.get(sku_id, False),
                                   key=f"pos_discount_{sku_id}")
            if st.button("移出", key=f"pos_remove_{sku_id}", width="stretch"):
                remove_item(sku_id)
                st.rerun()
        cart[sku_id] = qty
        deals[sku_id] = use_deal
        if qty:
            unit = discounted if use_deal else regular
            lines.append((sku_id, qty, unit))
            receipt_items.append({"name": row["name"], "spec": row["spec"] or "",
                                  "qty": qty, "unit": unit, "sub": qty * unit})
    if not cart:
        st.caption("本单为空。")
    elif st.button("清空本单", width="content"):
        clear_cart()
        st.rerun()

    total = sum(round(item["unit"] * 100) * item["qty"] for item in receipt_items) / 100
    with st.container(key="mis_payment"):
        payment = st.segmented_control("收款方式", ["扫码", "现金"], default="扫码",
                                       required=True, key="pos_payment")
        if payment == "现金":
            cash = st.number_input("实收金额", min_value=0.0, value=float(total), step=.01, format="%.2f")
            if lines:
                if cash >= total:
                    st.caption(f"找零 {shop_ui.money(cash - total)}")
                else:
                    st.caption(f"还差 {shop_ui.money(total - cash)}")
        else:
            cash = total
    with st.container(key="mis_checkout"):
        count = sum(item["qty"] for item in receipt_items)
        shop_ui.action_total(f"合计 · {count:,} 件", shop_ui.money(total), active=bool(lines))
        if st.button("结账", type="primary", width="stretch", disabled=not lines or cash < total):
            result = api.checkout(lines, now_hour(), day)
            st.session_state["pos_receipt"] = {
                "no": f"{day[5:].replace('-', '')}-{now_hm().replace(':', '')}",
                "at": f"{day} {now_hm()}", "pay": payment, "cash": cash,
                "total": total, "items": receipt_items, "ids": result["ids"],
            }
            st.session_state["pos_notice"] = f"已结账 · {result['items']} 件 · {shop_ui.money(total)}"
            clear_cart()
            shop_ui.refresh_data()
            st.rerun()

with logs, shop_ui.card("售罄与询价"):
    with st.container(key="mis_quick_log"):
        selector = st.container()
        availability = st.container(key="mis_availability")
        inquiry = st.container(key="mis_inquiry")
    sku_id = selector.selectbox("商品", list(products), format_func=product_option, key="pos_stock_product")
    stock = next(row for row in api.day_close(day)["rows"] if row["sku_id"] == sku_id)
    with availability:
        shop_ui.facts([("账面结存", f"{stock['left']} 件"),
                  ("售罄记录", f"{stock['hour']:02d}:00" if stock["hour"] is not None else "未登记")])
        if st.button("登记售罄", width="stretch"):
            api.record_soldout(sku_id, day=day)
            st.session_state["pos_notice"] = f"{products[sku_id]['name']} · {now_hm()} 已登记售罄"
            shop_ui.refresh_data()
            st.rerun()
    with inquiry:
        quantity = api.inquiry_of(sku_id, day)
        shop_ui.facts([("今日询价", f"{quantity} 件")])
        with st.container(key="mis_inquiry_actions"):
            for label, change in (("−1 件", -1), ("+1 件", 1)):
                if st.button(label, key=f"inquiry_{change}", width="stretch",
                             disabled=change < 0 and quantity == 0):
                    api.record_inquiry(sku_id, change, day=day)
                    shop_ui.refresh_data()
                    st.rerun()

if receipt := st.session_state.get("pos_receipt"):
    with bill, st.expander("最近一单 · " + shop_ui.money(receipt["total"])):
        body = "\n".join(
            f"{item['name']} {item['spec']} · {item['qty']} × {item['unit']:.2f} = {item['sub']:.2f}"
            for item in receipt["items"]
        )
        slip = (f"{shop_ui.BRAND} · {receipt['no']}\n{receipt['at']} · {receipt['pay']}\n\n{body}\n\n"
                f"合计 {shop_ui.money(receipt['total'])} · 实收 {shop_ui.money(receipt['cash'])} · "
                f"找零 {shop_ui.money(max(0.0, receipt['cash'] - receipt['total']))}")
        st.text(slip)
        with st.container(key="mis_inquiry_actions_receipt"):
            st.download_button("下载小票", slip.encode("utf-8"),
                               f"receipt_{receipt['no']}.txt", "text/plain", width="stretch")
            if st.button("作废这一单", width="stretch"):
                api.void_sale(receipt["ids"])
                st.session_state.pop("pos_receipt")
                st.session_state["pos_notice"] = f"已作废 {receipt['no']}"
                shop_ui.refresh_data()
                st.rerun()
