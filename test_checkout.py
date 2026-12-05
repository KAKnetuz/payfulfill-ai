import unittest
from payments import get_confirmation_url, is_allowed_checkout_url

PAYMENT_ID = "00000000-0000-4000-8000-000000000001"
URL = "https://yoomoney.ru/checkout/payments/v2/contract?orderId=" + PAYMENT_ID

class CheckoutTests(unittest.TestCase):
    def test_exact_observed_route_and_payment(self):
        self.assertTrue(is_allowed_checkout_url(URL, PAYMENT_ID))
        self.assertEqual(get_confirmation_url({"confirmation_url": URL}), URL)

    def test_nested_redirect_is_preserved(self):
        data = {"confirmation": {"type": "redirect", "confirmation_url": URL}}
        self.assertEqual(get_confirmation_url(data), URL)
        self.assertTrue(is_allowed_checkout_url(get_confirmation_url(data), PAYMENT_ID))
        self.assertEqual(get_confirmation_url({**data, "confirmation_url": URL}), URL)

    def test_missing_unsupported_or_conflicting_link(self):
        for data in ({}, None, {"confirmation_url": 123}, {"confirmation": []},
                     {"confirmation": {"type": "qr", "confirmation_url": URL}},
                     {"confirmation_url": URL, "confirmation": {"confirmation_url": URL + "x"}}):
            with self.subTest(data=data):
                self.assertIsNone(get_confirmation_url(data))

    def test_rejects_origin_spoofing_and_ports(self):
        for origin in ("http://yoomoney.ru", "https://evil.example",
                       "https://yoomoney.ru.evil.example", "https://sub.yoomoney.ru",
                       "https://yoomoney.ru.", "https://yoomoney.ru:443",
                       "https://yoomoney.ru:", "https://user@yoomoney.ru",
                       "https://user:pass@yoomoney.ru", "https://yoomoney.ru@evil.example",
                       "https://yookassa.ru", "//yoomoney.ru"):
            value = origin + "/checkout/payments/v2/contract?orderId=" + PAYMENT_ID
            with self.subTest(origin=origin):
                self.assertFalse(is_allowed_checkout_url(value, PAYMENT_ID))

    def test_rejects_other_paths_and_encoded_path(self):
        for path in ("/", "/api-pages/v2/payment-confirm/epl",
                     "/checkout/payments/v2/contract/", "/checkout/payments/v2/contract/other",
                     "/checkout/payments/v2/%63ontract", "/x/../checkout/payments/v2/contract"):
            with self.subTest(path=path):
                self.assertFalse(is_allowed_checkout_url("https://yoomoney.ru" + path + "?orderId=" + PAYMENT_ID, PAYMENT_ID))

    def test_rejects_payment_swap_duplicate_and_redirect_parameters(self):
        for query in ("", "orderId=", "orderId=other", "orderId=" + PAYMENT_ID + "&orderId=" + PAYMENT_ID,
                      "orderId=" + PAYMENT_ID + "&redirect=https://evil.example", "orderId",
                      "other=" + PAYMENT_ID):
            with self.subTest(query=query):
                self.assertFalse(is_allowed_checkout_url("https://yoomoney.ru/checkout/payments/v2/contract?" + query, PAYMENT_ID))

    def test_rejects_control_characters_backslashes_and_fragments(self):
        for value in (None, 1, " " + URL, URL + " ", URL + "#", URL + "#anything",
                      URL + "\n", URL.replace("yoomoney", "\nyoomoney"),
                      URL.replace("/checkout", "\\checkout"), "javascript:alert(1)"):
            with self.subTest(value=value):
                self.assertFalse(is_allowed_checkout_url(value, PAYMENT_ID))
        self.assertFalse(is_allowed_checkout_url(URL, None))

if __name__ == "__main__":
    unittest.main()
