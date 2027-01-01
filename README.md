# Macdock自定义分隔符组件

给 macOS Dock 加自定义分隔线的本地小工具：Python 本地服务 + 网页界面，通过修改 `com.apple.dock` 的 `persistent-apps` 添加分隔线，支持多条分隔线、样式调整、拖拽排序、复制和删除。

## 环境

- macOS 13 或更高版本（CI 覆盖 macOS 15 arm64 / Intel 与 macOS 26 arm64）
- Xcode Command Line Tools：`xcode-select --install`（需要 `swiftc`）
- Python 3（系统自带 `/usr/bin/python3` 即可，不需要 Pillow 等第三方包）

## 安装

```bash
git clone https://github.com/PepinoLatte/Macdock-custom-separator.git
cd Macdock自定义分隔符组件
./install.sh
```

`install.sh` 会在当前目录生成 `Dock分隔符工坊.app` 和 `停止工坊.app`。第一次修改样式时会编译两个很小的 Swift 辅助程序（占位 app 和设置 Finder 自定义图标）。

## 使用

1. 双击 `Dock分隔符工坊.app`，自动启动本地服务并打开 <http://127.0.0.1:8765/>。
2. 在网页里选中分隔符调整样式，点「应用到 Dock」，Dock 会重启一次。
3. 右侧布局列表可拖拽排序、新建、复制、删除分隔符，改完同样点「应用到 Dock」。
4. 停止服务：双击 `停止工坊.app`，或点网页右上角「停止服务」。停止服务、关闭网页都不会移除 Dock 里已经生效的分隔线。

可调参数：顶部/底部颜色、线宽、高度、圆角、光晕、不透明度、间距（每侧额外 0–2 格，0.5 格步进）。
内置预设：橙红、系统原生、日落金、冰蓝、极光青、玫瑰粉、象牙白。

## 已知限制

- 分隔线本体是一个占位 `.app` 的 Finder 自定义图标，不是系统原生分隔符。Dock 开启图标悬停放大时，自定义分隔线会跟着放大，系统自带分隔线不会；macOS 没有单项关闭放大的开关。
- 应用区和文件夹/废纸篓之间的系统分隔线由 Dock 自身绘制，无法改样式或替换；只能把自定义线做成接近它的样子。
- 自定义分隔线最小占一个图标槽位，不能比默认更窄；间距滑杆只能在两侧额外加原生空白占位。
- 应用会修改 `~/Library/Preferences/com.apple.dock.plist`，每次应用前自动备份到 `backups/`（保留最近 25 份）。
- 服务只监听 `127.0.0.1:8765`，面向本机单用户使用。

## 目录

- `server.py`：后端服务，读写 Dock 配置、生成图标与占位 app、备份与恢复
- `ui.html`：网页界面
- `scripts/build_apps.py`：生成启动/停止 app
- `assets/`：Swift 辅助程序源码
- `tests/`：单元测试
- `.github/workflows/ci.yml`：macOS CI

## 卸载

在网页里删除分隔符并应用（或把 Dock 里的分隔符拖出去），双击 `停止工坊.app`，然后删除项目目录即可。需要恢复原始 Dock 时使用 `backups/` 里的备份。
