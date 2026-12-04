"""Streamlit entry point for the shop workspace."""
import streamlit as st

import ui

st.set_page_config(page_title=f"{ui.BRAND} · 校园小店", page_icon="🧺", layout="wide",
                   initial_sidebar_state="collapsed")
navigation = st.navigation([
    st.Page(path, title=title, url_path=slug, default=slug == "order")
    for title, label, path, slug, owner_only in ui.PAGES
], position="hidden")
navigation.run()
