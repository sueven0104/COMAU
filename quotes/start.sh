#!/usr/bin/env bash
# ============================================================
#  AI 报价查询系统 - 一键启动（macOS / Linux）
#  用法：./start.sh [端口]      默认 8000
#  流程：校验 .env / 数据库 / 依赖 -> 清理旧实例 -> 启动服务 -> 打开浏览器
#  停止服务：Ctrl+C（或关闭终端窗口）
# ============================================================
set -euo pipefail
cd "$(dirname "$0")"
PORT="${1:-8000}"
URL="http://127.0.0.1:$PORT"

fail() { printf '[X] %b\n' "$1"; exit 1; }

# 优先用项目虚拟环境；没有则退回 PATH 里的 python3
if [ -x .venv/bin/python ]; then
    PY=.venv/bin/python
    PIP_HINT=".venv/bin/pip install -e ."
else
    PY=python3
    PIP_HINT="python3 -m venv .venv && .venv/bin/pip install -e ."
fi

# --- 1. 配置文件 ---
[ -f .env ] || fail "未找到 .env 文件！请参照 .env.example 填写 API Key 后重试。"

# --- 2. 数据库 ---
[ -f data/quotes.db ] || fail "未找到 data/quotes.db！请先运行建库管道：\n    $PY -m app.ingestion.pipeline"

# --- 3. Python 依赖 ---
"$PY" -c "import fastapi, uvicorn, openai" >/dev/null 2>&1 \
    || fail "缺少依赖！请先在 quotes/ 目录执行：\n    $PIP_HINT\n    国内网络可加 -i https://mirrors.ustc.edu.cn/pypi/simple"

# --- 4. .env 指向本机模型服务而它没在跑时，提前提醒（对话查询会失败）---
QUERY_URL=$(grep -E '^QUOTES_QUERY_BASE_URL=' .env | head -n 1 | cut -d= -f2- | tr -d "\"' \r" || true)
case "$QUERY_URL" in
    http://localhost*|http://127.0.0.1*)
        curl -sf --max-time 2 "$QUERY_URL/models" >/dev/null 2>&1 \
            || echo "[!] 本地模型服务 $QUERY_URL 未响应，请先启动它（如 ollama serve），否则对话查询会失败"
        ;;
esac

# --- 5. 清理占用端口的旧实例（上次未关闭的窗口等）；非本服务的进程不碰 ---
killed=0
for pid in $(lsof -ti "tcp:$PORT" -sTCP:LISTEN 2>/dev/null || true); do
    if ps -o command= -p "$pid" | grep -q "uvicorn\|app.web.server"; then
        echo "[!] 端口 $PORT 被旧实例占用（PID $pid），自动结束它..."
        kill "$pid"
        killed=1
    else
        fail "端口 $PORT 被其他程序占用（PID $pid: $(ps -o command= -p "$pid" | cut -c1-60)），请先释放该端口。"
    fi
done
[ "$killed" = 1 ] && sleep 1

# --- 6. 服务就绪后打开浏览器 ---
echo "[*] 启动服务中，浏览器将自动打开 $URL ..."
(
    ready=0
    for _ in $(seq 1 30); do
        if curl -sf --max-time 1 "$URL/" >/dev/null 2>&1; then ready=1; break; fi
        sleep 0.5
    done
    [ "$ready" = 1 ] || exit 0
    if command -v open >/dev/null 2>&1; then open "$URL"; else xdg-open "$URL" >/dev/null 2>&1 || true; fi
) &

# --- 7. 前台启动服务 ---
trap 'echo; echo "[*] 服务已停止。"; exit 0' INT
"$PY" -m uvicorn app.web.server:app --host 127.0.0.1 --port "$PORT" && rc=0 || rc=$?
if [ "$rc" != 0 ]; then
    echo
    echo "[!] 服务已退出（退出码 $rc）。被新实例替换时可忽略；否则请检查上方日志。"
fi
echo "[*] 服务已停止。"
