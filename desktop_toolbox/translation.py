import os
from contextlib import closing
from pathlib import Path
from threading import Event

from .model import check_cancel

LANGUAGES = {
    "zh": "简体中文", "zh-Hant": "繁体中文", "en": "英语", "ja": "日语",
    "ko": "韩语", "fr": "法语", "de": "德语", "es": "西班牙语",
    "ru": "俄语", "pt": "葡萄牙语", "it": "意大利语", "yue": "粤语",
    "ar": "阿拉伯语", "bn": "孟加拉语", "bo": "藏语", "cs": "捷克语",
    "fa": "波斯语", "gu": "古吉拉特语", "he": "希伯来语", "hi": "印地语",
    "id": "印尼语", "kk": "哈萨克语", "km": "高棉语", "mn": "蒙古语",
    "mr": "马拉地语", "ms": "马来语", "my": "缅甸语", "nl": "荷兰语",
    "pl": "波兰语", "ta": "泰米尔语", "te": "泰卢固语", "th": "泰语",
    "tl": "菲律宾语", "tr": "土耳其语", "ug": "维吾尔语", "uk": "乌克兰语",
    "ur": "乌尔都语", "vi": "越南语",
}
MAX_CHARS = 6000
CONTEXT = 8192
MAX_OUTPUT = 4096


class Translator:
    def __init__(self):
        self.model = None

    def run(self, path: Path, text: str, source: str, target: str, cancel: Event, report):
        from llama_cpp import Llama

        if self.model is None:
            threads = min(6, os.cpu_count() or 1)
            self.model = Llama(
                model_path=str(path), n_ctx=CONTEXT, n_batch=256, n_threads=threads,
                n_threads_batch=threads, n_gpu_layers=0, verbose=False,
            )
        check_cancel(cancel)
        self.model.reset()
        origin = "" if source == "auto" else LANGUAGES[source]
        instruction = f"将以下{origin}文本翻译为{LANGUAGES[target]}，只输出翻译后的结果，不要额外解释。\n\n{text}"

        # 腾讯的单轮聊天模板。原文中的字面角色标记当作普通文本处理。
        encode = self.model.tokenize
        tokens = encode("<｜hy_begin▁of▁sentence｜><｜hy_User｜>".encode(), add_bos=False, special=True)
        tokens += encode(instruction.encode(), add_bos=False, special=False)
        tokens += encode("<｜hy_Assistant｜>".encode(), add_bos=False, special=True)
        if len(tokens) + MAX_OUTPUT > CONTEXT:
            raise ValueError("原文超出模型上下文，请分段翻译。")
        report(stage="translating")
        stream = self.model.create_completion(
            tokens, stream=True, temperature=0.7, top_p=0.6, top_k=20,
            repeat_penalty=1.05, max_tokens=MAX_OUTPUT,
            stop=["<｜hy_place▁holder▁no▁2｜>", "<｜hy_end▁of▁sentence｜>"],
        )
        output = ""
        with closing(stream):
            for chunk in stream:
                check_cancel(cancel)
                choice = chunk["choices"][0]
                output += choice["text"]
                report(output=output)
                if choice["finish_reason"] == "length":
                    raise ValueError("译文达到长度上限，请缩短原文后重试。")
        if not output.strip():
            raise ValueError("模型返回了空译文，请调整原文后重试。")
        return output.strip()
