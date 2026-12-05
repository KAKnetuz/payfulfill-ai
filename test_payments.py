import hashlib
import unittest
from unittest.mock import patch
from domain import RuleError
from payments import MCP, ContestMCP, MCP_URL

class ContestTests(unittest.TestCase):
    def setUp(self):
        self.token="synthetic-unit-test-only"
        self.binding=dict(endpoint=MCP_URL,shop_id="synthetic-shop",test_store_confirmed=True,token_sha256=hashlib.sha256(self.token.encode()).hexdigest())
        self.mcp=ContestMCP(self.token,self.binding,True)
    def test_requires_opt_in_and_bound_access(self):
        for token,binding,opt in (("other",self.binding,True),(self.token,self.binding,False),(self.token,{**self.binding,"endpoint":"https://example.org"},True),(self.token,{**self.binding,"shop_id":""},True)):
            with self.assertRaises(RuleError): ContestMCP(token,binding,opt)
    def test_generic_mcp_stays_closed(self):
        with patch.object(MCP,"discover",return_value=[{"name":"get_payment","outputSchema":{"properties":{}}}]):
            with self.assertRaises(RuleError): MCP(self.token).create(810000,"ref")
    def test_contest_rejects_explicit_live_or_wrong_shop(self):
        base=dict(id="id",status="pending",amount=dict(value="8100.00",currency="RUB"))
        for changes in ({"test":False},{"shop_id":"1"},{"recipient":{"account_id":"1"}},{"test":None}):
            with self.assertRaises(RuleError): self.mcp.verified_fact({**base,**changes})
        self.assertTrue(self.mcp.verified_fact(base)["test"])
    def test_creation_uses_only_discovered_fields(self):
        tools=[dict(name="create_payment",inputSchema=dict(properties=dict(amount={},description={}))),dict(name="get_payment",inputSchema=dict(properties=dict(id={})))]
        with patch.object(ContestMCP,"discover",return_value=tools),patch.object(ContestMCP,"tool",return_value={"id":"created"}) as call:
            self.mcp.create(810000,"synthetic-reference")
            args=call.call_args.args
            self.assertEqual(args[0],"create_payment")
            self.assertEqual(args[1]["amount"],dict(value="8100.00",currency="RUB"))
            self.assertEqual(args[1]["description"],"synthetic-reference")
            self.assertNotIn("receipt",args[1])
    def test_no_refund_tool(self):
        with self.assertRaises(RuleError): self.mcp.tool("create_refund",{})

if __name__=="__main__":
    unittest.main()
