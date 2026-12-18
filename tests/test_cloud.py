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

    def do_GET(self):
        self.server.calls.append((self.path, self.headers, None))
        status = 200
        if self.headers.get("Authorization") == "Bearer invalid":
            status, reply = 401, {"error": KEY}
        elif self.headers.get("x-goog-api-key"):
            if "pageToken=" in self.path:
                reply = {"models": [{"name": "models/second-image"}]}
            else:
                reply = {"models": [{"name": "models/first-image"},
                                    {"name": "models/embed", "supportedGenerationMethods": ["embedContent"]}],
                         "nextPageToken": "second+page"}
        elif self.path == "/router/models":
            reply = {"data": [{"id": "llm", "architecture": {"output_modalities": ["text"]}},
                              {"id": "vendor/art", "architecture": {"output_modalities": ["image"]}}]}
        elif self.path == "/v1/models":
            reply = {"data": [{"id": "custom"}, {"id": "gpt-image-1"}, {"id": "custom"}]}
        else:
            status, reply = 404, {}
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(reply).encode())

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

    def test_catalog_auth_paging_and_filter(self):
        self.assertEqual(cloud.list_models(self.profile), ["gpt-image-1", "custom"])
        self.assertEqual(self.server.calls[-1][1]["Authorization"], "Bearer " + KEY)
        router = Profile("openrouter", self.url.removesuffix("v1") + "router", "x", KEY)
        self.assertEqual(cloud.list_models(router), ["vendor/art"])
        gemini = Profile("gemini", self.url, "x", KEY)
        self.assertEqual(cloud.list_models(gemini), ["first-image", "second-image"])
        path, headers, _ = self.server.calls[-1]
        self.assertIn("pageToken=second%2Bpage", path)
        self.assertNotIn("Authorization", headers)
        self.assertEqual(headers["x-goog-api-key"], KEY)
        self.assertTrue(all(body is None and KEY not in url for url, _, body in self.server.calls))
        with self.assertRaisesRegex(ImageError, "401") as error:
            cloud.list_models(Profile("openai", self.url, "x", "invalid"))
        self.assertNotIn(KEY, str(error.exception))
        self.assertEqual(settings.current(), self.profile)

    def test_picker_before_save_and_after_provider_change(self):
        import tkinter as tk
        import time
        from desktop import Studio
        from im import mcp_config

        settings.forget("openai")
        root = tk.Tk()
        root.withdraw()
        app = Studio(root, mcp_config())
        self.addCleanup(app.close)

        def finish_lookup():
            limit = time.monotonic() + 5
            while app.fetch_button.instate(["disabled"]) and time.monotonic() < limit:
                root.update()
                time.sleep(0.01)
            self.assertFalse(app.fetch_button.instate(["disabled"]))

        app.url.set(self.url)
        app.key.set(KEY)
        app.model.set("")
        app.fetch_button.invoke()
        finish_lookup()
        self.assertFalse(settings.status()["configured"])
        self.assertEqual(app.model_box["values"], ("gpt-image-1", "custom"))
        app.model.set("ImAgE")
        self.assertEqual(app.model_box["values"], ("gpt-image-1",))
        app.model_box.current(0)
        app.save()
        self.assertEqual(settings.current().model, "gpt-image-1")
        self.assertEqual(app.key.get(), "")
        app.fetch_button.invoke()
        app.vendor.current(1)
        app.load_form()
        finish_lookup()
        self.assertEqual(len(self.server.calls), 2)
        self.assertFalse(app.model_box["values"])
        self.assertEqual(app.model.get(), settings.PROVIDERS["gemini"].model)

    def test_image_download(self):
        for url in ("file:///C:/bad", "https://127.0.0.1/a", "http://example.org/"):
            with self.assertRaises(ImageError):
                cloud._download(url, 30)
        with self.assertRaises(ImageError):
            cloud._save(b"not an image")
        response = httpx.Response(200, content=PNG)
        from contextlib import nullcontext
        with patch("cloud.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]), \
             patch("cloud.httpx.Client.stream", return_value=nullcontext(response)) as send:
            self.assertEqual(cloud._extract({"data": [{"url": "https://example.org/x"}]}, self.profile), PNG)
            self.assertEqual(send.call_args.kwargs["headers"], {"Host": "example.org"})
            self.assertEqual(send.call_args.kwargs["extensions"]["sni_hostname"], "example.org")
            self.assertEqual(send.call_args.args[1].host, "8.8.8.8")

    def test_proxy_download_and_redirect(self):
        profile = Profile("openai", "https://api.example.org/v1", "test-image", KEY)
        hosts = {"api.example.org": "198.18.0.3", "cdn.example.org": "198.19.1.5"}

        def resolve(host, *args, **kwargs):
            return [(0, 0, 0, "", (hosts[host], 443))]

        def serve(request):
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("cookie", request.headers)
            host = request.headers["host"]
            self.assertEqual(request.extensions["sni_hostname"], host)
            self.assertEqual(request.url.host, hosts[host])
            if host == "api.example.org":
                return httpx.Response(302, headers={"Location": "https://cdn.example.org/img?sig=a%2Bb",
                                                    "Set-Cookie": "test=1; Domain=example.org"})
            self.assertEqual(request.url.query, b"sig=a%2Bb")
            return httpx.Response(200, content=PNG)

        client = httpx.Client
        with patch("cloud.socket.getaddrinfo", side_effect=resolve), \
             patch("cloud.httpx.Client", side_effect=lambda **kw: client(transport=httpx.MockTransport(serve), **kw)):
            doc = {"data": [{"url": "  /images/123  "}]}
            self.assertEqual(cloud._extract(doc, profile), PNG)
            hosts["cdn.example.org"] = "192.168.1.2"
            with self.assertRaisesRegex(ImageError, "内网"):
                cloud._extract(doc, profile)

    def test_reserved_network_and_bad_dns(self):
        profile = Profile("openai", "https://api.example.org/v1", "test-image", KEY)
        fake = [(0, 0, 0, "", ("198.18.0.8", 443))]
        normal = [(0, 0, 0, "", ("8.8.8.8", 443))]
        with patch("cloud.httpx.Client.stream") as send:
            with patch("cloud.socket.getaddrinfo", return_value=fake):
                for host in ("198.18.0.8", "localhost", "server.local", "127.0.0.1"):
                    with self.assertRaises(ImageError):
                        cloud._download("https://" + host + "/x", 30, profile.url)
            with patch("cloud.socket.getaddrinfo", side_effect=[fake, normal]):
                with self.assertRaisesRegex(ImageError, "映射网段"):
                    cloud._download("https://cdn.example.org/img", 30, profile.url)
            with patch("cloud.socket.getaddrinfo", side_effect=OSError):
                with self.assertRaisesRegex(ImageError, "解析失败") as error:
                    cloud._download("https://cdn.example.org/x?sig=private", 30, profile.url)
                self.assertNotIn("private", str(error.exception))
            send.assert_not_called()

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
