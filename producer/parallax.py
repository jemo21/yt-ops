"""2.5D parallax camera for still scenes: near things drift faster than far things.

A small depth model (Depth Anything V2 Small, Apache-2.0, ONNX) estimates how far away each
part of the picture is. Every frame then slides and zooms the picture by an amount that grows
with nearness, so leaves and characters glide over a slower background, like a slow camera
move through a pop-up book. Runs on the CPU in a few seconds per scene and costs nothing.
"""
import math
import random
import subprocess
from pathlib import Path

import cv2
import numpy as np

MODEL = Path(__file__).with_name("models") / "depth_anything_v2_vits.onnx"
FPS = 30
MARGIN = 1.14  # picture is enlarged this much so the moving camera never shows an edge

_session = None


def available():
    return MODEL.exists()


def _model():
    global _session
    if _session is None:
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2  # leave the rest of the small server free
        _session = ort.InferenceSession(str(MODEL), opts, providers=["CPUExecutionProvider"])
    return _session


def depth_map(rgb):
    """Relative nearness 0 (far) .. 1 (near), smoothed so edges don't tear."""
    h, w = rgb.shape[:2]
    x = cv2.resize(rgb, (518, 518), interpolation=cv2.INTER_CUBIC).astype(np.float32) / 255.0
    x = (x - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    x = x.transpose(2, 0, 1)[None].astype(np.float32)
    sess = _model()
    d = sess.run(None, {sess.get_inputs()[0].name: x})[0][0]
    d = cv2.resize(d, (w, h), interpolation=cv2.INTER_CUBIC)
    lo, hi = np.percentile(d, 2), np.percentile(d, 98)
    d = np.clip((d - lo) / max(hi - lo, 1e-6), 0, 1)
    # grow near objects a little, then blur: hides the seams where layers separate
    k = max(3, (w // 120) | 1)
    d = cv2.dilate(d, np.ones((k, k), np.uint8))
    d = cv2.GaussianBlur(d, (0, 0), sigmaX=w / 160)
    return d.astype(np.float32)


def _ease(t):
    return t * t * (3 - 2 * t)  # smoothstep: starts and ends gently


MOVES = ["truck_left", "truck_right", "push_in", "rise"]


def render(image, seconds, w, h, dest, seed=0, move=None):
    """Write an MP4 of `seconds` at w x h with a gentle depth-aware camera move."""
    rng = random.Random(seed)
    move = move or rng.choice(MOVES)
    bw, bh = int(w * MARGIN), int(h * MARGIN)

    src = cv2.cvtColor(cv2.imread(str(image)), cv2.COLOR_BGR2RGB)
    scale = max(bw / src.shape[1], bh / src.shape[0])
    src = cv2.resize(src, (math.ceil(src.shape[1] * scale), math.ceil(src.shape[0] * scale)),
                     interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    oy, ox = (src.shape[0] - bh) // 2, (src.shape[1] - bw) // 2
    src = np.ascontiguousarray(src[oy:oy + bh, ox:ox + bw])
    depth = depth_map(src)

    # How far things travel over the whole shot, in output pixels: near (1) vs far (0).
    span = min(w, h)
    near, far = 0.055 * span, 0.012 * span
    room_x, room_y = (bw - w) / 2 * 0.95, (bh - h) / 2 * 0.95

    u, v = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    cu, cv_ = u - w / 2, v - h / 2

    frames = max(int(round(seconds * FPS)), FPS)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-", "-vf", "format=yuv420p",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-an", str(dest)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(frames):
            e = _ease(i / max(frames - 1, 1))
            s = e - 0.5  # -0.5 .. 0.5 across the shot
            # base camera: where each output pixel looks in the enlarged picture
            zoom = 1.0 + (0.06 * e if move == "push_in" else 0.02 * e)
            bx, by = bw / 2 + cu / zoom, bh / 2 + cv_ / zoom
            d = cv2.remap(depth, bx, by, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            amount = far + (near - far) * d  # per-pixel travel
            if move == "truck_left":
                bx = bx + s * amount
            elif move == "truck_right":
                bx = bx - s * amount
            elif move == "rise":
                by = by - s * amount
            else:  # push_in: near things grow a touch faster than far ones
                k = 1.0 + 0.03 * e * d
                bx, by = bw / 2 + (bx - bw / 2) / k, bh / 2 + (by - bh / 2) / k
            bx = np.clip(bx, bw / 2 - w / 2 - room_x, bw / 2 + w / 2 + room_x)
            by = np.clip(by, bh / 2 - h / 2 - room_y, bh / 2 + h / 2 + room_y)
            frame = cv2.remap(src, bx.astype(np.float32), by.astype(np.float32), cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_REFLECT)
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        proc.wait()
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg failed while writing the parallax clip")
    return dest
