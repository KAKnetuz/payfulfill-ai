"""Original contest UI reconstructed from measured visual tokens."""
import base64
import html
from pathlib import Path
import streamlit as st
from domain import PRICES

ROOT = Path(__file__).parent
PALETTES = {
    "light": dict(bg="#edf2fc", text="#121c3b", muted="#475a82", panel="#f6f9ff", accent="#124de3", border="#c0d0f0", field="#edf3ff", wire="#84a8f4", frame="#8aabe6", panel_top="#f8fbff", panel_bottom="#eaf1ff", info="#e9efff", info_text="#263f7c", button_text="#ffffff", mark_fill="#eaf1ff"),
    "dark": dict(bg="#111725", text="#f1f5f9", muted="#b3c2d6", panel="#1c273a", accent="#60a5fa", border="#334155", field="#222d40", wire="#547ab6", frame="#547ab6", panel_top="#202b3e", panel_bottom="#172336", info="#24345b", info_text="#d4e5ff", button_text="#10213a", mark_fill="#172842"),
}

@st.cache_data(show_spinner=False)
def font_css():
    folder = ROOT / "assets" / "fonts"
    matrix = base64.b64encode((folder / "MatrixSansSmooth-Regular.woff2").read_bytes()).decode("ascii")
    manrope = base64.b64encode((folder / "Manrope-Variable.ttf").read_bytes()).decode("ascii")
    return ('@font-face{font-family:"Matrix Sans Smooth";src:url(data:font/woff2;base64,' + matrix + ') format("woff2");font-weight:400;font-style:normal;font-display:swap}'
            '@font-face{font-family:Manrope;src:url(data:font/ttf;base64,' + manrope + ') format("truetype");font-weight:200 800;font-style:normal;font-display:swap}')

def apply_theme():
    if "ui_theme" not in st.session_state:
        st.session_state.ui_theme = "Тёмная" if st.query_params.get("theme") == "dark" else "Светлая"
    theme = "dark" if st.session_state.ui_theme == "Тёмная" else "light"
    if theme == "dark" or "theme" in st.query_params:
        if st.query_params.get("theme") != theme:
            st.query_params["theme"] = theme
    variables = ";".join("--pf-" + k.replace("_","-") + ":" + v for k,v in PALETTES[theme].items())
    css = (ROOT / "ui.css").read_text(encoding="utf-8")
    st.html("<style>:root{" + variables + ";color-scheme:" + theme + "}" + font_css() + css + "</style>")
    return theme

def brand(local_live, theme):
    badge = '<span class="pf-badge">Конкурсный TEST</span>' if local_live else ""
    st.markdown('<div class="pf-canvas pf-' + theme + '"><div class="pf-brand">'
        '<span class="pf-mark" aria-hidden="true"><span class="pf-letter-p">P</span><span class="pf-letter-f">F</span></span>PayFulfill AI</div>'
        '<svg class="pf-header-trace" viewBox="0 0 600 34" preserveAspectRatio="none" aria-hidden="true"><polyline points="0,26 98,26 118,7 596,7"/><circle cx="598" cy="7" r="2"/></svg>' +
        badge + '</div>', unsafe_allow_html=True)

def intro(role, entry_mode):
    if role == "Продавец в демо":
        heading = "Согласование и запуск заказа"
        desc = "Утвердите состав сметы. Передайте бриф в работу после подтверждения оплаты."
    elif entry_mode == "Ручная форма":
        heading = "Соберите смету вручную"
        desc = "Укажите количество карточек и адаптаций. Прайс и правила расчёта те же."
    else:
        heading = "Из сообщения клиента в смету"
        desc = "Вставьте запрос на дизайн карточек. Уточните детали и проверьте сумму до оплаты."
    st.markdown('<div class="pf-intro"><h1 class="pf-heading">' + heading + '</h1><p class="pf-desc">' + desc + '</p></div>', unsafe_allow_html=True)

def money(kopecks):
    return f"{kopecks//100:,}".replace(","," ") + f",{kopecks%100:02d} ₽"

def summary(profile, card, adaptation, total, include_total=True):
    rates = PRICES[profile]
    exact = card*rates["card"] + adaptation*rates["adaptation"] == total
    rows = []
    for label, count, code in (("Дизайн карточки",card,"card"),("Адаптация карточки",adaptation,"adaptation")):
        if count:
            amount = money(count*rates[code]) if exact else "По сохранённой смете"
            unit = money(rates[code]) + " / шт." if exact else "Тариф сохранённой версии"
            rows.append('<div><dt>' + label + ' × ' + str(count) + '</dt><dd><strong>' + amount + '</strong><small>' + unit + '</small></dd></div>')
    if include_total:
        rows.append('<div class="pf-summary-total"><dt>Итого</dt><dd>' + money(total) + '</dd></div>')
    st.markdown('<div class="pf-summary"><dl>' + "".join(rows) + '</dl></div>', unsafe_allow_html=True)

def quote_heading(view, seller=False):
    version = view["versions"][-1]
    active = next((a for a in reversed(view["attempts"]) if a["state"]!="canceled"),None)
    status = "Нужна сверка" if view["review"] else "В работе" if view["brief"] else "Оплата" if active else "Утверждена" if view["approved"] else "На утверждении"
    title = "Смета " + view["id"][:8] + " · v" + str(version["n"])
    if seller:
        title += " · " + money(version["total"])
        st.markdown('<div class="pf-quote-title">' + html.escape(title) + '</div>', unsafe_allow_html=True)
    else:
        st.markdown('<div class="pf-quote-head"><strong>' + html.escape(title) + '</strong><span class="pf-status">' + status + '</span><b>' + money(version["total"]) + '</b></div>', unsafe_allow_html=True)

def services(profile):
    p = PRICES[profile]
    st.markdown('<div class="pf-services"><div><strong>Дизайн карточки</strong><span>' + money(p["card"]) + ' / шт.</span></div><div><strong>Адаптация карточки</strong><span>' + money(p["adaptation"]) + ' / шт.</span></div></div>', unsafe_allow_html=True)
