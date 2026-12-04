# -*- coding: utf-8 -*-
"""系统设置：商品档案与改价、批量导入、历史流水、账号。"""
import datetime
import streamlit as st

import shop_ui
from core import api, metrics

shop_ui.page("系统设置", "⚙️")
user = shop_ui.guard()
owner = user["role"] == "owner"

SRC_DB = {"自制": "自制", "外购": "进货"}

shop_ui.scene("系统设置", icon="settings")
if notice := st.session_state.pop("settings_notice", None):
    st.success(notice)
rows = api.sku_rows(user["role"])


# ---------------------------------------------------------------- 商品清单
def list_block():
    with st.container(key="mis_settings_workspace"):
        catalog = st.container()
        edit = st.container()

    with catalog, shop_ui.card("商品档案"):
        with st.container(key="mis_catalog_controls"):
            search = st.text_input("搜索商品", placeholder="例如 牛角包 或 SH202").strip().casefold()
            matches = [row for row in rows if any(search in str(row.get(field) or "").casefold()
                       for field in ("sku_id", "name", "barcode", "category"))]
            if owner and matches:
                st.html('<a class="mis-jump" href="#mis_edit_product">编辑商品</a>')
        if st.session_state.get("catalog_search") != search:
            st.session_state.update(catalog_search=search, catalog_page=1)
        if not matches:
            st.caption("没有匹配的商品。")
        for row in shop_ui.pager(matches, "catalog", size=8):
            with st.container(key=f"mis_catalog_row_{row['sku_id']}"):
                shop_ui.product(row, " · ".join(filter(None, (row["barcode"] or row["sku_id"], row["spec"], row["category"]))))
                facts = [("保质期", f"{row['shelf_life_days']} 天")]
                if owner:
                    facts.insert(0, ("售价", shop_ui.money(row["price"])))
                shop_ui.facts(facts)

    if not owner:
        return

    with edit:
        if matches:
            choices = {row["sku_id"]: row for row in matches}
            with shop_ui.card("编辑商品", key="mis_edit_product"):
                sku_id = st.selectbox("选择要编辑的商品", list(choices),
                                      format_func=lambda key: f"{choices[key]['name']} · {key}", key="edit_sku")
                current = choices[sku_id]
                with st.form(f"edit_{sku_id}", border=False):
                    with st.container(key="mis_form_pair"):
                        source = st.selectbox("供货方式", tuple(SRC_DB),
                                              index=0 if current["source"] == "自制" else 1)
                        spec = st.text_input("规格 / 口味", value=current["spec"] or "")
                        cost = st.number_input("进价", 0.0, 999.0, float(current["cost"]), .01, format="%.2f")
                        price = st.number_input("售价", .01, 999.0, float(current["price"]), .01, format="%.2f")
                        clearance = st.number_input("临期价", 0.0, 999.0, float(current["salvage"]), .01, format="%.2f")
                        shelf = st.number_input("保质期（天）", 1, 7, int(current["shelf_life_days"]))
                    supplier = st.text_input("供货商", value=current.get("supplier") or "")
                    if st.form_submit_button("保存商品", type="primary", width="stretch"):
                        try:
                            api.update_sku(sku_id, cost, price, clearance, shelf)
                            api.set_sku_meta(sku_id, SRC_DB[source], spec, supplier)
                        except ValueError as error:
                            st.error(str(error))
                        else:
                            st.session_state["settings_notice"] = f"{current['name']}已保存。"
                            shop_ui.refresh_data()
                            st.rerun()
        with st.expander("新增一款", expanded=not rows):
            add_block()


# ---------------------------------------------------------------- 新增单品
def add_block():
    cats = sorted({r["category"] for r in rows}) or ["面包", "饼干", "饮品"]
    with st.form("add_sku", clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 1.5, 1.8])
        name = c1.text_input("品名", placeholder="海盐牛角包")
        cat_sel = c2.selectbox("品类", cats + ["＋ 新品类"])
        new_cat = c3.text_input("新品类名", placeholder="留空则用左边")
        c4, c5, c6, c7 = st.columns(4)
        cost = c4.number_input("进价", min_value=0.0, step=0.1, format="%.2f")
        price = c5.number_input("售价", min_value=0.0, step=0.1, format="%.2f")
        salvage = c6.number_input("临期价", min_value=0.0, step=0.1, format="%.2f",
                                  help="没有就填 0")
        shelf = c7.number_input("保质期（天）", min_value=1, max_value=7, value=1, step=1)
        c8, c9, c10 = st.columns([1.3, 2, 2])
        source = c8.radio("来源", ("自制", "外购"), horizontal=True)
        spec = c9.text_input("规格/口味", placeholder="原味")
        supplier = c10.text_input("供货商", placeholder="外购才填")
        go = st.form_submit_button("新增商品", type="primary")

    if not go:
        return
    category = new_cat.strip() or cat_sel
    if category.startswith("＋"):
        st.error("选了新品类，需要填品类名")
        return
    try:
        res = api.add_sku(name, category, cost, price, int(shelf), spec=spec,
                          source=SRC_DB[source], salvage=salvage, supplier=supplier)
    except ValueError as e:
        st.error(str(e))
        return
    st.session_state["settings_notice"] = f"已新增 {name} · 编号 {res['sku_id']} · 条码 {res['barcode']}"
    shop_ui.refresh_data()
    st.rerun()


# ---------------------------------------------------------------- 批量导入
def catalog_block():
    st.download_button("下载模板", api.catalog_template(), "商品资料模板.csv", "text/csv")
    up = st.file_uploader("上传商品资料 CSV", type=["csv", "txt"], key="sku_up")
    pasted = st.text_area("或粘贴内容", height=90, key="sku_paste",
                          placeholder="编号,品名,品类,规格,来源,进价,售价,临期价,保质期,条码,供货商",
                          label_visibility="collapsed")
    raw = up.read() if up is not None else (pasted.encode("utf-8") if pasted.strip() else None)
    if not raw:
        return
    try:
        parsed = api.catalog_read(raw)
    except Exception as e:
        st.error(f"文件读取失败：{e}")
        return

    checked = api.catalog_check(parsed["headers"], parsed["rows"])
    if checked["missing"]:
        names = {"sku_id": "编号", "name": "品名", "category": "品类",
                 "cost": "进价", "price": "售价", "shelf": "保质期"}
        st.error("表头缺少：" + "、".join(names.get(k, k) for k in checked["missing"]))
        return

    m1, m2 = st.columns(2)
    m1.metric("可写入", f"{len(checked['ok'])} 款")
    m2.metric("异常", f"{len(checked['bad'])} 行")
    if checked["bad"]:
        with st.expander(f"异常 {len(checked['bad'])} 行", expanded=True):
            st.dataframe([{"行号": b["line"], "原因": b["reason"], "原文": b["raw"]}
                          for b in checked["bad"][:50]], width="stretch", hide_index=True)
    if checked["ok"]:
        st.dataframe([{"编号": r["sku_id"], "品名": r["name"], "品类": r["category"],
                       "来源": "外购" if r["source"] == "进货" else r["source"],
                       "进价": r["cost"], "售价": r["price"],
                       "临期价": r["salvage"], "保质期": r["shelf"],
                       "供货商": r["supplier"] or "—"} for r in checked["ok"][:30]],
                     width="stretch", hide_index=True)
    if st.button("写入商品清单", type="primary", disabled=not checked["ok"]):
        res = api.catalog_commit(checked["ok"])
        st.session_state["settings_notice"] = f"新增 {res['created']} 款 · 更新 {res['updated']} 款"
        shop_ui.refresh_data()
        st.rerun()


# ---------------------------------------------------------------- 历史流水
def sale_block():
    st.download_button("下载模板", api.import_template(), "销售流水模板.csv", "text/csv")

    up = st.file_uploader("上传销售流水 CSV", type=["csv", "txt"], key="sale_up")
    pasted = st.text_area("或粘贴内容", height=90, key="sale_paste",
                          placeholder="日期,单品,数量\n2026-11-10,SH203,26",
                          label_visibility="collapsed")
    raw = up.read() if up is not None else (pasted.encode("utf-8") if pasted.strip() else None)
    if not raw:
        return
    try:
        parsed = api.import_read(raw)
    except Exception as e:
        st.error(f"文件读取失败：{e}")
        return

    headers, row_list = parsed["headers"], parsed["rows"]
    guess = parsed["guess"]
    missing = [n for k, n in (("day", "日期"), ("sku", "单品"), ("qty", "数量"))
               if k not in guess]
    if missing:
        st.error("表头缺少：" + "、".join(missing))
        return
    mapping = {k: guess.get(k) for k in ("day", "sku", "qty", "price", "hour")}
    checked = api.import_check(headers, row_list, mapping)
    s = checked["summary"]
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("可导入", f"{s['ok']} 行")
    k2.metric("异常", f"{s['bad']} 行")
    k3.metric("单品", f"{s['skus']} 款")
    k4.metric("件数", f"{s['units']:,}")
    if checked["bad"]:
        with st.expander(f"异常 {s['bad']} 行", expanded=True):
            st.dataframe([{"行号": b["line"], "原因": b["reason"], "原文": b["raw"]}
                          for b in checked["bad"][:40]], width="stretch", hide_index=True)

    replace = st.checkbox("覆盖这段日期已有的销售记录")
    rng = None
    if replace and s["days"]:
        rng = st.date_input("覆盖区间",
                            value=(datetime.date.fromisoformat(s["days"][0]),
                                   datetime.date.fromisoformat(s["days"][-1])))
    if st.button("写入销售流水", type="primary", disabled=not checked["ok"]):
        rr = (rng[0].isoformat(), rng[1].isoformat()) if replace and rng and len(rng) == 2 else None
        done = api.import_commit(checked["ok"], rr)
        shop_ui.refresh_data()
        st.success(f"已写入 {done['rows']} 行 / {done['units']:,} 件，"
                   f"{len(done['days'])} 天、{done['skus']} 款")

    st.divider()
    st.markdown("**对账**")
    today = datetime.date.fromisoformat(metrics.biz_day())
    d1, d2 = st.columns(2)
    with d1:
        day_from = st.date_input("起始", value=today - datetime.timedelta(days=6))
    with d2:
        day_to = st.date_input("截止", value=today)
    rec = api.import_reconcile(day_from.isoformat(), day_to.isoformat())
    r1, r2, r3 = st.columns(3)
    r1.metric("天数", f"{rec['summary']['days']}")
    r2.metric("覆盖单品", f"{rec['summary']['skus']}")
    r3.metric("不一致", f"{rec['summary']['issues']} 处")
    if rec["issues"]:
        st.dataframe([{"日期": i["day"], "单品": f"{i['sku_id']} {i['name']}",
                       "类型": i["kind"], "说明": i["detail"]} for i in rec["issues"][:40]],
                     width="stretch", hide_index=True)
    else:
        st.success("该区间销售记录一致")


# ---------------------------------------------------------------- 账号
def account_block():
    with st.form("reset_clerk"):
        st.markdown("**重置店员密码**")
        u = st.text_input("账号", value="clerk")
        p = st.text_input("新密码（至少 6 位）", type="password")
        if st.form_submit_button("重置"):
            try:
                api.reset_password(u.strip(), p)
                st.success("已重置")
            except ValueError as e:
                st.error(str(e))


def weather_block():
    config = api.weather_settings()
    with st.form("weather_location", border=False):
        city = st.text_input("门店城市", value=config["city"], placeholder="例如 杭州")
        with st.container(key="mis_weather_coords"):
            latitude = st.number_input("纬度", min_value=-90.0, max_value=90.0,
                                       value=config["latitude"], step=0.0001, format="%.4f",
                                       placeholder="例如 30.2741")
            longitude = st.number_input("经度", min_value=-180.0, max_value=180.0,
                                        value=config["longitude"], step=0.0001, format="%.4f",
                                        placeholder="例如 120.1551")
        automatic = st.toggle("自动获取天气预报", value=config["automatic"])
        if st.form_submit_button("保存天气设置", type="primary"):
            try:
                api.save_weather_settings(city, latitude, longitude, automatic)
            except ValueError as error:
                st.error(str(error))
            else:
                st.session_state["settings_notice"] = "门店天气设置已保存。"
                shop_ui.refresh_data()
                st.rerun()
    st.caption("天气预报由 [Open-Meteo](https://open-meteo.com/) 提供。")

    categories = sorted({row["category"] for row in rows})
    if not categories:
        return
    with st.expander("品类天气系数"):
        st.caption(f"系数为经验规则。单品累计 {api.WEATHER_HISTORY_DAYS} 个销售日、"
                   "其中至少 3 天与目标日同星期，才启用天气修正。")
        category = st.selectbox("品类", categories, key="weather_settings_category")
        defaults = api.weather_factors(category, config)
        revision = shop_ui.data_version()
        lower, upper = api.WEATHER_FACTOR_RANGE
        with st.form(f"weather_factors_{category}_{revision}", border=False):
            with st.container(key="mis_weather_rule_fields"):
                factors = {
                    condition: st.number_input(condition, lower, upper, defaults[condition],
                                               0.01, format="%.2f")
                    for condition in api.WEATHER_CONDITIONS
                }
            with st.container(horizontal=True, gap="small"):
                save = st.form_submit_button("保存系数", type="primary")
                reset = st.form_submit_button("恢复默认", disabled=category not in config["overrides"])
            if save or reset:
                api.save_weather_factors(category, factors if save else None)
                st.session_state["settings_notice"] = f"{category}天气系数已{'保存' if save else '恢复默认'}。"
                shop_ui.refresh_data()
                st.rerun()


if not owner:
    list_block()
else:
    products_tab, import_tab, sales_tab, weather_tab, account_tab = st.tabs(
        ["商品清单", "批量导入", "历史流水", "天气", "账号"], key="settings_tabs")
    with products_tab:
        list_block()
    with import_tab, shop_ui.card("批量导入商品"):
        catalog_block()
    with sales_tab, shop_ui.card("导入历史流水"):
        sale_block()
    with weather_tab, shop_ui.card("门店天气", key="mis_settings_weather"):
        weather_block()
    with account_tab, shop_ui.card("账号管理"):
        account_block()
