import unittest
from strata.cas.chunker import FastCDCChunker

class TestChunkBytesRegression(unittest.TestCase):
    def test_chunks_reconstruct_original_payload(self):
        payload = bytes(range(256)) * 16
        chunker = FastCDCChunker(min_size=64, avg_size=128, max_size=256)
        chunks = list(chunker.chunk_bytes(payload))
        self.assertTrue(chunks)
        self.assertEqual(b"".join(chunk for _, chunk in chunks), payload)
        expected_offset = 0
        for offset, chunk in chunks:
            self.assertEqual(offset, expected_offset)
            self.assertGreater(len(chunk), 0)
            expected_offset += len(chunk)
        self.assertEqual(expected_offset, len(payload))

if __name__ == "__main__":
    unittest.main()