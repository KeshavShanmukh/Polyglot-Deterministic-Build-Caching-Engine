import io
import unittest
from strata.lsp.transport import JsonRpcTransport

class TestJsonRpcUtf8Regression(unittest.TestCase):
    def test_unicode_payload_round_trips(self):
        payload = {
            "jsonrpc": "2.0",
            "method": "test/unicode",
            "params": {"message": "café 東京"},
        }
        writer = io.BytesIO()
        JsonRpcTransport(io.BytesIO(), writer).write_message(payload)
        reader = JsonRpcTransport(io.BytesIO(writer.getvalue()), io.BytesIO())
        self.assertEqual(reader.read_message(), payload)

if __name__ == "__main__":
    unittest.main()