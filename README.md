# Desktop Toolbox

Desktop Toolbox 基于 pywebview 和 Desktop UI Kit 构建，提供本地 AI 翻译和语音转文字。翻译使用腾讯 Hy-MT2，支持其模型卡列出的 38 个语言及变体选项。语音转文字使用 pywhispercpp 在本机 CPU 上运行多语言 Whisper 模型。

## 启动

当前启动配置适用于 Windows x64，需要 Python 3.12、uv 和 Microsoft Edge WebView2 Runtime。安装 uv 后，在仓库中双击 `start.cmd`，也可在 PowerShell 运行以下命令。uv 按 `.python-version` 选择 Python，根据 `uv.lock` 安装依赖和预编译运行库。

```powershell
uv run --locked python -m desktop_toolbox
```

在侧栏底部打开「设置」可选择跟随系统、浅色或深色主题。默认跟随系统主题，手动选择会在下次启动时恢复。

## 翻译

1. 首次使用时，在「本地模型」一栏点击「下载模型」。应用从腾讯的官方 Hugging Face 仓库下载约 1.47 GB 的 GGUF 文件，显示进度并校验 SHA-256。中断或暂停后可继续下载。
2. 模型显示「已就绪」后，输入原文、选择目标语言，点击「翻译」或按 `Ctrl + Enter`。原文语言默认由模型判断，也可手动指定。
3. 译文会随生成进度显示，可以停止生成或在完成后复制。手动指定原文语言后，可使用双栏之间的按钮交换语言，并将译文用作下一次的原文。

模型和运行依赖就绪后可断网使用。每次最多输入 6000 个字符，分词后还需满足 8192 token 上下文和 4096 token 输出预算。较长文本可按段翻译。

## 语音转文字

1. 打开侧栏的「语音转文字」，首次使用时点击「下载模型」。多语言 Whisper small Q5_1 约 190 MB，支持暂停、续传和 SHA-256 校验。
2. 语音语言默认自动识别，也可手动指定。点击「选择文件转写」导入 WAV、MP3、M4A、FLAC 等音频，或带音轨的 MP4、MKV 等视频。PyAV 随依赖安装，会解码并转换成 16 kHz 单声道音频。
3. 点击「开始录音」使用 Windows 默认输入设备，点击「结束录音并转写」提交本次录音。录音期间可取消。若打开设备失败，请检查 Windows 的输入设备和桌面应用麦克风权限。
4. 结果按时间戳分段显示。完成或停止后，可复制全文、导出 UTF-8 文本或 SRT 字幕。停止转写会保留已经显示的段落。长音频在本地分块处理。

音频和转写结果在本机处理。麦克风录音使用临时文件，任务结束或取消时释放。转写结果保留到下次转写或关闭应用，需要长期保存时请导出。

## 模型文件

使用 `Hy-MT2-1.8B-Q6_K.gguf`，官方修订为 `a0c709d9fac510f2c807aa3af52872340dc37a4a`。文件大小为 1,474,785,120 字节，SHA-256 为 `d98fe604dec1f28f58f80d7d560f7177e584d3b8e5835862687660e5ff97cb40`。模型遵循 Apache-2.0 许可。[腾讯官方模型与许可](https://huggingface.co/tencent/Hy-MT2-1.8B-GGUF/tree/a0c709d9fac510f2c807aa3af52872340dc37a4a)

语音工具使用 `ggml-small-q5_1.bin`，大小为 190,085,487 字节，SHA-256 为 `ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb`。[Whisper 模型文件](https://huggingface.co/ggerganov/whisper.cpp/tree/5359861c739e955e79d9a303bcbc70fb988958b1) · [pywhispercpp](https://github.com/absadiki/pywhispercpp)

两项工具的模型独立下载，保存在 `%LOCALAPPDATA%\desktop-toolbox\models\`。已有相同文件时，放入此目录并启动应用即可校验使用。

## 更新界面组件

侧栏从 `desktop_toolbox/ui/index.html` 的 `main.content` 读取工具列表。添加工具时，参照翻译页新增一个带唯一 ID 的 `section.ds-page`，用 `h1` 指定导航名称，用 `data-tool-icon` 指定图标。为标题设置 `tabindex="-1"`，切换工具时键盘焦点会移到标题。各工具可独立加载自己的交互脚本。

项目随附相邻 `desktop-ui-kit` 仓库生成的样式、下拉框、侧栏和工具提示组件，来源版本为 `ec4ecfdaeb3a8721dd69c524ac1a31107fbeb38d`。更新组件库后，在本项目根目录执行以下命令即可同步。

```powershell
npm --prefix ..\desktop-ui-kit run build
Copy-Item ..\desktop-ui-kit\dist\ui.css, ..\desktop-ui-kit\dist\select.browser.js, ..\desktop-ui-kit\dist\sidebar.browser.js, ..\desktop-ui-kit\dist\tooltip.browser.js desktop_toolbox\ui\vendor\
```
