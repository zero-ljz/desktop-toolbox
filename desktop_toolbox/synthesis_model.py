"""Pinned Qwen CustomVoice weights and the matching native inference engine."""

import platform
import sys

from .model import ModelFile


BASE = ("https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/"
        "resolve/ae999bce1d1356e93686274865bc72744daab1a5/")
WEIGHTS = tuple(ModelFile(name, size, digest, BASE + name) for name, size, digest in (
    ("config.json", 4908, "17a07f527a1c25ea30b4e023a184482a23d3e279d697b1dc81b1bde498d29cf9"),
    ("generation_config.json", 245, "f1b90b4513f3b34c62851049e2492d7b4c5940daf1276f89c82b8ef04127f3aa"),
    ("merges.txt", 1671839, "599bab54075088774b1733fde865d5bd747cbcc7a547c5bc12610e874e26f5e3"),
    ("model.safetensors", 3833402552, "38b1d5971bdbd982b561cccec982669a53b0537c3cf5e9bd4778ed07bb2f5137"),
    ("preprocessor_config.json", 127, "efdde1022ea9d76928bf7a9cd53139138f5ba2e466e837f08f6105ab1af1c119"),
    ("speech_tokenizer/config.json", 2336, "ee65bb901c876664ab8707c487157aa1a6ee57c65969b28fb5ec9dc211e68167"),
    ("speech_tokenizer/model.safetensors", 682293092, "836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258"),
    ("speech_tokenizer/preprocessor_config.json", 234, "fcb3805e597e786d4067706e602f6688524640f8d3396790e2e09b5942fcbdfb"),
    ("tokenizer_config.json", 7344, "dc3c31c3bdaedd5016382bb3cbe07323026775ad51f5a4fb564505992ae4a670"),
    ("vocab.json", 2776833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"),
))

RELEASE = "https://github.com/0xShug0/audio.cpp/releases/download/v0.9.6/"
if sys.platform == "darwin":
    _archive = "audio-v0.9.6-bin-macos-arm64-metal.tar.gz"
    ENGINE = ModelFile(_archive, 40_423_741, "11848bf10d1142f18ec852051ff8dcd90c12b65b95e6f902b487bae565e3dfe0",
                       RELEASE + _archive, platform="darwin-arm64")
elif sys.platform == "linux" and platform.machine() == "aarch64":
    # audio.cpp v0.9.6 has no prebuilt Linux arm64 executable.
    ENGINE = None
elif sys.platform == "linux":
    _archive = "audio-v0.9.6-bin-ubuntu-x64-cpu-portable.tar.gz"
    ENGINE = ModelFile(_archive, 75_883_690, "7e447eb6b6c5dffbde9c972c11ff6f4b70442d2301ada2e10e1d9c5ec9c8ac8c",
                       RELEASE + _archive, platform="linux-x64")
else:
    _archive = "audio-v0.9.6-bin-windows-x64-cpu-portable.zip"
    ENGINE = ModelFile(_archive, 35_202_438, "5d2e7fe24dbec0f8267db00ab2c6ccdd24799d916cb7beef3168eb66a53a4077",
                       RELEASE + _archive, platform="win32-x64")
