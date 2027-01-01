#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "需要 Python 3（安装 Xcode Command Line Tools 后会自带 /usr/bin/python3）" >&2
    exit 1
fi

if ! command -v swiftc >/dev/null 2>&1; then
    echo "需要 Xcode Command Line Tools，请先运行：xcode-select --install" >&2
    exit 1
fi

python3 scripts/build_apps.py
echo "完成：双击 Dock分隔符工坊.app 启动，停止用 停止工坊.app 或网页右上角「停止服务」。"
