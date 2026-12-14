import io
import unittest
from strata.cas.chunker import FastCDCChunker

class TestChunkStreamRegression(unittest.TestCase):
    def test_stream_chunks_reconstruct_original_payload(self):
        payload = bytes(range(251)) * 20
        chunker = FastCDCChunker(min_size=64, avg_size=128, max_size=256)
        chunks = list(chunker.chunk_stream(io.BytesIO(payload)))
        self.assertTrue(chunks)
        self.assertEqual(b"".join(chunk for _, chunk in chunks), payload)
        offset = 0
        for chunk_offset, chunk in chunks:
            self.assertEqual(chunk_offset, offset)
            offset += len(chunk)
        self.assertEqual(offset, len(payload))

if __name__ == "__main__":
    unittest.main()