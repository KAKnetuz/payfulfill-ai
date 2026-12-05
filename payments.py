"""Official MCP only; no YooKassa REST. Creation remains fail-closed."""
import json
import uuid
from decimal import Decimal
import requests
from domain import RuleError

MCP_URL="https://mcp.yookassa.ru/hackathon"
class MCP:
    def __init__(self,token):
        self.token=token
        self.session=requests.Session()
        self.session.headers.update({"Authorization":"Bearer "+token,"Accept":"application/json, text/event-stream"})
    def rpc(self,method,params):
        try:
            r=self.session.post(MCP_URL,json={"jsonrpc":"2.0","id":uuid.uuid4().hex,"method":method,"params":params},timeout=30)
            r.raise_for_status()
            if "text/event-stream" in r.headers.get("Content-Type",""):
                values=[json.loads(line[5:].strip()) for line in r.text.splitlines() if line.startswith("data:")]
                data=next(v for v in values if "result" in v or "error" in v)
            else:
                data=r.json()
            if "error" in data:
                raise RuleError("MCP отклонил запрос; состояние требует сверки.")
            return data["result"]
        except (requests.RequestException,ValueError,KeyError,StopIteration):
            raise RuleError("MCP недоступен; не повторяйте создание.") from None
    def discover(self):
        self.rpc("initialize",{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"payfulfill","version":"0.1"}})
        return self.rpc("tools/list",{})["tools"]
    def tool(self,name,arguments):
        if name not in ("create_payment","get_payment"):
            raise RuleError("Инструмент запрещён.")
        result=self.rpc("tools/call",{"name":name,"arguments":arguments})
        if result.get("isError"):
            raise RuleError("Ошибка MCP; нужна сверка.")
        data=result.get("structuredContent")
        if data is None:
            texts=[c["text"] for c in result.get("content",[]) if c.get("type")=="text"]
            try:
                data=json.loads("\n".join(texts))
            except ValueError:
                raise RuleError("Не распознан ответ MCP.") from None
        return data
    def create(self,total,reference):
        tools={t["name"]:t for t in self.discover()}
        out=tools.get("get_payment",{}).get("outputSchema",{}).get("properties",{})
        if "test" not in out:
            raise RuleError("BLOCK: MCP не объявляет признак test. Живое создание отключено до доказательства тестовости.")
        return self.tool("create_payment",{"amount":{"value":f"{total//100}.{total%100:02d}","currency":"RUB"},"description":reference,})
    def read(self,external):
        return self.tool("get_payment",{"id":external})

def normalize(data):
    try:
        value=Decimal(data["amount"]["value"])*100
        if not value.is_finite() or value!=value.to_integral_value():
            raise ValueError()
        return dict(id=data["id"],status=data["status"],test=data.get("test"),
                    kopecks=int(value),currency=data["amount"]["currency"],
                    reference=data.get("description"),mode="live")
    except (ValueError,KeyError,TypeError,ArithmeticError):
        raise RuleError("Неверный контракт платежа.") from None

def fake_fact(view,attempt,status):
    version=next(v for v in view["versions"] if v["n"]==attempt["n"])
    return dict(id=attempt["external"],status=status,test=True,kopecks=version["total"],
                currency="RUB",reference=f"PF:{view['id']}:v{attempt['n']}",mode="fake")

class ContestMCP(MCP):
    """Narrow local exception backed by organizer test-store documentation."""
    def __init__(self, token, binding, opt_in=False):
        import hashlib
        self.shop_id=binding.get("shop_id")
        if not opt_in or binding.get("endpoint")!=MCP_URL or not isinstance(self.shop_id,str) or not self.shop_id.strip() or binding.get("test_store_confirmed") is not True:
            raise RuleError("Локальный конкурсный доступ не подтверждён.")
        if binding.get("token_sha256")!=hashlib.sha256(token.encode()).hexdigest():
            raise RuleError("Токен не соответствует подтверждённому конкурсному доступу.")
        super().__init__(token)
    def create(self,total,reference):
        tools={t["name"]:t for t in self.discover()}
        for name,fields in (("create_payment",{"amount","description"}),("get_payment",{"id"})):
            props=tools.get(name,{}).get("inputSchema",{}).get("properties",{})
            if not fields.issubset(props):
                raise RuleError("Контракт MCP изменился: создание заблокировано.")
        # No receipt fabricated, no LK settings changed. If receipt is required,
        # retain unknown reservation and have operator inspect the safe blocker.
        return self.tool("create_payment",{"amount":{"value":f"{total//100}.{total%100:02d}","currency":"RUB"},
            "description":reference,"save_payment_method":"none"})
    def verified_fact(self,data):
        if "test" in data and data["test"] is not True:
            raise RuleError("Ответ противоречит тестовому режиму.")
        shop=data.get("shop_id")
        recipient=data.get("recipient")
        if isinstance(recipient,dict):
            shop=recipient.get("account_id",shop)
        if shop is not None and str(shop)!=self.shop_id:
            raise RuleError("Другой магазин в ответе MCP.")
        fact=normalize(data)
        fact["test"]=True
        fact["test_evidence"]="fixed_contest_endpoint_and_bound_bot_token"
        return fact


# Exact observed checkout route, documented in:
# https://yookassa.ru/developers/using-api/response-handling/http-codes
CHECKOUT_HOST = "yoomoney.ru"
CHECKOUT_PATH = "/checkout/payments/v2/contract"

def get_confirmation_url(data):
    """Use the returned URL unchanged; accept flat MCP and nested redirect forms."""
    if not isinstance(data, dict):
        return None
    values = []
    flat = data.get("confirmation_url")
    if flat is not None and flat != "":
        values.append(flat)
    nested = data.get("confirmation")
    if nested is not None:
        if not isinstance(nested, dict) or nested.get("type") not in (None, "redirect"):
            return None
        value = nested.get("confirmation_url")
        if value is not None and value != "":
            values.append(value)
    if not values or any(not isinstance(value, str) or not value for value in values):
        return None
    if any(value != values[0] for value in values):
        return None
    return values[0]

def is_allowed_checkout_url(value, payment_id):
    """No userinfo, explicit ports, fragments, other hosts/routes or payment swap."""
    from urllib.parse import urlsplit, parse_qs
    if not isinstance(value, str) or not value or len(value) > 4096:
        return False
    if not isinstance(payment_id, str) or not payment_id:
        return False
    if any(ord(char) <= 32 or ord(char) >= 127 for char in value) or "\\" in value or "#" in value:
        return False
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or parsed.netloc != CHECKOUT_HOST
                or parsed.hostname != CHECKOUT_HOST or parsed.path != CHECKOUT_PATH
                or parsed.username is not None or parsed.password is not None
                or parsed.port is not None or parsed.fragment):
            return False
        query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    except (ValueError, TypeError):
        return False
    return set(query) == {"orderId"} and query["orderId"] == [payment_id]


def pending_checkout_url(data, payment_id, state, previous=None):
    """Keep one validated URL only for the same, reconciled pending payment."""
    if state != "pending" or not isinstance(data, dict) or data.get("id") != payment_id:
        return None
    if "confirmation_url" not in data and "confirmation" not in data:
        return previous if is_allowed_checkout_url(previous, payment_id) else None

    # An explicitly empty, malformed or conflicting confirmation is not omission.
    if "confirmation_url" in data and not is_allowed_checkout_url(data["confirmation_url"], payment_id):
        return None
    if "confirmation" in data:
        confirmation = data["confirmation"]
        if not isinstance(confirmation, dict) or not is_allowed_checkout_url(
            confirmation.get("confirmation_url"), payment_id
        ):
            return None
    candidate = get_confirmation_url(data)
    return candidate if is_allowed_checkout_url(candidate, payment_id) else None
