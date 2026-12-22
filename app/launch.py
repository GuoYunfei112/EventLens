"""Local EventLens launcher. Network access is limited to the local server."""

import argparse
import hashlib
import http.client
import os
import socket
from pathlib import Path
import sys
import webbrowser

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"


def fingerprint():
    """Recognize this build and its data without sharing local paths or settings."""
    files = [
        ROOT / "group_finance.duckdb",
        ROOT / "data/index_daily.csv",
        ROOT / "data/system_events.csv",
    ]
    for pattern in (
        "*.py",
        "agents/*.py",
        "studio/*.*",
        "results/**/*.csv",
        "examples/*.csv",
        "requirements-web.txt",
        "assets/*.*",
    ):
        files.extend(sorted(ROOT.glob(pattern)))
    result = hashlib.sha256()
    for path in files:
        if path.is_file():
            result.update(path.relative_to(ROOT).as_posix().encode())
            result.update(hashlib.sha256(path.read_bytes()).digest())
    return "EventLens-" + result.hexdigest()[:20]


def existing_site(port, expected):
    """Return None for a free port, True for our site, False for a conflict."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((HOST, port))
        return None
    except OSError:
        pass
    connection = http.client.HTTPConnection(HOST, port, timeout=1.5)
    try:
        connection.connect()
        connection.request("GET", "/api/site-id")
        response = connection.getresponse()
        return response.status == 200 and response.read(128) == expected.encode()
    except ConnectionRefusedError:
        return None
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def open_site(port, options):
    url = f"http://{HOST}:{port}/" + ("classic/" if options.classic else "")
    print("本地网址  " + url, flush=True)
    if not options.no_browser:
        try:
            if webbrowser.open(url):
                return
        except (webbrowser.Error, OSError):
            pass
        print("浏览器未自动打开，请复制上面的网址。")


def main():
    parser = argparse.ArgumentParser(description="EventLens 本地研究工作台")
    parser.add_argument("--classic", action="store_true", help="打开原版 Dash")
    parser.add_argument("--no-browser", action="store_true", help="只显示网址")
    parser.add_argument("--check", action="store_true", help="离线检查演示环境，不启动网站")
    parser.add_argument("--port", type=int, default=8220, help="首选端口，0 表示自动分配")
    options = parser.parse_args()
    if not 0 <= options.port <= 65535:
        parser.error("端口应在 0 到 65535 之间。")
    os.chdir(ROOT)
    if sys.version_info < (3, 10):
        print("当前 Python 版本过旧。请按启动说明.txt 准备 Python 3.12 和网页依赖。")
        return 1
    port = options.port
    if not options.check and port:
        expected = fingerprint()
        for port in [8220, 8221] if port == 8220 else [port]:
            same = existing_site(port, expected)
            if same is None:
                break
            if same:
                print("本机已启动相同版本，直接使用现有网站。")
                open_site(port, options)
                return 0
            print(f"{port} 已被占用，将自动换一个端口。")
        else:
            port = 0

    print("正在检查本地演示环境…", flush=True)
    try:
        from app_dash import app
        from preflight import run_checks
        from werkzeug.serving import make_server
    except (ImportError, OSError) as exc:
        print(f"无法加载组件（{getattr(exc, 'name', None) or type(exc).__name__}）。")
        print("请先完整解压，在 Python 3.12 环境中执行 python -m pip install -r requirements-web.txt")
        return 1
    outcome = run_checks(app.server)
    for check in outcome["checks"]:
        print(
            "通过" if check["ok"] else "待处理",
            "·",
            check["name"],
            "·",
            check["detail"],
        )
    if options.check:
        return 0 if outcome["ok"] else 1
    if not outcome["ok"]:
        print("部分演示检查未通过，请按提示修复后再进行正式展示。")
        if not all((ROOT / f).is_file() for f in ("data/index_daily.csv", "studio/index.html")):
            return 1

    try:
        server = make_server(HOST, port, app.server, threaded=True)
    except (SystemExit, OSError):
        # A second application can take the port during start-up.
        if port and existing_site(port, expected):
            open_site(port, options)
            return 0
        server = make_server(HOST, 0, app.server, threaded=True)
    with server:
        print("展示期间请保留此窗口。按 Ctrl+C 停止本次服务。")
        open_site(server.server_port, options)
        server.serve_forever()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception as error:
        print(f"启动失败（{type(error).__name__}）。请确认已完整解压并按启动说明.txt 配置环境。")
        sys.exit(1)
