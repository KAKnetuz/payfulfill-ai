import os
import time
import uuid
from pathlib import Path
import streamlit as st
from domain import Store, RuleError, PRICES
from extraction import extract, resolve
from payments import fake_fact, ContestMCP
import json
from urllib.parse import urlparse

st.set_page_config(page_title="PayFulfill AI",page_icon="◩",layout="centered")
st.markdown("""<style>
.block-container{max-width:1040px;padding-top:2rem}
h1{font-size:2rem!important} h2{font-size:1.35rem!important}
button{min-height:44px!important} textarea{font-size:16px!important}
.stMarkdown p{overflow-wrap:anywhere}
</style>""",unsafe_allow_html=True)
st.title("PF · PayFulfill AI")
st.caption("Из заявки — в согласованную смету и бриф после оплаты")
local_live=os.environ.get("PF_MODE")=="contest_local"
if local_live and (st.get_option("server.address")!="127.0.0.1" or os.environ.get("PF_CONTEST_OPT_IN")!="1"):
    st.error("Конкурсный live разрешён только на 127.0.0.1 с явным локальным opt-in.")
    st.stop()
def local_mcp():
    binding=json.loads(Path(__file__).with_name(".secrets").joinpath("contest-binding.json").read_text(encoding="utf-8-sig"))
    return ContestMCP(os.environ.get("PF_CONTEST_MCP_TOKEN",""),binding,opt_in=os.environ.get("PF_CONTEST_OPT_IN")=="1")
if local_live:
    st.warning("ЛОКАЛЬНЫЙ КОНКУРСНЫЙ TEST · YandexGPT + официальный MCP. Только синтетическая заявка; не вводите реальные реквизиты.")
else:
    st.warning("СИМУЛЯЦИЯ · синтетический сеанс · модель и оплата заменены явными тестовыми примерами. Реальные деньги не списываются.")
db_path=os.environ.get("PF_DB",str(Path(__file__).with_name("contest.db" if local_live else "demo.db")))
store=Store(db_path)
if "owner" not in st.session_state:
    store.cleanup()
    st.session_state.owner=store.session()
    st.session_state.started=time.time()
owner=st.session_state.owner
profile=st.selectbox("Прайс-профиль",list(PRICES),format_func=lambda x:PRICES[x]["title"])
st.caption("Два прайса одного демо. Это не два магазина ЮKassa. Данные профилей разделены.")
role=st.radio("Роль в своём демонстрационном сеансе",["Покупатель","Демонстрационный продавец"],horizontal=True)
state_key="order_"+profile
oid=st.session_state.get(state_key)
with st.expander("Настройки и ограничения"):
    st.write("Тема: меню Streamlit → Settings → Theme. Светлая и тёмная темы поддерживаются стандартными контролами.")
    st.write("Сеанс 24 часа, до 10 заказов, до 3 попыток на заказ и 60 действий. Только синтетические данные, до 2000 символов. Ссылок на реальные оплаты нет.")
    st.info("Live доступен только отдельным локальным запуском с opt-in и привязанным конкурсным доступом. Общий MCP без проверяемой тестовости заблокирован. В симуляторе сеть не вызывается.")
try:
    if role=="Покупатель":
        example=st.selectbox("Пример",["Нужно 5 карточек и 2 адаптации","3 макета, 2 ресайза на каждый","3 макета, 2 ресайза","Нужен логотип"])
        text=st.text_area("Исходная заявка",value=example,max_chars=2000,key="text_"+example)
        if st.button("Разобрать пример",type="primary"):
            store.touch(owner)
            st.session_state["draft_"+profile]=(text,extract(text,"live" if local_live else "fake"))
        draft=st.session_state.get("draft_"+profile)
        if draft:
            source,result=draft
            st.write("Исходный текст:",source)
            if result["status"]=="manual":
                st.info(result.get("reason","Нужен менеджер: состав вне прайса либо не подтверждён. Для известных позиций доступна ручная форма."))
            else:
                for e in result["evidence"]:
                    st.caption("Опора: «"+e["quote"]+"»")
                scope=result["scope"]
                if result["status"]=="clarify":
                    st.info("Адаптации нужны всего или на каждую карточку?")
                    answer=st.radio("Уточните объём",["Выберите","Всего","На каждую карточку"],key="scope_"+profile)
                    scope={"Всего":"total","На каждую карточку":"each"}.get(answer)
                if scope:
                    card,adaptation=resolve(result,scope)
                    st.write(f"Карточки: {card} · адаптации: {adaptation}")
                    if st.button("Сохранить новую версию сметы"):
                        store.touch(owner)
                        st.session_state[state_key]=store.save(owner,profile,source,card,adaptation,oid)
                        st.session_state.pop("draft_"+profile,None)
                        st.rerun()
        with st.expander("Ручная форма по тому же прайсу"):
            st.caption("Количество адаптаций — итоговое. Услуги вне прайса передайте менеджеру.")
            cards=st.number_input("Карточки",1,100,5,step=1)
            adaptations=st.number_input("Адаптации всего",0,1000,0,step=1)
            if st.button("Сохранить ручной состав"):
                store.touch(owner)
                st.session_state[state_key]=store.save(owner,profile,text,int(cards),int(adaptations),oid)
                st.rerun()
    if oid:
        view=store.view(owner,profile,oid)
        v=view["versions"][-1]
        st.subheader(f"Смета · версия {v['n']}")
        st.write(f"Карточки {v['card']} · адаптации {v['adaptation']}")
        st.metric("Стоимость",f"{v['total']//100:,} ₽".replace(","," "))
        st.write("Исходная заявка:",view["source"])
        if len(view["versions"])>1:
            prev=view["versions"][-2]
            st.caption(f"Предыдущая v{prev['n']}: {prev['card']} карточек, {prev['adaptation']} адаптаций, {prev['total']//100} ₽. Каждая версия требует нового утверждения.")
        if view["review"]:
            st.error("Нужна ручная сверка. Бриф и новый платёж заблокированы; обратитесь к продавцу. Автоматического возврата нет.")
        elif view["brief"]:
            st.success("В работе · оплата актуальной версии подтверждена")
            st.text(view["brief"])
        else:
            st.info("Утверждено продавцом" if view["approved"] else "На утверждении продавца")
            if role=="Демонстрационный продавец" and not view["approved"]:
                if st.button("Утвердить текущую версию",type="primary"):
                    store.touch(owner)
                    store.approve(owner,profile,oid,v["n"],"demo_seller")
                    st.rerun()
            active=next((a for a in reversed(view["attempts"]) if a["state"]!="canceled"),None)
            if role=="Покупатель" and view["approved"] and not active:
                confirmed=st.checkbox("Подтверждаю переход к тестовой оплате этой версии")
                if st.button("Создать тестовый платёж MCP" if local_live else "Начать симуляцию оплаты",disabled=not confirmed):
                    store.touch(owner)
                    if local_live:
                        mcp=local_mcp()
                        aid=store.reserve(owner,profile,oid,v["n"],confirmed,"live")
                        try:
                            data=mcp.create(v["total"],f"PF:{oid}:v{v['n']}")
                            store.bind(owner,profile,oid,aid,data.get("id"))
                            fact=mcp.verified_fact(data)
                            state=store.reconcile(owner,profile,oid,aid,fact)
                            if state!="review":
                                st.session_state["confirmation_"+aid]=data.get("confirmation_url")
                        except RuleError:
                            st.error("Создание не подтверждено. Попытка сохранена как unknown; повтор запрещён. Нужна ручная сверка, в том числе требования к чеку. Настройки магазина не изменены.")
                            st.stop()
                    else:
                        aid=store.reserve(owner,profile,oid,v["n"],confirmed)
                        store.bind(owner,profile,oid,aid,str(uuid.uuid4()))
                        fresh=store.view(owner,profile,oid)
                        a=fresh["attempts"][-1]
                        store.reconcile(owner,profile,oid,aid,fake_fact(fresh,a,"pending"))
                    st.rerun()
            if active:
                st.write("Статус оплаты:",active["state"],"· версия",active["n"])
                st.caption("Повторная попытка запрещена до подтверждённой отмены. Правка состава создаст новую версию.")
                if st.button("Проверить оплату"):
                    store.touch(owner)
                    if local_live:
                        if not active["external"]:
                            raise RuleError("Внешний ID неизвестен. Только ручная сверка, новая попытка запрещена.")
                        mcp=local_mcp()
                        data=mcp.read(active["external"])
                        try:
                            fact=mcp.verified_fact(data)
                        except RuleError:
                            store.reconcile(owner,profile,oid,active["id"],{})
                            raise
                        store.reconcile(owner,profile,oid,active["id"],fact)
                        st.session_state["confirmation_"+active["id"]]=data.get("confirmation_url")
                    else:
                        store.reconcile(owner,profile,oid,active["id"],fake_fact(view,active,active["state"]))
                    st.rerun()
                if local_live:
                    link=st.session_state.get("confirmation_"+active["id"])
                    if link and active["state"]=="pending":
                        parsed=urlparse(link)
                        if parsed.scheme=="https" and parsed.hostname=="yookassa.ru" and not parsed.username:
                            st.link_button("Открыть тестовую платёжную форму",link)
                            st.caption("Тестовую форму подтверждает человек. После возврата нажмите «Проверить оплату».")
                        else:
                            st.error("Адрес платёжной формы не прошёл проверку. Нужна ручная сверка.")
                if role=="Демонстрационный продавец" and not local_live:
                    outcome=st.selectbox("СИМУЛЯТОР результата (только свой сеанс)",["pending","succeeded","canceled","unknown"])
                    if st.button("Применить тестовый результат"):
                        store.touch(owner)
                        store.reconcile(owner,profile,oid,active["id"],fake_fact(view,active,outcome))
                        st.rerun()
        if st.button("Другой синтетический заказ"):
            st.session_state.pop(state_key,None)
            st.session_state.pop("draft_"+profile,None)
            st.rerun()
except RuleError as e:
    st.error(str(e))
except Exception:
    st.error("Операция не подтверждена. Сохранённые данные не потеряны. Проверьте текущий заказ перед повтором.")
