import json
import os
import re
import uuid
from pathlib import Path
import streamlit as st
from domain import SOURCE_UNAVAILABLE, Store, RuleError, PRICES, price, unit_rates, version_rates
from extraction import extract, resolve
from payments import ContestMCP, fake_fact, is_allowed_checkout_url, pending_checkout_url
from ui import apply_theme, brand, intro, money, summary, quote_heading, services

DEMO_SAMPLE = "Нужно 5 карточек и 2 адаптации"

st.set_page_config(page_title="PayFulfill AI", page_icon="◩", layout="centered")
local_live = os.environ.get("PF_MODE") == "contest_local"
if local_live and (st.get_option("server.address") != "127.0.0.1" or os.environ.get("PF_CONTEST_OPT_IN") != "1"):
    st.error("Конкурсный live разрешён только на 127.0.0.1 с явным локальным opt-in.")
    st.stop()

store = Store(os.environ.get("PF_DB", str(Path(__file__).with_name("contest.db" if local_live else "demo.db"))))
if "owner" not in st.session_state:
    store.cleanup()
    st.session_state.owner = store.session()
    # demo-prefill: fill the first editor only in a new guest session.
    # A URL can select the fixed example, never supply text or change payment mode.
    if not local_live and st.query_params.get_all("demo") == ["1"]:
        st.session_state.source_shadow_studio = DEMO_SAMPLE
owner = st.session_state.owner

def local_mcp():
    binding = json.loads(Path(__file__).with_name(".secrets").joinpath("contest-binding.json").read_text(encoding="utf-8-sig"))
    return ContestMCP(os.environ.get("PF_CONTEST_MCP_TOKEN",""), binding, opt_in=os.environ.get("PF_CONTEST_OPT_IN")=="1")

def remember_message(profile, key):
    st.session_state["source_shadow_"+profile] = st.session_state.get(key,"")

def known_off_catalog(source):
    # UI guidance for one confidently known off-catalog item; never infer counts.
    logo = r"логотип(?:а|у|ом|е|ы|ов|ам|ами|ах)?"
    # These explicit exclusions are not requests for a logo. Unknown wording is
    # left to the existing manual flow; this UI hint does not alter live parsing.
    source = re.sub(rf"\bбез\s+{logo}\b|\b{logo}\s+не\s+(?:нужен|нужны|требуется|требуются)\b|\bне\s+(?:нужен|нужны|требуется|требуются)\s+{logo}\b", "", source, flags=re.I)
    return bool(re.search(rf"\b{logo}\b", source, re.I))

def reset_manual_scope(profile):
    st.session_state["manual_scope_"+profile] = None

def set_example(profile, source):
    st.session_state["message_"+profile] = source
    st.session_state["source_shadow_"+profile] = source
    st.session_state.pop("draft_"+profile,None)
    reset_manual_scope(profile)

theme = apply_theme()
brand(local_live, theme)
with st.container(key="pf_controls"):
    role = st.radio("Роль в демо", ["Клиент","Продавец в демо"], horizontal=True, key="role_choice")
    pending_edit = st.session_state.pop("open_edit", None)
    if pending_edit:
        p, oid, source = pending_edit
        st.session_state["edit_target_"+p] = oid
        st.session_state["message_"+p] = source
        st.session_state["source_shadow_"+p] = source
        st.session_state["manual_source_"+p] = source
        st.session_state.pop("draft_"+p,None)
        st.session_state["entry_choice"] = "Заявка с разбором"
    if role == "Клиент":
        if "entry_choice" not in st.session_state:
            st.session_state.entry_choice = st.session_state.get("entry_shadow","Заявка с разбором")
        with st.container(key="pf_entry_mode"):
            entry_mode = st.radio("Как составить смету", ["Заявка с разбором","Ручная форма"], horizontal=True, key="entry_choice")
        st.session_state.entry_shadow = entry_mode
    else:
        entry_mode = "Заявка с разбором"
    with st.expander("Настройки"):
        profile = st.selectbox("Прайс-профиль", list(PRICES), format_func=lambda key:PRICES[key]["title"])
        st.radio("Тема", ["Светлая","Тёмная"], horizontal=True, key="ui_theme")
if local_live:
    st.info("Конкурсный TEST: YandexGPT и официальный MCP ЮKassa. Только синтетические данные. Сметы видны только в этом сеансе.")
else:
    st.info("Открытое демо: локальный разбор, симуляция платежей. Используйте вымышленные данные. Сметы видны только в этом сеансе.")
intro(role, entry_mode)

def save_draft(source, cards, adaptations):
    store.touch(owner)
    target = st.session_state.get("edit_target_"+profile)
    oid = store.save(owner,profile,source,cards,adaptations,target)
    st.session_state["last_saved_"+profile] = oid
    st.session_state["clear_editor_"+profile] = True
    st.session_state.pop("draft_"+profile,None)
    st.session_state.pop("edit_target_"+profile,None)
    st.session_state["saved_notice_"+profile] = True
    st.rerun()

def editor():
    message_key = "message_"+profile
    if st.session_state.pop("clear_editor_"+profile,False):
        st.session_state[message_key] = ""
        st.session_state["source_shadow_"+profile] = ""
        st.session_state["manual_source_"+profile] = ""
        st.session_state["manual_cards_"+profile] = None
        st.session_state["manual_adapt_"+profile] = 0
        reset_manual_scope(profile)
    if message_key not in st.session_state:
        st.session_state[message_key] = st.session_state.get("source_shadow_"+profile,"")
    if entry_mode == "Ручная форма":
        with st.container(border=False,key="pf_manual"):
            st.caption("Введите числа вручную. Прайс и расчёт такие же, как при разборе текста.")
            manual_key = "manual_source_"+profile
            st.session_state[manual_key] = st.session_state.get("source_shadow_"+profile, "")
            source = st.text_area("Исходное сообщение клиента",max_chars=2000,height=68,key=manual_key,on_change=remember_message,args=(profile,manual_key))
            st.caption("Добавьте исходное сообщение: продавец сверяет по нему состав.")
            partial = not local_live and known_off_catalog(source)
            if partial:
                st.warning("Логотипа нет в прайсе. Ниже возможен только неполный предварительный расчёт; сохранить эту заявку нельзя. Передайте весь заказ на ручное согласование или самостоятельно создайте отдельную заявку только на позиции из прайса, явно изменив исходное сообщение.")
            card_key, adapt_key = "manual_cards_"+profile, "manual_adapt_"+profile
            st.session_state.setdefault(card_key, None)
            st.session_state.setdefault(adapt_key, 0)
            cards = st.number_input("Карточки",min_value=1,max_value=100,value=None,step=1,key=card_key)
            st.caption("Укажите количество карточек, от 1 до 100.")
            adaptations = st.number_input("Адаптации",min_value=0,max_value=1000,value=None,step=1,key=adapt_key,on_change=reset_manual_scope,args=(profile,))
            scope = None
            if adaptations:
                scope = st.radio("Как считать адаптации",["Всего","На каждую карточку"],index=None,horizontal=True,key="manual_scope_"+profile)
                if scope is None:
                    st.info("Выберите явно: адаптации всего или на каждую карточку.")
            else:
                reset_manual_scope(profile)
            ready = cards is not None and adaptations is not None and (adaptations == 0 or scope is not None)
            total_adaptations = None
            if ready:
                total_adaptations = int(adaptations)*(int(cards) if scope=="На каждую карточку" else 1)
                if total_adaptations > 1000:
                    st.warning("После пересчёта допустимо не более 1000 адаптаций. Уменьшите объём.")
                    ready = False
                else:
                    st.subheader("Предварительный расчёт позиций из прайса" if partial else "Предварительный расчёт")
                    st.caption(f"Итоговое число адаптаций: {total_adaptations}.")
                    summary(unit_rates(profile),int(cards),total_adaptations,price(profile,int(cards),total_adaptations))
                    st.caption("Этот частичный расчёт нельзя сохранить или оплатить." if partial else "Сохранение не создаёт платёж. Состав и сумму затем утверждает продавец.")
            if st.button("Сохранить смету из формы",type="primary",disabled=partial or not source.strip() or not ready):
                save_draft(source,int(cards),total_adaptations)
            if st.button("Очистить черновик"):
                st.session_state["clear_editor_"+profile] = True
                st.session_state.pop("edit_target_"+profile,None)
                st.session_state.pop("draft_"+profile,None)
                st.rerun()
        return
    with st.container(border=False,key="pf_entry"):
        if st.session_state.get("saved_notice_"+profile):
            st.success("Смета сохранена. Следующий шаг: её утверждает продавец.")
        st.session_state[message_key] = st.session_state.get("source_shadow_"+profile, "")
        source = st.text_area("Заявка",placeholder="Например: 3 карточки и 2 адаптации",max_chars=2000,height=68,key=message_key,on_change=remember_message,args=(profile,message_key))
        if not local_live:
            st.caption("Офлайн-симуляция разбора: распознаёт только фиксированные примеры. Другие заявки по прайсу заполните в ручной форме.")
        if st.button("Разобрать заявку",type="primary"):
            store.touch(owner)
            result = extract(source,"live" if local_live else "fake")
            st.session_state["draft_"+profile] = dict(source=source,result=result,scope=None)
            st.session_state.pop("saved_notice_"+profile,None)
        draft = st.session_state.get("draft_"+profile)
        if draft and draft["source"] != source:
            # Never display or save quantities parsed from a message no longer
            # in the editor, including after a round trip through manual mode.
            st.session_state.pop("draft_"+profile,None)
            st.info("Текст изменился. Разберите заявку заново, чтобы обновить смету.")
            draft = None
        if source or draft:
            if st.button("Очистить черновик"):
                st.session_state.pop("draft_"+profile,None)
                st.session_state.pop("edit_target_"+profile,None)
                st.session_state["clear_editor_"+profile] = True
                st.session_state.pop("saved_notice_"+profile,None)
                st.rerun()
        with st.expander("Примеры заявок"):
            st.button("5 карточек и 2 адаптации",on_click=set_example,args=(profile,DEMO_SAMPLE))
            st.button("3 макета, 2 ресайза на каждый",on_click=set_example,args=(profile,"3 макета, 2 ресайза на каждый"))
            st.button("Нужен логотип",on_click=set_example,args=(profile,"Нужен логотип"))
        if draft:
            result = draft["result"]
            if result["status"] == "manual":
                if not local_live and known_off_catalog(draft["source"]):
                    st.warning("Логотипа нет в прайсе. Передайте его на ручное согласование: полную смету этой заявки здесь составить нельзя. В ручной форме можно увидеть только предварительный расчёт позиций из прайса; сохранение смешанной заявки заблокировано.")
                elif not local_live:
                    st.info("Офлайн-симуляция не распознала эту формулировку. Это ограничение набора примеров, а не вывод о наличии услуг в прайсе. Для известных позиций выберите «Ручная форма»: исходный текст сохранится, количества укажите самостоятельно.")
                else:
                    st.info(result.get("reason","Нужен ручной разбор. Для известных позиций переключитесь на ручную форму."))
            else:
                scope = draft.get("scope") or result["scope"]
                if result["status"]=="clarify" and not draft.get("scope"):
                    st.info("Адаптации указаны всего или на каждую карточку?")
                    left,right=st.columns(2)
                    with left:
                        if st.button("Всего"):
                            draft["scope"]="total"
                            st.rerun()
                    with right:
                        if st.button("На каждую"):
                            draft["scope"]="each"
                            st.rerun()
                else:
                    try:
                        cards,adaptations=resolve(result,scope)
                    except RuleError as error:
                        st.warning(f"{error} Измените заявку или выберите «Ручная форма».")
                        # The invalid preview must not hide already saved orders.
                        return
                    st.header("Проверьте состав")
                    with st.expander("Исходное сообщение"):
                        st.text(draft["source"])
                    st.caption("Позиции перенесены из заявки. Проверьте объём перед отправкой на утверждение.")
                    if result["status"]=="clarify":
                        st.caption("Уточнение: всего." if scope=="total" else "Уточнение: на каждую карточку.")
                    summary(unit_rates(profile),cards,adaptations,price(profile,cards,adaptations))
                    st.caption("Позиции подтверждены цитатами модели. Сумма рассчитана по прайсу." if local_live else "Симуляция: локальный разбор без вызова модели. Сумма рассчитана по прайсу.")
                    st.caption("Сохранение не создаёт платёж. Состав можно изменить до согласования.")
                    if st.button("Сохранить смету",type="primary"):
                        save_draft(draft["source"],cards,adaptations)
    with st.expander("Услуги и цены"):
        services(profile)

def start_payment(view):
    oid=view["id"];v=view["versions"][-1]
    store.touch(owner)
    # This explicit button action is the client's confirmation for this version.
    if local_live:
        mcp=local_mcp()
        aid=store.reserve(owner,profile,oid,v["n"],True,"live")
        try:
            data=mcp.create(v["total"],f"PF:{oid}:v{v['n']}")
            store.bind(owner,profile,oid,aid,data.get("id"))
            fact=mcp.verified_fact(data)
            state=store.reconcile(owner,profile,oid,aid,fact)
            st.session_state["confirmation_"+aid]=pending_checkout_url(data, fact["id"], state)
        except RuleError:
            st.error("Создание не подтверждено. Сохранённую попытку нужно сверить; повторное создание запрещено.")
            st.stop()
    else:
        aid=store.reserve(owner,profile,oid,v["n"],True)
        store.bind(owner,profile,oid,aid,str(uuid.uuid4()))
        fresh=store.view(owner,profile,oid)
        attempt=fresh["attempts"][-1]
        store.reconcile(owner,profile,oid,aid,fake_fact(fresh,attempt,"pending"))
    st.rerun()

def check_payment(view,active):
    oid=view["id"]
    store.touch(owner)
    if local_live:
        if not active["external"]:
            raise RuleError("Внешний ID неизвестен. Только ручная сверка, новая попытка запрещена.")
        mcp=local_mcp()
        data=mcp.read(active["external"])
        try:
            fact=mcp.verified_fact(data)
        except RuleError:
            st.session_state.pop("confirmation_"+active["id"],None)
            store.reconcile(owner,profile,oid,active["id"],{})
            raise
        state=store.reconcile(owner,profile,oid,active["id"],fact)
        key="confirmation_"+active["id"]
        st.session_state[key]=pending_checkout_url(data, active["external"], state, st.session_state.get(key))
    else:
        status=st.session_state.get("fake_outcome_"+active["id"],active["state"])
        store.reconcile(owner,profile,oid,active["id"],fake_fact(view,active,status))
    st.rerun()

def render_order(view):
    oid=view["id"];v=view["versions"][-1]
    seller=role=="Продавец в демо"
    active=next((a for a in reversed(view["attempts"]) if a["state"]!="canceled"),None)
    with st.container(border=True,key="quote_"+oid):
        quote_heading(view,seller)
        rates = version_rates(v)
        if seller:
            lines = []
            for label, count, code in (("Дизайн карточки",v["card"],"card"),("Адаптация карточки",v["adaptation"],"adaptation")):
                if count:
                    unit = "по " + money(rates[code]) if rates[code] is not None else "(цена за единицу не сохранена)"
                    lines.append(f"{label} × {count} {unit}")
            st.text(" · ".join(lines))
        else:
            summary(rates,v["card"],v["adaptation"],v["total"],include_total=False)
        with st.expander("Исходный текст этой версии" if seller else "Реквизиты для сверки"):
            st.text(v["source"] if v["source"] is not None else SOURCE_UNAVAILABLE)
            st.caption(f"Версия v{v['n']} · валюта RUB")
        if len(view["versions"])>1:
            prev=view["versions"][-2]
            st.caption(f"Предыдущая v{prev['n']}: {prev['card']} карточек, {prev['adaptation']} адаптаций, {money(prev['total'])}. Новая версия требует утверждения.")
        if view["review"]:
            st.error("Нужна сверка. Новый платёж заблокирован. Продавцу нужно вручную сверить заказ; автоматического возврата нет.")
            return
        if view["brief"]:
            st.success("Оплата подтверждена. Бриф передан в работу.")
            with st.expander("Посмотреть бриф"):
                st.text(view["brief"])
            return
        if not view["approved"]:
            st.info("На утверждение · проверьте состав и сумму этой версии." if seller else "Ожидает утверждения продавцом")
            if seller:
                if st.button(f"Утвердить v{v['n']}",type="primary",key="approve_"+oid):
                    store.touch(owner)
                    store.approve(owner,profile,oid,v["n"],"demo_seller")
                    st.rerun()
            else:
                st.caption("Продавец проверит состав. До утверждения можно внести правку; оплата ещё недоступна.")
        elif not active:
            st.success("Утверждена · оплата ещё не начата" if seller else "Утверждено продавцом")
        if not seller:
            with st.expander("Изменить отдельные позиции"):
                cards=st.number_input("Карточки",1,100,v["card"],step=1,key="edit_cards_"+oid)
                adaptations=st.number_input("Адаптации",0,1000,v["adaptation"],step=1,key="edit_adapt_"+oid)
                if st.button("Сохранить правку",key="edit_save_"+oid):
                    store.touch(owner)
                    store.revise_quantities(owner,profile,oid,int(cards),int(adaptations))
                    st.rerun()
            if st.button("Ввести полный состав заново",key="requote_"+oid):
                st.session_state.open_edit=(profile,oid,v["source"] or "")
                st.rerun()
            if view["approved"] and not active:
                st.caption("Тестовая оплата: деньги не спишутся.")
                if st.button("К оплате · "+money(v["total"]),type="primary",key="pay_"+oid):
                    start_payment(view)
        if active:
            if active["n"]!=v["n"]:
                st.warning(f"Существующая оплата относится к v{active['n']}. Текущая смета — v{v['n']}. Не создавайте вторую попытку.")
            if active["state"]=="unknown":
                st.warning("Исход оплаты неизвестен. Бриф недоступен; новую попытку создавать нельзя.")
            elif st.session_state.get("fake_outcome_"+active["id"])=="succeeded" and not local_live:
                st.info("Проверьте статус, чтобы подтвердить оплату. Бриф пока недоступен.")
            else:
                st.info("Ожидает оплаты. Бриф пока недоступен.")
            if not local_live and not seller:
                st.caption("Симуляция: деньги не списываются.")
                if st.button("Имитировать оплату",key="simulate_"+oid):
                    st.session_state["fake_outcome_"+active["id"]]="succeeded"
                    st.rerun()
            if st.button("Проверить статус",key="check_"+oid):
                check_payment(view,active)
            if local_live and active["state"]=="pending":
                link=st.session_state.get("confirmation_"+active["id"])
                if link and is_allowed_checkout_url(link,active["external"]):
                    st.link_button("Открыть тестовую платёжную форму",link)
                    st.caption("Тестовую форму подтверждает человек. После возврата нажмите «Проверить статус».")
                elif link:
                    st.error("Адрес платёжной формы не прошёл проверку. Нужна ручная сверка.")
                else:
                    st.error("MCP не вернул единственный поддерживаемый адрес оплаты. Нужна сверка существующей попытки; новую не создавайте.")
            if not local_live and seller:
                with st.expander("Управление симуляцией"):
                    outcome=st.selectbox("СИМУЛЯТОР результата (только свой сеанс)",["pending","succeeded","canceled","unknown"],key="outcome_"+oid)
                    if st.button("Применить тестовый результат",key="apply_"+oid):
                        store.touch(owner)
                        store.reconcile(owner,profile,oid,active["id"],fake_fact(view,active,outcome))
                        st.rerun()

try:
    if role=="Клиент":
        editor()
        st.header("Мои сметы")
    else:
        st.header("Рабочий экран продавца")
        st.caption("Профиль "+PRICES[profile]["title"]+" · только сметы текущего синтетического сеанса.")
        st.info("Можно утверждать только сметы этого гостевого сеанса.")
    views=[store.view(owner,profile,oid) for oid in store.list_ids(owner,profile)]
    if role=="Продавец в демо":
        groups={"Все":views,"На утверждение":[v for v in views if not v["approved"] and not v["review"] and not v["brief"]],"Нужна сверка":[v for v in views if v["review"]],"В работе":[v for v in views if v["brief"]]}
        queue=st.selectbox("Очередь продавца",list(groups),format_func=lambda key:key+" · "+str(len(groups[key])))
        views=groups[queue]
    if not views:
        st.info("У этого профиля пока нет смет. Создайте первую по заявке выше." if role=="Клиент" else "В этой очереди пока нет смет.")
    for view in views:
        render_order(view)
except RuleError as error:
    st.error(str(error))
except Exception:
    st.error("Операция не подтверждена. Сохранённые данные не потеряны. Проверьте текущий заказ перед повтором.")
