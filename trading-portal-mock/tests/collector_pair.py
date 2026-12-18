"""Run with the collector's Python environment. Only used for the optional pair test."""

import argparse
import asyncio
from datetime import date, timedelta
from pathlib import Path
import tempfile
from urllib.parse import urlparse

from openpyxl import load_workbook
from playwright.async_api import async_playwright
import yaml


async def check(args):
    import sys

    sys.path.insert(0, str(args.spider.resolve() / "tools"))
    sys.path.insert(0, str(args.spider.resolve() / "src"))
    from workflow_runner import WorkflowRunner

    workflows = Path(__file__).resolve().parents[1] / "workflows"
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=args.channel, headless=True)
        context = await browser.new_context(
            accept_downloads=True, viewport={"width": 1440, "height": 900}
        )
        page = await context.new_page()

        # The harness only connects to the local fixture.
        async def local_only(route):
            if urlparse(route.request.url).hostname in {"127.0.0.1", "localhost"}:
                await route.continue_()
            else:
                await route.abort()

        await context.route("http**/*", local_only)
        state = await (await context.request.get(args.url + "/api/state")).json()
        key = state["config"]["key"]
        if not state["network"]["ready"] or not key:
            raise RuntimeError("测试专网或模拟钥匙尚未就绪")
        try:
            for name in ("login", "public", "private"):
                cfg = yaml.safe_load((workflows / (name + ".yml")).read_text())
                cfg["steps"][0]["url"] = cfg["steps"][0]["url"].replace(
                    "http://127.0.0.1:18765", args.url
                )
                folder = args.output / name
                runner = WorkflowRunner(cfg, download_dir=str(folder), headless=True)
                events = []
                await runner.run(
                    events.append, browser=browser, context=context, pages=[page]
                )
                if runner.failed or not any(
                    e["event"] == "workflow_done" for e in events
                ):
                    raise RuntimeError(runner.failure_reason or name + " 未完成")
                if name == "login":
                    continue
                day = (date.today() - timedelta(days=1)).isoformat()
                owner = "common" if name == "public" else key
                matches = list(folder.rglob(name + "-" + owner + "-" + day + ".xlsx"))
                assert len(matches) == 1, (name, matches)
                book = load_workbook(matches[0], read_only=True)
                try:
                    rows = list(book.active.values)[1:]
                    assert len(rows) == 6
                    assert all(
                        row[:2] == ("公有" if name == "public" else key, day)
                        for row in rows
                    )
                finally:
                    book.close()
                print(name, matches[0])
                if args.upload_url:
                    from spider_gd.gateway.workshop_uploader import upload_file_to_cloud

                    delivery = await upload_file_to_cloud(
                        args.upload_url,
                        "",
                        matches[0],
                        relative_path="/demo/" + owner,
                        verify_remote_url=True,
                        retry_attempts=1,
                    )
                    if not delivery.ok:
                        raise RuntimeError(delivery.message)
                    remote = await context.request.get(delivery.remote_url)
                    assert remote.ok and await remote.body() == matches[0].read_bytes()
                    print("已核对上传回执与文件内容", delivery.remote_url)
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--spider", type=Path, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:18765")
    parser.add_argument(
        "--channel", default=None, help="可指定 chrome 使用已安装的 Google Chrome"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--upload-url", help="可选的本机上传替身，启用时回读并核对演练文件"
    )
    args = parser.parse_args()
    if any(
        urlparse(url).hostname not in {"127.0.0.1", "localhost"}
        for url in (args.url, args.upload_url)
        if url
    ):
        parser.error("仅支持本机测试地址")
    args.url = args.url.rstrip("/")
    if args.output is None:
        args.output = Path(tempfile.mkdtemp(prefix="portal-pair-"))
    asyncio.run(check(args))
