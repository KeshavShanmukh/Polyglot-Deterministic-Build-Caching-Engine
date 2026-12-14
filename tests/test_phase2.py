"""Unit and integration tests for Phase 2 subsystems: FastCDC, BinaryIndex, LSP, Daemon, Toolchains, and HTML Reports."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from strata.cas.binary_index import BinaryCasIndex
from strata.cas.blob_store import BlobStore
from strata.cas.chunker import ChunkedStore, FastCDCChunker
from strata.cli.main import main as cli_main
from strata.core.config import EngineConfig
from strata.daemon.server import BuildDaemonClient, BuildDaemonServer
from strata.daemon.watcher import WorkspaceWatcher
from strata.lsp.analyzer import path_to_uri
from strata.lsp.server import StrataLanguageServer
from strata.lsp.transport import JsonRpcTransport
from strata.toolchains.adapters import build_reproducible_zipapp
from strata.toolchains.depfile import parse_depfile
from strata.toolchains.reproducible import create_reproducible_tar, create_reproducible_zip


def _encode_lsp(msg: dict[str, object]) -> bytes:
    body = json.dumps(msg, separators=(",", ":")).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


class TestPhase2Subsystems(unittest.TestCase):
    def test_fastcdc_chunking_dedup_and_reconstruction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = BlobStore(root / "cas", compress=False)
            chunked = ChunkedStore(store, FastCDCChunker(min_size=256, avg_size=512, max_size=2048))

            # Construct deterministic 40 KiB payload then insert 100 bytes near front
            base = bytes((i * 31) % 251 for i in range(40_000))
            p1 = root / "v1.bin"
            p2 = root / "v2.bin"
            p1.write_bytes(base)
            p2.write_bytes(b"HEADER_INSERT" * 8 + base)

            m1 = chunked.put_file(p1)
            blobs_after_v1 = store.fsck().total_blobs
            m2 = chunked.put_file(p2)
            blobs_after_v2 = store.fsck().total_blobs

            # Shifted payload should share many trailing chunks instead of duplicating all chunks
            added_chunks = blobs_after_v2 - blobs_after_v1
            self.assertLess(added_chunks, len(m2.chunks))

            restored = root / "restored.bin"
            whole = chunked.reconstruct_file(m2.manifest_digest, restored)
            self.assertEqual(whole.hex_digest, m2.whole_digest.hex_digest)
            self.assertEqual(restored.read_bytes(), p2.read_bytes())

    def test_binary_cas_index_lookup_and_crc_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            idx_path = Path(tmp) / "cas.stix"
            idx = BinaryCasIndex(idx_path)
            d1 = "aa" * 32
            d2 = "ff" * 32
            idx.put(d2, 200, last_access_ns=20, compressed=True)
            idx.put(d1, 100, last_access_ns=10, compressed=False)
            idx.flush()

            reloaded = BinaryCasIndex(idx_path)
            self.assertEqual(len(reloaded), 2)
            rec = BinaryCasIndex.binary_search_file(idx_path, d1)
            self.assertIsNotNone(rec)
            assert rec is not None
            self.assertEqual(rec.size_bytes, 100)

            # Corrupt CRC byte and ensure load fails cleanly
            corrupted = bytearray(idx_path.read_bytes())
            corrupted[-1] ^= 0xFF
            idx_path.write_bytes(bytes(corrupted))
            with self.assertRaises(ValueError):
                BinaryCasIndex(idx_path)

    def test_lsp_server_protocol_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            build_file = ws / "BUILD.strata"
            src = 'let items = glob("*.py")\nfn helper(x) { return x }\ntarget "app" {\n  srcs = items,\n  outs = ["out.txt"],\n  cmd = ["python", "-c", "pass"],\n}\n'
            build_file.write_text(src, encoding="utf-8")
            uri = path_to_uri(build_file)

            requests = b"".join(
                [
                    _encode_lsp({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"rootUri": path_to_uri(ws)}}),
                    _encode_lsp({"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": {"uri": uri, "text": src}}}),
                    _encode_lsp({"jsonrpc": "2.0", "id": 2, "method": "textDocument/hover", "params": {"textDocument": {"uri": uri}, "position": {"line": 0, "character": 13}}}),
                    _encode_lsp({"jsonrpc": "2.0", "id": 3, "method": "textDocument/definition", "params": {"textDocument": {"uri": uri}, "position": {"line": 1, "character": 4}}}),
                    _encode_lsp({"jsonrpc": "2.0", "id": 4, "method": "textDocument/documentSymbol", "params": {"textDocument": {"uri": uri}}}),
                    _encode_lsp({"jsonrpc": "2.0", "id": 5, "method": "textDocument/completion", "params": {"textDocument": {"uri": uri}}}),
                    _encode_lsp({"jsonrpc": "2.0", "id": 6, "method": "textDocument/formatting", "params": {"textDocument": {"uri": uri}}}),
                    _encode_lsp({"jsonrpc": "2.0", "id": 7, "method": "shutdown", "params": {}}),
                    _encode_lsp({"jsonrpc": "2.0", "method": "exit", "params": {}}),
                ]
            )
            out_buf = io.BytesIO()
            server = StrataLanguageServer(ws, reader=io.BytesIO(requests), writer=out_buf)
            rc = server.serve_forever()
            self.assertEqual(rc, 0)

            out_buf.seek(0)
            transport = JsonRpcTransport(out_buf, io.BytesIO())
            messages: list[dict[str, object]] = []
            while (msg := transport.read_message()) is not None:
                messages.append(msg)

            by_id = {m["id"]: m for m in messages if "id" in m}
            self.assertIn("capabilities", by_id[1]["result"])
            self.assertIn("glob", str(by_id[2]["result"]))
            self.assertEqual(by_id[3]["result"]["uri"], uri)
            self.assertGreaterEqual(len(by_id[4]["result"]), 3)
            self.assertGreater(len(by_id[5]["result"]["items"]), 20)
            self.assertEqual(len(by_id[6]["result"]), 1)

    def test_watcher_and_local_ipc_daemon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "strata.root").write_text("", encoding="utf-8")
            (ws / "hello.txt").write_text("hi", encoding="utf-8")
            (ws / "BUILD.strata").write_text(
                'target "copy" {\n  srcs = ["hello.txt"],\n  outs = ["out.txt"],\n  cmd = ["python", "-c", "open(\'out.txt\',\'w\').write(open(\'hello.txt\').read())"],\n}\n',
                encoding="utf-8",
            )

            watcher = WorkspaceWatcher(ws)
            self.assertTrue(watcher.poll().is_empty)
            time.sleep(0.02)
            (ws / "hello.txt").write_text("hi-2", encoding="utf-8")
            delta = watcher.poll()
            self.assertEqual(delta.modified, ("hello.txt",))

            cfg = EngineConfig.discover(ws)
            daemon = BuildDaemonServer(cfg)
            req_lines = "\n".join(
                [
                    json.dumps({"op": "ping", "token": daemon.token}),
                    json.dumps({"op": "build", "token": daemon.token, "targets": []}),
                    json.dumps({"op": "build", "token": daemon.token, "targets": []}),
                    json.dumps({"op": "status", "token": daemon.token}),
                    json.dumps({"op": "shutdown", "token": daemon.token}),
                ]
            ) + "\n"
            out_stream = io.StringIO()
            daemon.serve_streams(io.StringIO(req_lines), out_stream)
            responses = [json.loads(line) for line in out_stream.getvalue().splitlines() if line.strip()]
            self.assertEqual(len(responses), 5)
            self.assertTrue(responses[0]["pong"])
            self.assertTrue(responses[1]["ok"])
            self.assertEqual(responses[1]["stats"]["executed_targets"], 1)
            self.assertTrue(responses[2]["ok"])
            self.assertEqual(responses[2]["stats"]["cached_targets"], 1)
            self.assertEqual(responses[3]["status"]["builds_served"], 2)
            self.assertEqual(responses[3]["status"]["graph_targets"], 1)
            self.assertTrue(responses[4]["shutting_down"])

    def test_depfile_parser_and_reproducible_archives_and_zipapp(self) -> None:
        dep_text = (
            "build/main.o: src/main.c \\\n"
            "  include/my\\ header.h \\\n"
            "  C:\\sdk\\include\\defs.h\n"
        )
        rules = parse_depfile(dep_text)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].targets, ("build/main.o",))
        self.assertEqual(
            rules[0].prerequisites,
            ("src/main.c", "include/my header.h", "C:\\sdk\\include\\defs.h"),
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "a.txt"
            b = root / "b.txt"
            a.write_text("alpha", encoding="utf-8")
            b.write_text("beta", encoding="utf-8")

            tar1 = root / "out1.tar.gz"
            tar2 = root / "out2.tar.gz"
            zip1 = root / "out1.zip"
            zip2 = root / "out2.zip"

            d_tar1 = create_reproducible_tar([("b.txt", b), ("a.txt", a)], tar1)
            d_zip1 = create_reproducible_zip([("b.txt", b), ("a.txt", a)], zip1)

            # Change file mtimes and pass in reverse input order
            future = time.time() + 3600
            os.utime(a, (future, future))
            os.utime(b, (future, future))

            d_tar2 = create_reproducible_tar([("a.txt", a), ("b.txt", b)], tar2)
            d_zip2 = create_reproducible_zip([("a.txt", a), ("b.txt", b)], zip2)

            self.assertEqual(d_tar1, d_tar2)
            self.assertEqual(d_zip1, d_zip2)

            # Build and execute a reproducible .pyz zipapp
            mod_file = root / "greet.py"
            mod_file.write_text("def run():\n    print('zipapp-ok')\n    return 0\n", encoding="utf-8")
            pyz = root / "app.pyz"
            build_reproducible_zipapp([("greet.py", mod_file)], pyz, entry_point="greet:run")
            proc = subprocess.run([sys.executable, str(pyz)], capture_output=True, text=True, check=True)
            self.assertEqual(proc.stdout.strip(), "zipapp-ok")

    def test_cli_html_report_and_pack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "strata.root").write_text("", encoding="utf-8")
            (ws / "BUILD.strata").write_text(
                'target "art" {\n  outs = ["data.txt"],\n  cmd = ["python", "-c", "open(\'data.txt\',\'w\').write(\'payload\')"],\n}\n',
                encoding="utf-8",
            )
            report = ws / "report.html"
            archive = ws / "bundle.zip"

            rc_build = cli_main(["-C", str(ws), "build", "--html-report", str(report), "-q"])
            self.assertEqual(rc_build, 0)
            html_txt = report.read_text(encoding="utf-8")
            self.assertIn("Strata Deterministic Build Report", html_txt)
            self.assertIn("<svg", html_txt)
            self.assertIn("//:art", html_txt)

            rc_pack = cli_main(["-C", str(ws), "pack", "--format", "zip", "-o", str(archive)])
            self.assertEqual(rc_pack, 0)
            self.assertTrue(archive.is_file())

    def test_chunk_manifest_rejects_invalid_layout(self) -> None:
        from strata.cas.chunker import ChunkEntry, ChunkManifest
        from strata.cas.digest import hash_bytes

        first = hash_bytes(b"abc")
        whole = hash_bytes(b"abcdef")
        manifest_digest = hash_bytes(b"manifest")

        with self.assertRaises(ValueError):
            ChunkManifest(
                manifest_digest=manifest_digest,
                whole_digest=whole,
                total_size=6,
                chunks=(ChunkEntry(offset=1, size=3, digest=first),
                        ChunkEntry(offset=4, size=3, digest=first)),
            )

        with self.assertRaises(ValueError):
            ChunkManifest(
                manifest_digest=manifest_digest,
                whole_digest=whole,
                total_size=6,
                chunks=(ChunkEntry(offset=0, size=3, digest=first),),
            )


if __name__ == "__main__":
    unittest.main()

