export function canRecord() {
  return Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
}

export class BrowserRecorder {
  async start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    try {
      this.stream = stream;
      this.chunks = [];
      this.recorder = new MediaRecorder(stream);
      this.recorder.ondataavailable = event => { if (event.data.size) this.chunks.push(event.data); };
      this.finished = new Promise((resolve, reject) => {
        this.recorder.onstop = resolve;
        this.recorder.onerror = () => reject(new Error("浏览器录音中断，请重新录音。"));
      });
      this.finished.catch(() => {});
      this.recorder.start(1000);
      this.since = Date.now();
    } catch (error) {
      this.release();
      throw error;
    }
  }

  release() {
    this.stream?.getTracks().forEach(track => track.stop());
  }

  async stop(save) {
    try {
      if (this.recorder.state !== "inactive") this.recorder.stop();
      await this.finished;
      if (save) {
        const type = this.recorder.mimeType;
        const ext = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
        const file = new File(this.chunks, "麦克风录音." + ext, { type });
        if (!file.size) throw new Error("没有录到声音，请重新录音。");
        return file;
      }
    } finally {
      this.release();
      this.chunks = [];
    }
  }
}
