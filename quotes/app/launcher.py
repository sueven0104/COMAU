"""Windows 与 macOS 共用入口。模式只在本进程内设置，重复启动只打开对应标签页。"""
import argparse
import http.client
import json
import os
import socket
import sys
import threading
import time
import webbrowser

from . import demo

HOST = "127.0.0.1"
PORTS = {"production": 8000, "demo": 8001}


def running_mode(port):
    client = http.client.HTTPConnection(HOST, port, timeout=1)
    try:
        client.request("GET", "/api/environment")
        response = client.getresponse()
        if response.status == 200:
            info = json.loads(response.read(4096))
            if isinstance(info, dict) and info.get("app") == "QuoteIntel":
                return info.get("mode")
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        client.close()
    return None


def occupied(port):
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex((HOST, port)) == 0


def open_when_ready(mode):
    port = PORTS[mode]
    for _ in range(60):
        if running_mode(port) == mode:
            url = f"http://{HOST}:{port}/"
            print(f"QuoteIntel {mode}  {url}", flush=True)
            if not os.environ.get("QUOTEINTEL_NO_BROWSER"):
                webbrowser.open(url)
            return
        time.sleep(.2)
    print("未能确认服务已启动，请查看上方提示。")


def launch(mode):
    port = PORTS.get(mode, PORTS["demo"])
    if occupied(port):
        if mode != "reset" and running_mode(port) == mode:
            open_when_ready(mode)
            return
        raise RuntimeError(f"端口 {port} 已被占用，请先关闭对应服务窗口。")
    if mode == "reset":
        print("正在本地生成模拟数据，请稍候…", flush=True)
        bundle = demo.rebuild()
        print(f"路演数据已就绪。模拟清单位于 {bundle.base / 'inquiry'}")
        return

    os.environ["QUOTEINTEL_WEB_MODE"] = mode
    if mode == "demo" and not demo.HOME.exists():
        print("首次运行，正在本地准备独立模拟库…", flush=True)
        demo.rebuild()
    from .web import server
    if server.MODE != mode or bool(server.DEMO) != (mode == "demo"):
        raise RuntimeError("服务模式不一致，已停止启动")
    if not server.CFG["db_path_abs"].is_file():
        raise FileNotFoundError("当前模式数据库不存在")
    if not server.CFG["api_key"]:
        raise RuntimeError("请先在 quotes/.env 中配置 QUOTES_API_KEY")
    import uvicorn
    threading.Thread(target=open_when_ready, args=(mode,), daemon=True).start()
    uvicorn.run(server.app, host=HOST, port=port, log_level="warning")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=(*PORTS, "reset"))
    args = parser.parse_args()
    try:
        launch(args.mode)
    except Exception as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        if args.mode == "demo":
            print("如果路演数据缺失或不完整，请先关闭路演窗口，双击「重置路演数据」。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
