# Desktop Toolbox

Desktop Toolbox 基于 pywebview 和 Desktop UI Kit 构建，提供本地 AI 翻译、语音转文字、语音合成、音视频转换、网站音视频下载、文件下载、图片压缩与转换、图片文字识别、图片物体消除、文件与文本互传、网络工具、系统资源监控、保持唤醒和磁盘空间分析。翻译使用腾讯 Hy-MT2，支持其模型卡列出的 38 个语言及变体选项。语音转文字使用多语言 Whisper，语音合成使用 Qwen3-TTS 1.7B CustomVoice，图片文字识别使用 RapidOCR，图片消除使用 RTMDet-Ins 和 LaMa。

## 启动

Windows x64 需要 uv 和 Microsoft Edge WebView2 Runtime。双击 `start.cmd`，也可在仓库目录运行以下命令。Apple Silicon Mac 使用同一条命令启动，需安装 uv 和 Xcode 命令行工具以编译翻译依赖。uv 按 `.python-version` 选择 Python 3.12，根据 `uv.lock` 安装依赖。

```powershell
uv run --locked python -m desktop_toolbox
```

Linux x86_64 和 ARM64（aarch64）使用同一条启动命令。桌面窗口由 pywebview 自动选择后端，项目安装 GTK 绑定并使用系统的 GTK 3 和 WebKitGTK。首次从源码运行前，在 Debian/Ubuntu 上安装以下依赖，uv 会为项目的 Python 3.12 编译 PyGObject 和 Pycairo。

```sh
sudo apt-get install build-essential pkg-config libcairo2-dev libgirepository1.0-dev \
  gir1.2-gtk-3.0 gir1.2-webkit2-4.1 libportaudio2
```

翻译使用对应架构的 CPU wheel，FFmpeg 和 ffprobe 也按架构下载。Linux 数据目录遵循 `XDG_DATA_HOME`，默认是 `~/.local/share/desktop-toolbox/`。

源码版默认启用开发者工具。Windows 双击 `start.cmd` 后，在桌面窗口内按 **F12** 打开。macOS 和 Linux 可在页面内右键选择「检查元素」。

打开「设置」可选择应用主题和导航位置。默认跟随系统主题，工具入口放在侧边。切换到顶部导航后，放不下的工具会收入「更多导航」菜单，设置和关于位于右上角。桌面端和浏览器共用保存在工具箱主机上的选择，下次打开时会恢复。

语音转文字和音视频转换器支持从文件管理器拖入或复制音视频文件。图片文字识别和图片物体消除支持拖入或复制单张 PNG、JPEG，也可直接粘贴截图。在对应工具页面按 `Ctrl + V`（macOS 为 `⌘ + V`）粘贴。「文件与文本互传」的「共享文件」区域和对端网页的「发送到电脑」区域都支持拖入文件、粘贴文件和粘贴截图。

## 浏览器访问

在桌面窗口打开「设置 → 在浏览器中打开」，可在本机使用工具箱。要让其他设备访问，在「浏览器访问」中选择监听地址和端口，启动 Web 服务后复制访问链接或扫描二维码。`127.0.0.1` 只接受本机连接，`0.0.0.0` 监听所有 IPv4 网卡，也可选择指定网卡。端口 `0` 表示自动分配。

访问链接的 `/app/access/` 后带有随机密钥。打开完整链接或扫描二维码即可进入工具箱，随后地址栏会切换到 `/app/`。停止服务或退出桌面窗口后，链接和会话会失效。请妥善保管链接和二维码，并避免在反代访问日志中记录 `/app/access/` 请求。

也可以从终端独立启动，默认监听 `127.0.0.1:8765`。Windows 源码版运行 `start.cmd --web`，支持相同参数。终端会显示访问链接，添加 `--open-browser` 可自动打开。

```sh
uv run --locked python -m desktop_toolbox --web --host 0.0.0.0 --port 40841
```

直连公网 IP 或域名时，可以将访问链接换成浏览器能到达的地址，保留 `/app/access/` 和密钥。「对外网址」和命令行的 `--public-url` 可用于直接生成对应地址的链接和二维码，网址可带自定义端口。桌面端点击「检测公网 IP」会通过 IP.SB 查询出站 IPv4。服务停止、对外网址为空且已指定端口时，检测结果会预填到对外网址。

同机反代可以管理域名和 HTTPS 证书，工具箱只需监听本地端口。反代须保留浏览器的 `Host`（含非默认端口），并设置 `X-Forwarded-Proto: https`。工具箱监听回环地址时，只信任同机反代传来的此请求头。Caddy 默认会转发这些信息。

```sh
uv run --locked python -m desktop_toolbox --web --host 127.0.0.1 --port 40841
```

```caddyfile
toolbox.example.com {
    reverse_proxy 127.0.0.1:40841
}
```

独立模式也可直接使用已有证书，通过 `--certfile` 和 `--keyfile` 启用 HTTPS，证书需覆盖浏览器访问的域名或 IP。网页录音可用在浏览器认可的 HTTPS 页面或本机 `localhost`。局域网 HTTP 页面仍可上传已有录音、拖放文件或手动粘贴。

浏览器选择的文件会上传到主机处理，转码、合成、消除和字幕结果可下载到当前设备。模型、任务和主机磁盘分析在已连接的设备之间共享。退出程序前请下载要保留的临时结果。「文件与文本互传」使用独立端口和分享链接。

## Windows x64 便携版

将发布的 `.7z` 完整解压到可写目录，双击 `DesktopToolbox.exe`。便携版内含 Python 和推理运行库，使用系统的 Microsoft Edge WebView2 Runtime。各工具的模型均可在对应页面按需下载。模型保存在 EXE 旁的 `data\models\`，主题设置保存在 `data\theme.txt`。迁移时复制整个目录即可。

在 Windows x64 构建机上安装 uv 和 7-Zip，在仓库根目录运行 `.\build.cmd`。脚本通过 PyInstaller 生成程序目录，再使用 7-Zip 的 LZMA2、Ultra 压缩级别和 64 MB 字典压缩。产物为 `dist\DesktopToolbox-<版本号>-windows-x64-portable.7z`，版本号取自 `pyproject.toml`。发布包仅包含程序及其运行依赖。

## macOS arm64 应用

适用于运行 macOS 15 或更高版本的 Apple Silicon Mac。打开 `.dmg`，将 `DesktopToolbox.app` 拖到镜像里的「Applications」快捷方式，即可从「应用程序」启动。应用内含 Python 和推理运行库。模型、FFmpeg 组件和设置保存在 `~/Library/Application Support/desktop-toolbox/`，与源码版共用。

在 Apple Silicon Mac 上安装 uv 和 Xcode 命令行工具，在仓库根目录运行 `./build.sh`。产物为 `dist/DesktopToolbox-<版本号>-macos-arm64.dmg`。脚本使用本地临时签名（ad hoc），并在打包时校验应用签名和镜像完整性。

## Linux x64 和 ARM64 压缩包

运行 `uname -m` 查看架构。`x86_64` 下载 `linux-x64.tar.gz` 结尾的包，`aarch64` 下载 `linux-arm64.tar.gz` 结尾的包。将下载的文件放在空目录中，在该目录解压并启动程序。

```sh
tar -xzf DesktopToolbox-*-linux-*.tar.gz
./DesktopToolbox/DesktopToolbox
```

压缩包使用系统的 GTK 3 和 WebKitGTK。Debian/Ubuntu 用户可运行 `sudo apt-get install libgirepository-1.0-1 gir1.2-gtk-3.0 gir1.2-webkit2-4.1 libportaudio2` 安装桌面和录音运行库。窗口内的音视频预览使用系统的 GStreamer 解码插件。

请保留可执行文件旁的 `_internal/` 目录，其中包含 Python、GTK 的 Python 绑定和推理运行库。模型和 FFmpeg 组件可在对应工具中按需下载。更新时退出程序，将新版解压到新目录即可继续使用原有模型、组件和设置。它们保存在 `$XDG_DATA_HOME/desktop-toolbox/`（默认 `~/.local/share/desktop-toolbox/`）。

Linux x64 语音合成接入 audio.cpp 的 x64 CPU portable 引擎，但该上游二进制要求 glibc 2.43 或更高版本。在 Debian 13、Ubuntu 22.04 等较旧系统上，语音合成页面会说明不兼容并禁用模型下载；其他工具不受此限制。x64 引擎和模型均可在工具中下载。ARM64 使用本机编译的引擎，安装命令见下方「语音合成」。

桌面窗口需要 Linux 图形桌面及系统图形驱动。读取剪贴板截图需要 `wl-paste`（Wayland，`wl-clipboard` 软件包）或 `xclip`（X11），也可直接选择或拖入文件。

在对应架构的 Linux 构建机上安装 uv 和上方「启动」所列的源码依赖，然后运行：

```sh
sudo apt-get install file
./build.sh
```

构建脚本将 PyInstaller 生成的完整程序目录打包为 `dist/DesktopToolbox-<版本号>-linux-x64.tar.gz` 或 `dist/DesktopToolbox-<版本号>-linux-arm64.tar.gz`。

程序使用系统 glibc。发布时应在计划支持的最旧发行版上构建，再在目标桌面系统上验证。仓库的手动 GitHub Actions 构建分别使用 Ubuntu 22.04 x64 和 Ubuntu 24.04 ARM64，产物可在对应的工作流运行页下载。

## 翻译

1. 首次使用时，在「本地模型」一栏点击「下载模型」。应用从腾讯的官方 Hugging Face 仓库下载约 1.47 GB 的 GGUF 文件，显示进度并校验 SHA-256。中断或暂停后可继续下载。
2. 模型显示「已就绪」后，输入原文、选择目标语言，点击「翻译」或按 `Ctrl + Enter`。原文语言默认由模型判断，也可手动指定。
3. 译文会随生成进度显示，可以停止生成或在完成后复制。手动指定原文语言后，可使用双栏之间的按钮交换语言，并将译文用作下一次的原文。

模型和运行依赖就绪后可断网使用。每次最多输入 6000 个字符，分词后还需满足 8192 token 上下文和 4096 token 输出预算。较长文本可按段翻译。

## 语音转文字

1. 打开侧栏的「语音转文字」，首次使用时点击「下载模型」。多语言 Whisper small Q5_1 约 190 MB，支持暂停、续传和 SHA-256 校验。
2. 首次使用时，在同一页点击「下载 FFmpeg」安装音频解码组件（Windows x64 约 29.6 MB，Apple Silicon 约 19.2 MB）。如果已在音视频转换器安装，会自动复用。组件和 Whisper 模型就绪后，点击「选择文件转写」可导入 WAV、MP3、M4A、FLAC 等音频，或带音轨的 MP4、MKV 等视频。语音语言默认自动识别，也可手动指定。
3. 点击「粘贴视频链接」，粘贴单个视频的网址或整段分享文案，选择语音语言后点击「开始转写」。工具箱使用 yt-dlp 解析链接，优先下载独立音轨，再在本机转写。站点可用性取决于当前解析器、网络和视频的访问权限。仅有合并音视频格式时会下载该文件读取音轨。支持在解析、下载和转写期间停止任务。[yt-dlp 站点列表](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)
4. 点击「开始录音」使用默认麦克风，点击「结束录音并转写」提交本次录音。录音期间可取消。若打开设备失败，请检查系统的输入设备和麦克风权限。
5. 结果按时间戳分段显示。完成或停止后，可复制全文、导出 UTF-8 文本或 SRT 字幕。停止转写会保留已经显示的段落。长音频在本地分块处理。

音频和转写结果在本机处理。麦克风录音和链接下载的媒体文件在任务结束或取消后清理。转写结果保留到下次转写或关闭应用，需要长期保存时请导出。

## 语音合成

1. 在侧栏打开「语音合成」，点击「下载模型」。各平台均下载官方 Qwen3-TTS-12Hz-1.7B-CustomVoice 权重和语音分词器。Windows 和 macOS 连同引擎共约 4.56 GB，Linux x64 约 4.60 GB，Linux ARM64 的模型约 4.52 GB。支持暂停、续传和 SHA-256 校验。
2. 输入最多 2000 个字符，从九种预设音色中选择一种。文本语言默认自动判断，也可选择中文、英语等十种语言。语气说明可留空，或填写「语速舒缓，像在讲故事」。
3. 点击「合成语音」，完成后可试听或导出 24 kHz WAV。停止重新合成时仍可试听、导出上一次完成的结果。模型就绪后可断网使用，Windows x64 和 Linux 使用 CPU，Apple Silicon 使用 Metal。

Linux ARM64 首次使用语音合成前，需在目标机器上编译 audio.cpp v0.9.6。Debian 13 或 Ubuntu 24.04 可运行以下命令：

```sh
sudo apt-get install build-essential cmake ninja-build git
git clone --depth 1 --branch v0.9.6 --recurse-submodules https://github.com/0xShug0/audio.cpp.git
cmake -S audio.cpp -B audio.cpp/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DAUDIOCPP_MODEL_SET=custom -DAUDIOCPP_MODELS=qwen3_tts -DAUDIOCPP_DEPLOYMENT_BUILD=ON
cmake --build audio.cpp/build --target audiocpp_cli -j2
sudo install -m 755 audio.cpp/build/bin/audiocpp_cli /usr/local/bin/audiocpp_cli
```

重启工具箱后，在语音合成页下载模型。若引擎安装在其他目录，启动前通过 `TOOLBOX_AUDIOCPP_CLI` 指定可执行文件的绝对路径。Linux ARM64 的源码版和压缩包版共用这种方式。

模型存放在模型目录的 `qwen3-tts-1.7b-customvoice` 子目录。macOS 源码版的模型目录为 `~/Library/Application Support/desktop-toolbox/models/`。[Qwen 官方模型](https://modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice) · [audio.cpp 推理引擎 v0.9.6](https://github.com/0xShug0/audio.cpp/releases/tag/v0.9.6)

## 音视频转换器

首次使用时，打开「音视频转换器」并下载缺少的组件。从零安装 ffmpeg 和 ffprobe 时，Windows x64 共约 59.1 MB，Apple Silicon 共约 38.5 MB。已经用过语音转文字的用户只需补下 ffprobe。两个工具共享同一份缓存，支持暂停、断点续传和 SHA-256 校验，安装后可离线使用。便携版将组件保存在 EXE 旁的 `data\ffmpeg\`，迁移时可随目录一起复制。[下载来源](https://github.com/eugeneware/ffmpeg-static/releases/tag/b6.1.1)

拖入一个或多个本地文件，或点击「选择文件」，再选择处理方式。

| 处理方式 | 导出设置 |
| --- | --- |
| 转换格式 | 视频输出支持 MP4 和 MKV，导出主视频和全部音轨，按轨道复制兼容编码。音频输出支持 MP3、WAV、M4A 和 FLAC，使用默认音轨。 |
| 压缩视频 | 按最高画面高度导出 H.264 / AAC 的 MP4。目标大小留空时按画质编码，填写 MB 时按每个文件的时长分配码率并进行两遍编码。目标大小为估算值。 |
| 提取音轨 | 为每个文件选择音轨。「保留原编码」直接复制音频，也可选择 MP3、WAV、M4A 或 FLAC。 |
| 截取片段 | 为每个文件填写起止秒数，可预览选区的前 8 秒。精确模式转码为 MP4（纯音频为 M4A）。快速模式按关键帧复制为 MKV（纯音频为 MKA），视频起点可能提前。 |

队列依次处理文件。默认保存在各源文件旁边，可更改为统一的输出目录。同名文件自动追加序号。取消会清理未完成的输出，已经导出的文件仍可从队列打开所在目录。

## 图片压缩与转换

1. 选择或拖入多张静态 JPEG、PNG、WebP 图片，也可粘贴文件或截图。转换使用内置的 Pillow，可离线使用。
2. 选择输出格式和最长边。默认导出 JPEG，最长边 1920 像素，画质 85。可以保持原尺寸或自定义像素，缩放会保留长宽比。PNG 使用无损编码，JPEG 和 WebP 可调画质。PNG 和 WebP 保留透明背景，JPEG 会将透明区域填为白色。导出会校正照片方向并移除 EXIF 拍摄信息。
3. 在任意一行点击「预览」，可并排查看原图与按当前设置编码后的图片，以及实际导出尺寸和大小。「开始转换」会依次处理整个队列，单张失败后继续处理其余图片。取消后可以保存已完成的结果。
4. 桌面端点击「保存」或「保存全部到文件夹」选择目标目录，同名文件会自动追加序号。浏览器可逐张下载或点击「下载全部 ZIP」。转换结果临时保存在工具箱主机，重新转换、移除图片或退出前，请先保存需要的结果。

## 图片文字识别

1. 打开「图片文字识别」，首次使用时点击「下载模型」。文字检测、方向分类和文字识别三个文件合计 31.75 MB，支持暂停、续传和 SHA-256 校验。就绪后可断网使用。按 `Ctrl + V` 粘贴截图，或点击「打开图片」选择一张 PNG 或 JPEG。
2. 对照左侧预览校对右侧文字。小字可点击「放大预览」查看。多栏图片的行序可能需要手动调整。
3. 点击「复制全文」复制校对后的文字，或点击「送去翻译」填入 AI 翻译的原文框。选中一段文字时只发送选区，单次上限为 6000 个字符。

## 网站音视频下载

1. 打开「网站音视频下载」，粘贴媒体链接或分享文案，每次最多可加入 50 个不同链接。首次使用时下载页面提示的 FFmpeg 组件。
2. 视频可自动选择容器，或保存为 MP4、MKV，并可指定最高画质。站点未提供分辨率时，按源画质保存。仅音频可优先保留原音轨，或输出 MP3、M4A、FLAC、WAV。勾选「下载播放列表」时，每个链接最多处理前 100 项。未勾选时每个链接下载一项。
3. 点击「加入下载队列」后可查看解析、下载速度、预计剩余时间和处理进度。可取消单项或整个队列。重试时会跳过该任务已保存的条目。
4. 默认保存到工具箱主机的 `Downloads/桌面工具箱下载`，桌面端可更改目录或定位文件。同名文件会追加序号。已连接的浏览器可把结果下载到当前设备。队列在本次运行期间共享，完成的文件保存在主机上。

站点可用性取决于当前 yt-dlp 解析器、网络和媒体访问权限。需要登录时，可在桌面端展开「网站登录」，为本批次选择 Netscape 格式的 `cookies.txt` 文件。工具箱仅在内存中读取 Cookies，登录下载任务及结果仅在桌面下载页显示。直播请使用结束后生成的回放链接，带 DRM 的媒体无法下载。[yt-dlp 支持的站点](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)

抖音支持单条视频页，以及地址中带有 `modal_id` 视频编号的网页链接。如果抖音要求 yt-dlp 进行会话验证，工具箱会尝试用主机上安装的 Chrome、Edge 或 Chromium 在临时浏览器会话中打开公开的视频页。桌面端也可导入 `cookies.txt`，再添加任务或点击原任务的「重试」。

## 文件下载器

在桌面端打开「文件下载器」。可将 HTTP(S) 文件直链和 BitTorrent 磁力链接逐行粘贴，也可选择或拖入 `.torrent` 文件。Windows x64 可在工具内安装并校验 aria2。macOS 可用 `brew install aria2`，Linux 可通过发行版的包管理器安装 `aria2`，装好后点击「重新检测」。[aria2 发布页](https://github.com/aria2/aria2/releases/latest)

默认保存到用户的 `Downloads`，可更改新任务的保存目录。队列显示进度、速度和预计剩余时间，支持暂停、继续、失败重试和定位已下载的文件。展开「并发与限速」可调整同时下载数和总下载速度。

工具箱退出时会保存队列，下次启动自动恢复排队和下载中的任务。手动暂停的任务可点击「继续」。HTTP(S) 断点续传取决于服务器，磁力和种子下载速度取决于可用节点。已完成的文件遇到重名时会自动改名，清除已完成记录会保留文件。

## 模型与组件

在「设置 → 模型与组件」查看工具箱主机上各组件的用途、下载进度和磁盘占用。可从这里下载、暂停、继续或移除组件，也可在各工具页下载。移除时会一并清理未完成的下载。语音转文字、音视频转换器和网站音视频下载共享的 FFmpeg 只计一次。

迁移时可直接复制模型权重、配置和分词器。Qwen3-TTS 引擎和 FFmpeg 需按标注选择与目标主机匹配的系统和架构。

展开「文件详情」可复制主机保存路径，并逐个打开或复制下载地址。桌面端还可直接打开文件位置。手动下载时按清单保留子目录和文件名，FFmpeg 的 `.gz` 文件需先解压。放好文件后，在组件列表点击下载即可校验。

## 图片物体消除

1. 打开「图片物体消除」，首次使用时下载约 251 MB 的人物分割和背景修复模型，校验完成后可断网使用。
2. 打开 PNG 或 JPEG 图片，在「点选人物」模式下点击人物身体，粉色选区会覆盖识别到的轮廓。可以继续点击其他人，用「画笔补选」覆盖漏选的衣物、随身物品或影子，也可以用「橡皮擦」去掉误选部分。消除其他物体时可直接涂抹。
3. 点击「消除选区」预览结果。可继续编辑或撤销上一次消除。点击「导出 PNG」按原图尺寸另存。

人物分割使用 RTMDet-Ins S（43.2 MB），背景修复使用 LaMa FP32（208 MB）。两个 ONNX 模型均标注 Apache-2.0 许可，下载时会校验 SHA-256。[人物分割模型](https://huggingface.co/tori29umai/rtmdet-ins-onnx-person-masks/tree/e5218e8d47d7c50077f27f9893a28e0ef2ad5656) · [LaMa 模型](https://huggingface.co/Carve/LaMa-ONNX/tree/c3c0c9e468934d62e79c329e35d82dd09ff8c444)

## 文件与文本互传

在「文件与文本互传」点击「开启共享」，即可复制链接或显示二维码。默认自动选择局域网地址和端口。互传监听器由这一个按钮启动，关闭工具箱的浏览器访问服务不影响已开启的互传。

需要跨网络时，展开互传页的「连接设置」。

- **公网 IP 直连**可监听 `0.0.0.0` 并指定一个可达端口。可填写对外网址来生成公网链接和二维码，或换掉生成链接的主机和端口，保留 `/transfer/` 开头的路径。
- **同机 HTTPS 反代**可监听 `127.0.0.1` 并指定固定端口。在反代保留请求的 `Host`，转发 `X-Forwarded-Proto: https` 和完整 `/transfer/` 路径。填写 HTTPS 对外网址来生成链接。按需调整反代的上传限制和超时。

连接设置在成功开启后保存。互传链接含有本次共享的密钥，请避免在反代日志中记录 `/transfer/` 下的请求。

1. 用另一台设备扫描二维码或打开复制的链接。
2. 从电脑发送时，拖入文件或点击「选择文件」批量添加。对端可以逐个下载。点击「移除」会将文件撤出共享清单，原文件保留在原处。
3. 向电脑发送时，在对端页面点击「选择文件」，多选的文件会依次上传。默认保存到当前用户的 `Downloads\桌面工具箱接收`，可在电脑端更改并记住接收目录。同名文件自动追加序号。取消或断开会清理本次上传的临时文件，失败后可在页面点击「重试」重新发送。
4. 在「文本互传」框中粘贴文字或网址，点击发送，也可按 Ctrl + Enter（macOS 为 ⌘ + Enter）。电脑发出的文本对持有当前链接的设备可见，扫码设备的回复只发给电脑。点击「复制」即可复制整条文本，换行和首尾空格都会保留。
5. 每条文本最多 64 KiB，当前共享在内存中保留最近 20 条收发文本。电脑可清空文本记录，关闭共享会清除本次文本。取消勾选「允许接收文件和文本」会暂停接收，扫码设备仍可复制电脑已发出的文本并下载共享文件。
6. 电脑端显示文件收发方向、对端地址和进度，可取消单笔传输。关闭共享或退出应用会中止进行中的传输，下次开启会生成新链接。

局域网模式使用 HTTP，适用于可信网络。局域网扫码后无法连接时，请确认手机没有使用移动数据或访客网络，所选地址对应电脑连接的局域网，并检查 Windows 防火墙是否允许应用在专用网络中接收入站连接。

## 网络工具

侧栏的「网络工具」提供四个标签页。已连接的浏览器会显示实际执行测量的工具箱主机名。

- **设备发现**按所选网卡汇总本机配置、ARP / IPv6 邻居缓存和 mDNS 公告。展开设备可查看地址、MAC 和已公告的服务，也可复制 IP、打开设备公告的 HTTP(S) 页面或直接开始诊断。最近发现时间记录工具箱读取到该设备信息的时间。
- **网络诊断**接受域名、IPv4 和 IPv6。「路径查询」逐跳显示节点、响应时间和超时。「连接质量」在同一时间轴显示目标和同一出口网卡可用的网关。默认采样 60 秒，可选持续采样并随时停止。图表保留最近一分钟，平均延迟、丢包率、样本数和抖动按整次测量统计。抖动取相邻有效样本的往返延迟差绝对值的平均值，超时会中断这一对样本。Windows 的 Ping 显示小于 1 ms 时，曲线按 0.5 ms 估算。
- **网卡与 DNS**显示网卡地址、前缀、网关和 DNS，可查询到指定 IP 的出口网卡和源地址。DNS 查询支持 A、AAAA 和 CNAME，可指定服务器对比返回值、耗时和 TTL。A 和 AAAA 同时列出系统地址解析结果，包含系统 hosts 和分域解析的影响。点击返回地址旁的「测连接」可诊断该地址。
- **Hosts 管理**可搜索系统文件中的域名、IP 和备注。在桌面窗口输入规则，或在域名、IP 输入框中粘贴一行（例如 `192.168.1.20 api.test # 测试机`），加入草稿后点击「预览更改」和「应用更改」。工具箱在独立标记区块保存规则，停用的规则可重新启用。若同一域名在相同地址族已有映射，预览会指出冲突。点击「验证解析」可对照期望地址与工具箱主机实际解析的地址。

在「网络诊断 → TCP 端口检测」输入单个端口（如 `443`）或连续范围（如 `8000-8010`），可选范围为 `1-65535`。域名使用系统解析返回的首个 IP，结果区显示本次检测的地址。工具箱主机同时最多尝试 16 个 TCP 连接，每个连接等待最多 2 秒。结果显示连接耗时、拒绝、超时或其他错误。范围检测可按端口号翻页，也可勾选「仅看已连通」。点击「停止」会保留已完成的结果，直到开始下一次诊断。

「清除 DNS 缓存」作用于工具箱主机。已输入域名时，页面用相同的记录类型和服务器在清除前后各查询一次，并排展示结果。展开网卡后点击「编辑 DNS」可查看获取方式，按顺序填写 IPv4 或 IPv6 服务器地址，也可先用首个地址试查。应用后会回读系统配置。「恢复自动获取」交由网络分配 DNS，「撤销本次修改」恢复该网卡最近一次修改前的地址顺序和获取方式。每张网卡保留一次撤销记录，退出工具箱后清除。系统需要授权时，在主机上完成授权。

Linux 网卡编辑使用 NetworkManager 的活动连接；缓存清理支持 systemd-resolved 和 nscd。Windows 和 Linux 分别保存 IPv4 与 IPv6 的服务器顺序。

Hosts 写入前会在应用数据目录保存备份，并按需请求系统授权（Linux 使用 polkit）。「撤销上次应用」在重启后仍可使用，会保留其他程序后来添加到区块外的内容。已连接的浏览器支持查看、搜索和验证主机的映射。

Linux 使用系统的 `ip`、`ping` 和 `traceroute` 命令（Debian / Ubuntu 对应 `iproute2`、`iputils-ping` 和 `traceroute`）。本机防火墙、设备休眠和网络对 ICMP 的限制均可能影响发现和探测结果。

## 系统资源监控

打开侧栏的「系统资源监控」即可查看本机 CPU、内存和系统盘占用。macOS 上按启动盘 APFS 容器的总容量和剩余可用空间计算占用，包含系统卷和数据卷。页面每两秒采样，曲线保留最近一分钟的 CPU 和内存使用率。网络活动按相邻两次读数计算收发速率，同时显示接口累计流量与 TCP IPv4、IPv6 连接数。点击「暂停」可固定当前快照，离开页面会停止采样。

「指标明细」按系统、内存、磁盘和网络分类，包含启动时间、时区、负载、交换空间以及各平台提供的 I/O 计数器。「原始 JSON」保留字段名称和原始数值，无法读取的指标显示为 `null`。

点击 CPU 或内存卡片上的「排行」查看进程，点击表头可切换整机 CPU 占比或常驻内存排行，搜索框支持进程名或完整 PID。排行只在展开时随监控页采样。「结束」会显示进程名和 PID，确认后按运行工具箱的用户权限请求结束该进程。已连接的浏览器操作的是工具箱主机上的进程。

在「网络活动」点击「查端口」，可查看正在监听的 TCP 端口和已绑定的 UDP 端口。输入完整的本地端口号，还可查看该端口的其他 TCP 状态，包括 `ESTABLISHED` 和 `TIME_WAIT`。点击「刷新」重新读取快照，有进程归属的记录可通过「查看进程」定位到进程排行。已连接的浏览器的标题显示工具箱主机名。

点击监控页右上角的「查文件占用」，选择或拖入单个文件，即可查看当前用户可见的进程名和 PID。关闭相关程序后，点击「重新查询」可检查文件是否仍在使用。已连接的浏览器中请输入工具箱主机上的文件绝对路径。

## 保持唤醒

在侧栏打开「保持唤醒」，输入分钟数（默认 60 分钟），或选择「直到手动关闭」，然后点击「开始保持唤醒」。默认允许屏幕按系统设置熄灭，演示时可勾选「屏幕保持常亮」。切换工具、最小化窗口或关闭浏览器标签页后仍然生效。侧栏显示唤醒状态，退出工具箱时自动释放。

音视频转换和语音转写页面可单独勾选「处理期间保持主机唤醒」或「转写期间保持主机唤醒」。任务完成、失败或取消时自动释放该任务的请求。手动计时和其他进行中的任务各自生效。通过浏览器操作时，唤醒作用于运行工具箱的主机。

Windows 和 macOS 使用系统电源管理接口。Linux 从当前图形会话检测 GNOME SessionManager 或 freedesktop 电源管理及屏保接口，并据此启用对应选项。

## 磁盘空间分析器

从侧栏或系统资源监控的「系统盘占用」卡片打开分析器，选择文件夹、下载目录或系统盘开始扫描。扫描期间可以浏览逐步出现的结果。点击「停止扫描」会保留已统计的项目。macOS 的「系统盘」入口扫描数据卷。

树图面积和排行榜按文件已分配的磁盘空间计算。总览另列文件逻辑大小与系统报告的卷用量，悬停项目可对照其占用和逻辑大小。稀疏文件未分配的部分占用为零，克隆文件共享的磁盘块可能在逐文件求和时重复计入。点击目录可下钻，用路径导航返回上级。「递归找大文件」列出当前目录及其子目录中最大的 100 个匹配文件，可按视频、压缩包与镜像、模型文件筛选。选择文件后可在 Finder 或 Windows 文件资源管理器中定位。

扫描会跳过符号链接、Windows 重解析点、其他卷及无法读取的项目。硬链接只在首次遇到时计入大小。扫描索引临时保存在本机，重新扫描或退出工具箱时清理。

## 模型文件

使用 `Hy-MT2-1.8B-Q6_K.gguf`，官方修订为 `a0c709d9fac510f2c807aa3af52872340dc37a4a`。文件大小为 1,474,785,120 字节，SHA-256 为 `d98fe604dec1f28f58f80d7d560f7177e584d3b8e5835862687660e5ff97cb40`。模型遵循 Apache-2.0 许可。[腾讯官方模型与许可](https://huggingface.co/tencent/Hy-MT2-1.8B-GGUF/tree/a0c709d9fac510f2c807aa3af52872340dc37a4a)

语音工具使用 `ggml-small-q5_1.bin`，大小为 190,085,487 字节，SHA-256 为 `ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb`。[Whisper 模型文件](https://huggingface.co/ggerganov/whisper.cpp/tree/5359861c739e955e79d9a303bcbc70fb988958b1) · [pywhispercpp](https://github.com/absadiki/pywhispercpp)

应用内置 Silero VAD 6.2，用于在转写前定位人声。模型和 MIT 许可证保存在 `desktop_toolbox/assets/silero-vad/`。[GGML 模型文件](https://huggingface.co/ggml-org/whisper-vad/tree/9ffd54a1e1ee413ddf265af9913beaf518d1639b) · [Silero VAD](https://github.com/snakers4/silero-vad/tree/v6.2)

源码版将模型保存在 `%LOCALAPPDATA%\desktop-toolbox\models\`，便携版使用 EXE 旁的 `data\models\`。已有相同文件时，放入对应目录并启动应用即可校验使用。

图片识别的三个 ONNX 文件保存在模型目录的 `ocr\` 子目录。如果已有内置模型的旧便携版，可将其 `_internal\rapidocr\models\` 中的三个 `.onnx` 文件复制到新版本的 `data\models\ocr\`，重启后会自动校验。

## 更新界面组件

两种导航模式都从 `desktop_toolbox/ui/index.html` 的 `main.content` 读取工具列表。添加工具时，参照翻译页新增一个带唯一 ID 的 `section.ds-page`，用 `h1` 指定导航名称，用 `data-tool-icon` 指定 `desktop_toolbox/ui/icons.css` 中的图标名称，例如 `translate`。为标题设置 `tabindex="-1"`，切换工具时键盘焦点会移到标题。各工具可独立加载自己的交互脚本。

界面图标取自微软的 Fluent UI System Icons（`@fluentui/svg-icons` 1.1.347，MIT 许可）。用到的 SVG 和许可证随应用保存在 `desktop_toolbox/ui/vendor/fluent-icons/`，桌面和局域网客户端均从本机加载图标。[Fluent UI System Icons](https://github.com/microsoft/fluentui-system-icons)

项目随附相邻 `desktop-ui-kit` 仓库生成的样式、输入控件、下拉框、Pivot 标签页、导航和工具提示组件，来源版本为 `1e1d2c08a09964e42000baf830dcc9012f7d1e7e`。更新组件库后，在本项目根目录执行以下命令即可同步。

```powershell
npm --prefix ..\desktop-ui-kit run build
Copy-Item ..\desktop-ui-kit\dist\ui.css, ..\desktop-ui-kit\dist\inputs.browser.js, ..\desktop-ui-kit\dist\select.browser.js, ..\desktop-ui-kit\dist\pivot.browser.js, ..\desktop-ui-kit\dist\sidebar.browser.js, ..\desktop-ui-kit\dist\tooltip.browser.js desktop_toolbox\ui\vendor\
```
