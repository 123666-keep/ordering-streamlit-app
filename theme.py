"""
「该订多少」便利店智能订货系统 — 视觉设计层
只负责页面呈现（配色 / 排版 / 组件样式），不含任何业务数据逻辑。
设计主题：清新绿 + 暖橙，奶油底色，圆角卡片 + 柔和阴影，风格统一、活泼不杂乱。
"""
import streamlit as st

# --------------------------------------------------------------------------- #
# 设计令牌（与 Figma 规范文档保持一致）
# --------------------------------------------------------------------------- #
TOKENS = {
    "green_600": "#16704B",
    "green_500": "#1F9D66",
    "green_100": "#E6F4EC",
    "green_50": "#F1F9F4",
    "orange_600": "#F26A1B",
    "orange_500": "#FF8A3D",
    "orange_100": "#FFEDE0",
    "orange_50": "#FFF6EF",
    "cream": "#F6F3EA",
    "card": "#FFFFFF",
    "ink": "#1E2B25",
    "muted": "#5F7168",
    "line": "#EAE3D5",
    "warn": "#E8A13A",
    "danger": "#E5534B",
    "info": "#3D8BD9",
    "radius": "16px",
    "shadow": "0 6px 20px rgba(22, 112, 75, 0.08)",
}

# 品类配色（软底 + 深色字），用于标签 chip
CATEGORY_COLORS = {
    "日配": ("#E6F4EC", "#16704B"),
    "烘焙": ("#FFEDE0", "#C2571A"),
    "饮品": ("#E5F2F7", "#2A7A96"),
    "鲜食": ("#FDECEC", "#C4453E"),
}


# --------------------------------------------------------------------------- #
# 全局样式
# --------------------------------------------------------------------------- #
CSS = """
<style>
:root{
  --green-600:#16704B; --green-500:#1F9D66; --green-100:#E6F4EC; --green-50:#F1F9F4;
  --orange-600:#F26A1B; --orange-500:#FF8A3D; --orange-100:#FFEDE0; --orange-50:#FFF6EF;
  --cream:#F6F3EA; --card:#FFFFFF; --ink:#1E2B25; --muted:#5F7168; --line:#EAE3D5;
  --warn:#E8A13A; --danger:#E5534B; --info:#3D8BD9;
  --radius:16px; --shadow:0 6px 20px rgba(22,112,75,.08);
}

/* 全局底色 + 细腻圆点图案 */
.stApp{
  background-color:var(--cream);
  background-image:
    radial-gradient(circle at 12% 18%, rgba(31,157,102,.07) 0 180px, transparent 181px),
    radial-gradient(circle at 88% 8%, rgba(255,138,61,.08) 0 150px, transparent 151px),
    radial-gradient(rgba(22,112,75,.05) 1.2px, transparent 1.2px);
  background-size:auto,auto,26px 26px;
  color:var(--ink);
  font-family:"PingFang SC","Microsoft YaHei","Segoe UI",system-ui,sans-serif;
}
.block-container{padding-top:1.8rem; padding-bottom:2.5rem; max-width:1280px;}

/* 侧边栏 */
.stSidebar{
  background:var(--card);
  border-right:1px solid var(--line);
  box-shadow:2px 0 18px rgba(22,112,75,.05);
}
.stSidebar .stRadio label{
  border-radius:12px; padding:.55rem .8rem; margin-bottom:.25rem; color:var(--muted);
}
.stSidebar .stRadio label:hover{background:var(--green-50);}
.stSidebar .stRadio label[data-checked="true"]{
  background:var(--green-100); color:var(--green-600); font-weight:600;
}

/* 标题层级 */
h1,h2,h3{color:var(--ink); letter-spacing:.01em;}
h1{font-weight:800;}
h2{font-weight:700;}
h3{font-weight:700;}
.stCaption, .stCaption p{color:var(--muted);}

/* 按钮 */
.stButton>button{
  border-radius:12px; border:1px solid transparent; font-weight:600;
  padding:.5rem 1rem; transition:all .18s ease; background:#fff; color:var(--ink);
  border-color:var(--line);
}
.stButton>button:hover{transform:translateY(-1px); box-shadow:var(--shadow);}
.stButton>button[kind="primary"]{
  background:linear-gradient(135deg,var(--green-500),var(--green-600)); color:#fff; border:none;
  box-shadow:0 6px 14px rgba(31,157,102,.28);
}
.stButton>button[kind="primary"]:hover{filter:brightness(1.05);}

/* 指标卡片 */
.stMetric{
  background:var(--card); border:1px solid var(--line); border-radius:var(--radius);
  padding:16px 18px; box-shadow:var(--shadow);
}
.stMetricLabel{color:var(--muted); font-size:.85rem;}
.stMetricValue{color:var(--green-600); font-weight:700;}

/* 告警 / 提示条 */
.stAlert{border-radius:14px; border:1px solid var(--line); padding:.85rem 1.1rem;}
div[data-testid="stAlert"][data-icon="✅"], .stAlert:has(.st-success){background:var(--green-50); border-color:var(--green-100);}
div[data-testid="stAlert"]:has([data-testid="stAlertTitle"]){}

/* 表格 */
.stDataFrame{border-radius:var(--radius); overflow:hidden; box-shadow:var(--shadow); border:1px solid var(--line);}
.stDataFrame thead th{background:var(--green-50); color:var(--green-600); font-weight:600;}

/* 折叠面板 */
.stExpander{background:var(--card); border:1px solid var(--line); border-radius:var(--radius); box-shadow:var(--shadow);}
.stExpander summary{font-weight:600;}

/* 输入控件圆角 */
.stSelectbox>div, .stNumberInput>div, .stDateInput>div, .stSlider{border-radius:12px;}

/* 自定义卡片容器 */
.card{
  background:var(--card); border:1px solid var(--line); border-radius:var(--radius);
  padding:20px 22px; box-shadow:var(--shadow); margin-bottom:16px;
}
.card-title{font-size:1.05rem; font-weight:700; margin:0 0 4px; color:var(--ink);}
.card-sub{color:var(--muted); font-size:.85rem; margin:0 0 12px;}

/* 页头横幅 */
.hero-banner{
  background:linear-gradient(120deg,var(--green-600) 0%,var(--green-500) 55%,#2FBF86 100%);
  border-radius:22px; padding:26px 28px; color:#fff; margin-bottom:22px;
  box-shadow:0 10px 26px rgba(22,112,75,.22); position:relative; overflow:hidden;
}
.hero-banner::after{
  content:""; position:absolute; right:-40px; top:-40px; width:180px; height:180px;
  background:radial-gradient(circle,rgba(255,138,61,.35),transparent 70%); border-radius:50%;
}
.hero-banner h1{color:#fff; margin:0 0 6px;}
.hero-banner .sub{color:rgba(255,255,255,.88); font-size:.95rem;}

/* 品类 chip */
.chip{display:inline-block; padding:2px 10px; border-radius:999px; font-size:.78rem; font-weight:600;}

/* 三档建议卡片 */
.tier-card{border-radius:16px; padding:18px; background:var(--card); border:1px solid var(--line); box-shadow:var(--shadow); height:100%;}
.tier-card .tier-name{font-weight:700; color:var(--muted); font-size:.9rem;}
.tier-card .tier-qty{font-size:1.7rem; font-weight:800; color:var(--green-600); margin:6px 0;}
.tier-card .tier-prob{color:var(--muted); font-size:.82rem;}
.tier-best{border-top:3px solid var(--orange-500);}

/* 角色徽章 */
.role-badge{display:inline-block; padding:3px 12px; border-radius:999px; background:var(--orange-100); color:var(--orange-600); font-size:.8rem; font-weight:700;}

/* 登录页 */
.login-wrap{max-width:960px; margin:0 auto;}
.login-card{background:var(--card); border:1px solid var(--line); border-radius:22px; box-shadow:var(--shadow); padding:32px;}
</style>
"""


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def page_header(icon: str, title: str, subtitle: str = "", role: str = ""):
    """统一的页面横幅页头。"""
    role_html = f'<span class="role-badge">{role}</span>' if role else ""
    st.markdown(
        f"""
        <div class="hero-banner">
          <h1>{icon} {title}</h1>
          <div class="sub">{subtitle}　{role_html}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def card(title: str = "", sub: str = ""):
    """返回一个带边框的卡片容器，内部继续放置 Streamlit 组件。

    用法：
        with card("标题", "副标题"):
            st.metric(...)
    """
    c = st.container(border=True)
    if title:
        c.markdown(f'<div class="card-title">{title}</div>', unsafe_allow_html=True)
    if sub:
        c.markdown(f'<div class="card-sub">{sub}</div>', unsafe_allow_html=True)
    return c


def chip(text: str, category: str) -> str:
    bg, fg = CATEGORY_COLORS.get(category, ("#EEF1EE", "#3C4A42"))
    return f'<span class="chip" style="background:{bg};color:{fg}">{text}</span>'


# 登录页插画（内联 SVG，自包含、可商用，绿橙主题）
HERO_SVG = """
<svg viewBox="0 0 480 360" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="便利店订货插画">
  <defs>
    <linearGradient id="g1" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#1F9D66"/><stop offset="1" stop-color="#16704B"/>
    </linearGradient>
    <linearGradient id="g2" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#FFB27A"/><stop offset="1" stop-color="#FF8A3D"/>
    </linearGradient>
  </defs>
  <circle cx="380" cy="70" r="56" fill="#FFEDE0"/>
  <circle cx="70" cy="290" r="70" fill="#E6F4EC"/>
  <!-- 货架 -->
  <rect x="120" y="120" width="240" height="150" rx="18" fill="#FFFFFF" stroke="#EAE3D5" stroke-width="2"/>
  <rect x="120" y="168" width="240" height="10" fill="#F1F9F4"/>
  <rect x="120" y="216" width="240" height="10" fill="#F1F9F4"/>
  <!-- 商品盒 -->
  <rect x="140" y="132" width="34" height="30" rx="6" fill="url(#g1)"/>
  <rect x="186" y="138" width="34" height="24" rx="6" fill="url(#g2)"/>
  <rect x="232" y="130" width="34" height="32" rx="6" fill="#E5F2F7"/>
  <rect x="278" y="136" width="34" height="26" rx="6" fill="#FDECEC"/>
  <rect x="140" y="180" width="34" height="30" rx="6" fill="url(#g2)"/>
  <rect x="186" y="186" width="34" height="24" rx="6" fill="#E6F4EC"/>
  <rect x="232" y="178" width="34" height="32" rx="6" fill="url(#g1)"/>
  <rect x="278" y="184" width="34" height="26" rx="6" fill="#FFEDE0"/>
  <!-- 购物篮 -->
  <path d="M180 286 h120 l-14 44 a14 14 0 0 1-13 10 h-66 a14 14 0 0 1-13-10 z" fill="url(#g1)"/>
  <path d="M200 286 q20 -34 40 0 q20 -34 40 0" fill="none" stroke="#16704B" stroke-width="6" stroke-linecap="round"/>
  <!-- 气泡：预测标签 -->
  <rect x="300" y="196" width="110" height="56" rx="16" fill="#FFFFFF" stroke="#EAE3D5" stroke-width="2"/>
  <circle cx="322" cy="224" r="10" fill="#1F9D66"/>
  <rect x="342" y="216" width="52" height="8" rx="4" fill="#EAE3D5"/>
  <rect x="342" y="230" width="36" height="8" rx="4" fill="#FFEDE0"/>
</svg>
"""
