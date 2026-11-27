# Desktop Toolbox

基于 pywebview 和 Desktop UI Kit 的 Windows 桌面工具箱。首版提供本地 AI 文本翻译，支持腾讯 Hy-MT2 模型卡列出的 38 个语言及变体选项。原文和译文仅在本机内存中处理。

## 启动

运行环境为 Windows x64、Python 3.12、uv 和 Microsoft Edge WebView2 Runtime。安装 uv 后，在仓库中双击 `start.cmd`，也可在 PowerShell 运行以下命令。uv 按 `.python-version` 选择 Python、根据 `uv.lock` 安装依赖，并使用预编译的 llama.cpp CPU 运行库。

```powershell
uv run --locked python -m desktop_toolbox
```

在侧栏底部打开「设置」可选择跟随系统、浅色或深色主题。默认跟随 Windows，手动选择会在下次启动时恢复。

## 翻译

1. 首次使用时，在「本地模型」一栏点击「下载模型」。应用从腾讯的官方 Hugging Face 仓库下载约 1.47 GB 的 GGUF 文件，显示进度并校验 SHA-256。中断或暂停后可继续下载。
2. 模型显示「已就绪」后，输入原文、选择目标语言，点击「翻译」或按 `Ctrl + Enter`。原文语言默认由模型判断，也可手动指定。
3. 译文会随生成进度显示，可以停止生成或在完成后复制。手动指定原文语言后，可使用双栏之间的按钮交换语言，并将译文用作下一次的原文。

模型和运行依赖就绪后可断网使用。每次最多输入 6000 个字符，分词后还需满足 8192 token 上下文和 4096 token 输出预算。较长文本可按段翻译。

## 模型文件

使用 `Hy-MT2-1.8B-Q6_K.gguf`，官方修订为 `a0c709d9fac510f2c807aa3af52872340dc37a4a`。文件大小为 1,474,785,120 字节，SHA-256 为 `d98fe604dec1f28f58f80d7d560f7177e584d3b8e5835862687660e5ff97cb40`。模型遵循 Apache-2.0 许可。[腾讯官方模型与许可](https://huggingface.co/tencent/Hy-MT2-1.8B-GGUF/tree/a0c709d9fac510f2c807aa3af52872340dc37a4a)

模型保存在 `%LOCALAPPDATA%\desktop-toolbox\models\`。已有同一文件时，放入此目录并启动应用即可校验使用。

## 更新界面组件

侧栏从 `desktop_toolbox/ui/index.html` 的 `main.content` 读取工具列表。添加工具时，参照翻译页新增一个带唯一 ID 的 `section.ds-page`，用 `h1` 指定导航名称，用 `data-tool-icon` 指定图标。为标题设置 `tabindex="-1"`，切换工具时键盘焦点会移到标题。各工具可独立加载自己的交互脚本。

项目随附相邻 `desktop-ui-kit` 仓库生成的样式、下拉框、侧栏和工具提示组件，来源版本为 `ec4ecfdaeb3a8721dd69c524ac1a31107fbeb38d`。更新组件库后，在本项目根目录执行以下命令即可同步。

```powershell
npm --prefix ..\desktop-ui-kit run build
Copy-Item ..\desktop-ui-kit\dist\ui.css, ..\desktop-ui-kit\dist\select.browser.js, ..\desktop-ui-kit\dist\sidebar.browser.js, ..\desktop-ui-kit\dist\tooltip.browser.js desktop_toolbox\ui\vendor\
```
