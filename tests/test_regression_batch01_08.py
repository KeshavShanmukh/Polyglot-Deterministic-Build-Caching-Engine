import io
import unittest
from strata.lsp.transport import JsonRpcTransport

class TestJsonRpcIncompleteFrameRegression(unittest.TestCase):
    def test_truncated_body_returns_none(self):
        stream = io.BytesIO(b"Content-Length: 8\r\n\r\nabc")
        transport = JsonRpcTransport(stream, io.BytesIO())
        self.assertIsNone(transport.read_message())

    def test_clean_eof_returns_none(self):
        transport = JsonRpcTransport(io.BytesIO(b""), io.BytesIO())
        self.assertIsNone(transport.read_message())

if __name__ == "__main__":
    unittest.main()