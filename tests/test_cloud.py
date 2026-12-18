"""No internet or real account needed: exercise the adapters and agent protocols."""
import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

import cloud
import settings
from settings import ImageError, Profile

KEY = "TEST-FIXTURE-ONLY"
buf = BytesIO()
Image.new("RGB", (12, 7), "blue").save(buf, "PNG")
PNG = buf.getvalue()
B64 = base64.b64encode(PNG).decode("ascii")


class ProviderStub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers, body))
        status = 200
        if self.path.endswith(":generateContent"):
            reply = {"candidates": [{"content": {"parts": [
                {"text": "caption"}, {"inlineData": {"data": B64}}]}}]}
        elif self.path.endswith("/chat/completions"):
            item = {"image_url": {"url": "data:image/png;base64," + B64}}
            reply = {"choices": [{"message": {"images": [item]}}]}
        elif body["prompt"] == "bad-key":
            status, reply = 401, {"error": KEY}
        else:
            reply = {"data": [{"b64_json": B64}]}
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(reply).encode())


class TestIM(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ProviderStub)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.object(settings, "CONFIG", root / "IM-Cloud" / "profiles.dat"))
        self.enterContext(patch.object(settings, "OUTPUT", root / "outputs"))
        self.enterContext(patch.dict(os.environ, {"NO_PROXY": "127.0.0.1"}))
        self.server.calls = []
        self.work = root
        self.profile = Profile("openai", self.url, "test-image", KEY)
        settings.save(self.profile)

    def test_store_and_key_binding(self):
        self.assertNotIn(KEY.encode(), settings.CONFIG.read_bytes())
        self.assertNotIn(KEY, str(settings.status()))
        self.assertNotIn(KEY, repr(settings.current()))
        settings.save(Profile("openai", self.url, "second", ""))
        self.assertEqual(settings.current().key, KEY)
        with self.assertRaises(ImageError):
            settings.save(Profile("openai", "https://example.org/v1", "third", ""))
        self.assertEqual(settings.current().model, "second")
        settings.forget("openai")
        self.assertFalse(settings.status()["configured"])
        with self.assertRaises(ImageError):
            cloud.generate("sample")
        self.assertFalse(self.server.calls)

    def test_provider_switching(self):
        settings.save(Profile("gemini", self.url, "models/demo", KEY))
        a = cloud.generate("云海", "16:9")
        path, headers, body = self.server.calls[-1]
        self.assertEqual(path, "/v1/models/demo:generateContent")
        self.assertEqual(headers["x-goog-api-key"], KEY)
        self.assertEqual(body["generationConfig"]["imageConfig"]["aspectRatio"], "16:9")
        settings.save(Profile("openrouter", self.url, "google/demo", KEY))
        b = cloud.generate("森林")
        path, headers, body = self.server.calls[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.assertEqual(body["messages"][0]["content"], "森林")
        self.assertNotEqual(a["path"], b["path"])
        for result in (a, b):
            self.assertEqual(Path(result["path"]).read_bytes(), PNG)
            self.assertEqual((result["width"], result["height"]), (12, 7))

    def test_failure_no_leak_or_retry(self):
        with self.assertRaises(ImageError):
            cloud.generate("  ")
        with self.assertRaises(ImageError):
            cloud.generate("x", "4:3")
        self.assertFalse(self.server.calls)
        with self.assertRaisesRegex(ImageError, "401") as error:
            cloud.generate("bad-key")
        self.assertNotIn(KEY, str(error.exception))
        self.assertEqual(len(self.server.calls), 1)
        self.assertFalse(settings.OUTPUT.exists())

    def test_image_download(self):
        for url in ("file:///C:/bad", "https://127.0.0.1/a", "http://example.org/"):
            with self.assertRaises(ImageError):
                cloud._download(url, 30)
        with self.assertRaises(ImageError):
            cloud._save(b"not an image")
        response = httpx.Response(200, content=PNG)
        from contextlib import nullcontext
        with patch("cloud.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]), \
             patch("cloud.httpx.stream", return_value=nullcontext(response)) as send:
            self.assertEqual(cloud._extract({"data": [{"url": "https://example.org/x"}]}, self.profile), PNG)
            self.assertNotIn("headers", send.call_args.kwargs)
            self.assertFalse(send.call_args.kwargs["follow_redirects"])

    def test_cli_and_mcp(self):
        # Copy sources so subprocesses write only into this test's temp directory.
        for source in ("im.py", "settings.py", "cloud.py"):
            shutil.copy(settings.ROOT / source, self.work)
        env = {"LOCALAPPDATA": str(self.work), "NO_PROXY": "127.0.0.1"}
        script = str(self.work / "im.py")
        run = subprocess.run([sys.executable, script, "generate", "--prompt", "蓝色花瓶"],
                             env={**os.environ, **env}, capture_output=True, timeout=30, check=True)
        self.assertNotIn(KEY.encode(), run.stdout + run.stderr)
        output = json.loads(run.stdout)
        self.assertEqual(Path(output["path"]).read_bytes(), PNG)
        self.assertEqual(self.server.calls[0][2]["prompt"], "蓝色花瓶")

        async def client():
            args = StdioServerParameters(command=sys.executable, args=[script, "mcp"], env=env)
            async with stdio_client(args) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                self.assertEqual({t.name for t in tools}, {"image_status", "generate_image"})
                status = await session.call_tool("image_status", {})
                self.assertTrue(status.structuredContent["configured"])
                self.assertNotIn(KEY, str(status))
                result = await session.call_tool("generate_image", {"prompt": "海边", "size": "1536x1024"})
                self.assertFalse(result.isError, result)
                self.assertEqual(Path(result.structuredContent["path"]).read_bytes(), PNG)
                error = await session.call_tool("generate_image", {"prompt": "bad-key"})
                self.assertTrue(error.isError)
                self.assertNotIn(KEY, str(error))

        asyncio.run(asyncio.wait_for(client(), timeout=40))
        self.assertEqual(len(self.server.calls), 3)
        self.assertEqual(self.server.calls[1][0], "/v1/images/generations")
        self.assertEqual(self.server.calls[1][2]["size"], "1536x1024")
