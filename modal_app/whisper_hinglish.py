"""Self-hosted open-source speech-to-text on Modal (GPU).

Model: Oriserve/Whisper-Hindi2Hinglish-Apex (Apache-2.0, ~0.8B params, Whisper architecture).
It transcribes Hindi / Hindi-English speech straight into Roman-script Hinglish.

Deploy:   modal deploy modal_app/whisper_hinglish.py
Test:     modal run modal_app/whisper_hinglish.py --wav some_clip.wav
Keep one GPU warm (demo day):  MIN_CONTAINERS=1 modal deploy modal_app/whisper_hinglish.py
Pick GPUs:  WHISPER_GPU=A10G modal deploy ...   (default "L4,A10G" = L4, fall back to A10G)

Cold starts are kept short by:
  * baking the model weights into the container image (no download at boot), and
  * a CPU memory snapshot: the model is loaded once, snapshotted, and later boots
    restore it from the snapshot and only move it onto the GPU.
"""
from __future__ import annotations

import os

import modal

APP_NAME = "bolo-whisper-hinglish"
MODEL_ID = os.environ.get("WHISPER_MODEL_ID", "Oriserve/Whisper-Hindi2Hinglish-Apex")
MODEL_DIR = "/models"
# GPUs in order of preference: Modal uses the first one with free capacity.
# Both have 24 GB, plenty for this fp16 0.8B model. Override e.g. WHISPER_GPU=A10G
GPU = [g.strip() for g in os.environ.get("WHISPER_GPU", "L4,A10G").split(",") if g.strip()]
MIN_CONTAINERS = int(os.environ.get("MIN_CONTAINERS", "0"))
# The model card's example uses language="en" + task="transcribe"; that is what yields
# Roman-script Hinglish output. Baked into the image env below so the container sees it too.
LANGUAGE = os.environ.get("WHISPER_LANGUAGE", "en")


def download_model(model_id: str) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(
        model_id,
        local_dir=f"{MODEL_DIR}/{model_id}",
        ignore_patterns=["*.bin", "*.pt", "*.msgpack", "*.h5", "*.onnx", "*.ot"],
    )


image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_pip_install(
        "torch==2.6.0",
        "transformers>=4.48,<5",
        "accelerate",
        "numpy",
        "huggingface_hub",
    )
    .env({"TOKENIZERS_PARALLELISM": "false"})
    .run_function(download_model, kwargs={"model_id": MODEL_ID})
    .env({"WHISPER_LANGUAGE": LANGUAGE, "WHISPER_MODEL_ID": MODEL_ID})
)

app = modal.App(APP_NAME, image=image)


@app.cls(
    gpu=GPU,
    enable_memory_snapshot=True,
    scaledown_window=300,          # stay warm 5 min after the last request
    min_containers=MIN_CONTAINERS,
    timeout=120,
)
@modal.concurrent(max_inputs=4)   # a few users' short clips can share one GPU
class WhisperHinglish:
    @modal.enter(snap=True)
    def load(self):
        """Runs once, then gets snapshotted: load weights into CPU RAM."""
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

        path = f"{MODEL_DIR}/{MODEL_ID}"
        self.processor = AutoProcessor.from_pretrained(path)
        self.model = AutoModelForSpeechSeq2Seq.from_pretrained(
            path, torch_dtype=torch.float16, low_cpu_mem_usage=True, use_safetensors=True
        )
        self.model.eval()

    @modal.enter(snap=False)
    def to_gpu(self):
        """Runs on every boot (after restore): move weights to the GPU and warm up."""
        import numpy as np
        import torch

        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model.to(self.device)
        self._run(np.zeros(16000, dtype=np.float32))  # compile kernels on 1 s of silence

    def _run(self, audio):
        import torch

        feats = self.processor(audio, sampling_rate=16000, return_tensors="pt").input_features
        feats = feats.to(self.device, dtype=torch.float16)
        with torch.inference_mode():
            ids = self.model.generate(
                feats, language=LANGUAGE, task="transcribe", max_new_tokens=220
            )
        return self.processor.batch_decode(ids, skip_special_tokens=True)[0].strip()

    @modal.method()
    def transcribe(self, pcm16: bytes) -> str:
        """pcm16: raw 16 kHz mono 16-bit little-endian audio, up to 30 s."""
        import numpy as np

        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        if audio.size < 1600:  # < 0.1 s
            return ""
        return self._run(audio[: 30 * 16000])

    @modal.method()
    def warmup(self) -> str:
        return "ok"


@app.local_entrypoint()
def main(wav: str = ""):
    """modal run modal_app/whisper_hinglish.py --wav clip.wav   (any format if ffmpeg is installed)"""
    import subprocess
    import time

    if not wav:
        print("Pass --wav path/to/clip.wav")
        return
    pcm = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", wav, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
        check=True, capture_output=True,
    ).stdout
    w = WhisperHinglish()
    t = time.time()
    print("warmup:", w.warmup.remote(), f"({time.time() - t:.1f}s incl. cold start)")
    t = time.time()
    print("text:", w.transcribe.remote(pcm[: 30 * 32000]))
    print(f"took {time.time() - t:.2f}s for {min(len(pcm), 30 * 32000) / 32000:.1f}s of audio")
