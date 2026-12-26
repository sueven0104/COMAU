#!/bin/zsh

fail() {
    print -u2 -- "$1"
    if [[ -t 0 && -z ${QUOTEINTEL_NO_BROWSER:-} ]]; then
        read -r "?按回车键退出…"
    fi
    exit 1
}

cd -- "${0:A:h}/quotes" || fail "找不到 quotes 目录，请将启动脚本放在 COMAU 项目根目录。"
[[ -x .venv/bin/python ]] || fail "找不到 quotes/.venv/bin/python，请按 README.md 的「第一次安装」配置运行环境。"

print "正在启动 QuoteIntel 路演版（模拟数据）…"
print "请保留首次启动的终端窗口。演示结束后在该窗口按 Control+C 停止服务。"
trap 'exit 0' INT
.venv/bin/python -m app.launcher demo || fail "路演版启动或运行失败，请查看上方提示。"
