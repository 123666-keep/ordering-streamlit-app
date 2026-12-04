"""Shared navigation, authentication and responsive presentation."""
import base64
from contextlib import closing
from functools import lru_cache
from html import escape
from pathlib import Path

import streamlit as st

from core import auth, connect
from core.metrics import ensure_today

ROOT = Path(__file__).resolve().parent
BRAND = "备鲜有度"
ROLE_CN = {"owner": "店主", "clerk": "店员"}
PAGES = (
    ("备货决策", "备货", "pages/1_订货决策.py", "order", False),
    ("收银结算", "收银", "pages/2_收银结算.py", "register", False),
    ("标签打印", "标签", "pages/3_标签打印.py", "labels", False),
    ("经营分析", "分析", "pages/4_经营分析.py", "board", True),
    ("系统设置", "设置", "pages/5_系统设置.py", "settings", False),
)
PRODUCT_ICONS = {
    "牛角": "croissant", "可颂": "croissant", "吐司": "bread", "面包片": "bread",
    "菠萝包": "bun", "贝果": "bagel", "蛋挞": "tart", "酸奶": "yogurt", "沙拉": "salad",
    "牛奶": "milk", "鸡蛋": "egg", "火腿": "ham", "饭团": "rice", "便当": "bento",
    "三明治": "sandwich", "热压": "sandwich", "关东煮": "pot", "柠檬": "juice",
    "豆浆": "milk", "气泡": "drink", "咖啡": "tea", "奶茶": "tea",
}
CATEGORY_ICONS = {
    "烘焙": "bun", "面包": "bread", "饮品": "tea", "日配": "milk", "鲜食": "bento", "轻食": "bento",
}


@lru_cache(maxsize=64)
def art(path):
    source = ROOT / "assets" / path
    return "data:image/svg+xml;base64," + base64.b64encode(source.read_bytes()).decode("ascii")


def style():
    return cached_style((ROOT / "ui.css").stat().st_mtime_ns)


@lru_cache(maxsize=1)
def cached_style(css_revision):
    assets = [f'--wood-grain:url("{art("wood-grain.svg")}");']
    for title, label, path, slug, owner_only in PAGES:
        assets.append(f'--nav-{slug}:url("{art(f"navigation/{slug}.svg")}");')
    css = (ROOT / "ui.css").read_text(encoding="utf-8")
    return f'<style>:root{{{"".join(assets)}}}{css}</style>'


def hide_cloud_badge():
    """隐藏 Streamlit Cloud 在外层页面注入的挂件（位于应用 iframe 之外）。

    覆盖两类：访客身份看到的 viewerBadge（标识 + 创作者头像），
    店主身份看到的 Manage app 终端按钮与面板。
    本地直开时 window.parent 即自身，脚本自动空转；跨域或被拦截时静默跳过，
    任何异常都不影响应用本身。
    """
    if st.session_state.get("mis_badge_hidden"):
        return
    st.session_state["mis_badge_hidden"] = True
    script = """
<script>
(function () {
  function shellDoc() {
    try {
      if (!window.parent || window.parent === window) return null;
      var d = window.parent.document;
      return d && d.documentElement ? d : null;
    } catch (e) { return null; }
  }
  var CLASSES = ["viewerBadge", "gzau3", "terminalButton", "terminalContainer", "terminalResizable", "rix23"];
  var TEXT = /manage app|hosted with|github/i;
  function cls(n) {
    var c = n && n.className;
    return c && c.baseVal !== undefined ? c.baseVal : (c || "");
  }
  function hide() {
    var d = shellDoc();
    if (!d) return;
    d.querySelectorAll("body *").forEach(function (n) {
      if (/^(IFRAME|SCRIPT|STYLE|LINK|BODY|HTML)$/.test(n.tagName)) return;
      var c = String(cls(n));
      var hit = CLASSES.some(function (k) { return c.indexOf(k) !== -1; });
      if (!hit && /^(BUTTON|A)$/.test(n.tagName) && TEXT.test(n.textContent || "")) hit = true;
      if (hit) n.style.display = "none";
    });
  }
  hide();
  var d = shellDoc();
  if (d) {
    try {
      new MutationObserver(hide).observe(d.documentElement, { childList: true, subtree: true });
    } catch (e) {}
  }
})();
</script>
"""
    st.html(script, unsafe_allow_javascript=True)


def page(title, icon="🧺"):
    st.set_page_config(page_title=f"{title} · {BRAND}", page_icon=icon, layout="wide")
    st.html(style())
    hide_cloud_badge()
    st.session_state["mis_active_page"] = title


def scene(title, *, detail="", icon=""):
    date_badge = f'<span class="mis-date">{escape(detail)}</span>' if detail else ""
    illustration = (f'<span class="mis-scene-icon"><img src="{art(f"navigation/{icon}.svg")}" alt=""></span>'
                    if icon else "")
    st.html(f'<header class="mis-scene"><div class="mis-scene-title">{illustration}'
            f'<h1>{escape(title)}</h1></div>{date_badge}</header>')


def card(title, *, key=None, detail=""):
    container = st.container(border=True, key=key)
    note = f'<p>{escape(detail)}</p>' if detail else ""
    heading_id = f' id="{escape(key, quote=True)}"' if key else ""
    container.html(f'<header class="mis-card-head"{heading_id}><h2>{escape(title)}</h2>{note}</header>')
    return container


def kpis(items):
    cells = []
    for label, value, detail, tone in items:
        note = f'<small>{escape(detail)}</small>' if detail else ""
        cells.append(f'<div class="mis-kpi {escape(tone)}"><span>{escape(label)}</span>'
                     f'<strong>{escape(str(value))}</strong>{note}</div>')
    st.html('<div class="mis-kpis">' + "".join(cells) + '</div>')


def product(row, detail=""):
    name, category = row["name"], row["category"]
    icon = next((asset for word, asset in PRODUCT_ICONS.items() if word in name),
                CATEGORY_ICONS.get(category, "box"))
    note = f'<small>{escape(detail)}</small>' if detail else ""
    st.html(f'<div class="mis-product"><img src="{art(f"products/ink-{icon}.svg")}" alt="">'
            f'<div><strong>{escape(name)}</strong>{note}</div></div>')


def facts(items, *, css_class=""):
    cells = "".join(f'<div><dt>{escape(label)}</dt><dd>{escape(str(value))}</dd></div>'
                    for label, value in items)
    st.html(f'<dl class="mis-facts {escape(css_class)}">{cells}</dl>')


def action_total(label, value, *, active=False):
    state = " mis_action_active" if active else ""
    st.html(f'<div class="mis-total{state}"><span>{escape(label)}</span><strong>{escape(value)}</strong></div>')


def pager(rows, key, size=6):
    page_count = max(1, (len(rows) + size - 1) // size)
    page_key = f"{key}_page"
    current = min(st.session_state.get(page_key, 1), page_count)
    if page_count > 1:
        with st.container(horizontal=True, vertical_alignment="center", key=f"mis_pager_{key}", gap="small"):
            if st.button("上一页", key=f"{key}_prev", disabled=current == 1):
                st.session_state[page_key] = current - 1
                st.rerun()
            st.caption(f"第 {current} / {page_count} 页 · {len(rows)} 款")
            if st.button("下一页", key=f"{key}_next", disabled=current == page_count):
                st.session_state[page_key] = current + 1
                st.rerun()
    offset = (current - 1) * size
    return rows[offset:offset + size]


def table(rows, **kwargs):
    if len(rows):
        st.dataframe(rows, hide_index=True, width="stretch", **kwargs)
    else:
        st.caption("暂无记录。")


def data_version():
    return st.session_state.get("mis_data_version", 0)


def refresh_data():
    st.session_state["mis_data_version"] = data_version() + 1


def unit_prices(row):
    regular = float(row["price"])
    return regular, float(row["salvage"] or 0) or round(regular * .5, 2)


def authenticate(account_key, password_key):
    account = st.session_state[account_key].strip()
    password = st.session_state[password_key]
    with closing(connect()) as database:
        user = auth.check(database, account, password)
        if user:
            ensure_today(database)
    if user:
        st.session_state["user"] = user
    else:
        st.session_state["mis_login_failed"] = True


def login():
    if user := st.session_state.get("user"):
        return user
    with st.container(key="mis_login"):
        st.html(f'<div class="mis-entry"><img src="{art("storefront-ink.svg")}" alt="">'
                f'<h1>{BRAND}</h1><p>校园小店备货工作台</p></div>')
        with card("账号登录", key="mis_login_form"):
            role = st.segmented_control("登录身份", ["店主", "店员"], default="店主",
                                        required=True, width="stretch")
            username = "boss" if role == "店主" else "clerk"
            account_key, password_key = f"login_account_{username}", f"login_password_{username}"
            with st.form(f"login_{username}", border=False):
                st.text_input("账号", value=username, key=account_key)
                st.text_input("密码", type="password", key=password_key)
                st.form_submit_button("登录", type="primary", width="stretch",
                                      on_click=authenticate, args=(account_key, password_key))
                if st.session_state.pop("mis_login_failed", False):
                    st.error("账号或密码不正确。")
            st.caption("演示密码 123456")
    st.stop()


def switch_account():
    revision = data_version() + 1
    order_day = st.session_state.get("order_selected_day")
    st.session_state.clear()
    st.session_state["mis_data_version"] = revision
    if order_day is not None:
        st.session_state["order_selected_day"] = order_day


def guard():
    user = login()
    with st.container(key="mis_bar", horizontal=True, wrap=False, vertical_alignment="center", gap="small"):
        st.html(f'<div class="mis-brand"><img src="{art("brand.svg")}" alt="">'
                f'<strong>{BRAND}</strong></div>', width="content")
        with st.container(key="mis_nav", horizontal=True, wrap=False, vertical_alignment="center"):
            for title, label, path, slug, owner_only in PAGES:
                if not owner_only or user["role"] == "owner":
                    active = "_active" if title == st.session_state["mis_active_page"] else ""
                    with st.container(key=f"mis_link_{slug}{active}"):
                        st.page_link(path, label=label, width="stretch")
        with st.popover(ROLE_CN[user["role"]], width="content"):
            st.caption(f'{user["username"]} · {ROLE_CN[user["role"]]}')
            st.button("切换账号", width="stretch", on_click=switch_account)
            with st.expander("修改密码"):
                with st.form("change_password"):
                    old = st.text_input("原密码", type="password")
                    new = st.text_input("新密码（至少 6 位）", type="password")
                    if st.form_submit_button("保存", width="stretch"):
                        try:
                            with closing(connect()) as database:
                                auth.change_password(database, user["username"], old, new)
                            st.success("密码已更新。")
                        except ValueError as error:
                            st.error(str(error))
    return user


def need_owner(user, what="该页面"):
    if user["role"] != "owner":
        st.info(f"{what}仅店主可用。")
        st.stop()


def money(value, digits=2):
    return f"¥{value:,.{digits}f}"


def pct(value):
    return f"{value:.1%}"
