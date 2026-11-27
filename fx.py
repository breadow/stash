"""Listening effects: nightcore, slowed, reverb, bass, radio, karaoke and friends, rendered with ffmpeg."""
import hashlib
import json
import os
import subprocess
import wave

from PyQt5.QtCore import QRunnable

import library as L

NOWIN = subprocess.CREATE_NO_WINDOW
FOLDER = L.DATA / "cache" / "fx"
IR = FOLDER / "room-v1.wav"
RATE = 44100
KEEP = 6  # rendered songs kept around, so flipping back and forth is instant

PLAIN = {"speed": 1.0, "pitch": 0, "follow": True, "reverb": 0, "bass": 0, "muffle": 0, "spin": 0, "radio": 0,
         "karaoke": 0}

# name -> changes from PLAIN. "follow" means pitch moves with speed, like a record played fast or slow.
PRESETS = [
    ("Normal", {}),
    ("Nightcore", {"speed": 1.25, "bass": 15}),
    ("Slowed", {"speed": 0.85}),
    ("Slowed + Reverb", {"speed": 0.82, "reverb": 50}),
    ("Vaporwave", {"speed": 0.78, "reverb": 45, "muffle": 22}),
    ("Bass boosted", {"bass": 70}),
    ("8D audio", {"spin": 55, "reverb": 25}),
    ("Lo-fi", {"speed": 0.95, "muffle": 48, "reverb": 15}),
    ("Muffled", {"muffle": 82, "reverb": 30}),
    ("Radio", {"radio": 70}),
    ("Karaoke", {"karaoke": 100}),
    ("Higher key", {"pitch": 3, "follow": False}),
]


def full(fx):
    out = dict(PLAIN)
    out.update({k: v for k, v in (fx or {}).items() if k in PLAIN})
    out["speed"] = round(min(1.6, max(0.5, float(out["speed"]))), 2)
    for k, lo, hi in (("pitch", -12, 12), ("reverb", 0, 100), ("bass", 0, 100), ("muffle", 0, 100), ("spin", 0, 100),
                      ("radio", 0, 100), ("karaoke", 0, 100)):
        out[k] = int(min(hi, max(lo, round(float(out[k])))))
    out["follow"] = bool(out["follow"])
    return out


def preset(name):
    return full(dict(next((v for n, v in PRESETS if n == name), {})))


def name_of(fx):
    fx = full(fx)
    return next((n for n, v in PRESETS if full(v) == fx), "Custom")


def is_plain(fx):
    return full(fx) == PLAIN


def tempo(fx):
    """How much faster the song runs. Positions in the rendered file are original / tempo."""
    return full(fx)["speed"]


def _room():
    """A soft stereo room for the reverb: decaying noise, highs dying faster than lows."""
    if IR.exists():
        return
    import numpy as np
    FOLDER.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7)
    n = int(RATE * 2.6)
    t = np.arange(n) / RATE
    chans = []
    for _ in range(2):  # different noise per ear is what makes it wide
        noise = rng.standard_normal(n)
        soft = np.convolve(noise, np.ones(9) / 9, mode="same")
        tail = soft * np.exp(-t * 2.6) + (noise - soft) * np.exp(-t * 6.5)
        tail[: int(RATE * 0.018)] = 0  # pre-delay
        ramp = int(RATE * 0.03)
        tail[int(RATE * 0.018): int(RATE * 0.018) + ramp] *= np.linspace(0, 1, ramp)
        chans.append(tail)
    data = np.stack(chans, axis=1)
    data /= np.sqrt((data ** 2).sum(axis=0)).max()  # unit energy, so wet is about as loud as dry
    data *= 0.9 / max(1e-9, np.abs(data).max()) if np.abs(data).max() > 0.9 else 1.0
    pcm = (data * 32767).astype("<i2")
    with wave.open(str(IR), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def graph(fx, hq=False):
    """ffmpeg filter graph from [0:a] (and the room on [1:a]) to [out].
    hq uses Rubber Band for pitch changes: better, but about 15x slower, so it's only for saved files."""
    fx = full(fx)
    chain = [f"aformat=sample_fmts=fltp:sample_rates={RATE}:channel_layouts=stereo"]
    speed = fx["speed"]
    ratio = (speed if fx["follow"] else 1.0) * 2 ** (fx["pitch"] / 12)
    if abs(ratio - speed) < 1e-4 and abs(speed - 1) > 1e-4:
        chain += [f"asetrate={RATE * speed:.2f}", f"aresample={RATE}"]  # pure record speed: cleanest
    elif abs(ratio - 1) > 1e-4 or abs(speed - 1) > 1e-4:
        if hq:
            chain.append(f"rubberband=tempo={speed:.4f}:pitch={ratio:.5f}:pitchq=quality:channels=together")
        else:  # shift by record speed, then stretch the time back
            if abs(ratio - 1) > 1e-4:
                chain += [f"asetrate={RATE * ratio:.2f}", f"aresample={RATE}"]
            left = speed / ratio
            while left < 0.5 or left > 2:  # one atempo only goes 0.5x to 2x
                step = 0.5 if left < 0.5 else 2.0
                chain.append(f"atempo={step}")
                left /= step
            chain.append(f"atempo={left:.5f}")
    parts = ["[0:a]" + ",".join(chain) + "[sp]"]
    last = "sp"
    if fx["karaoke"]:
        # The Nightcore FX extension's vocal remover: vocals usually sit dead centre, so the mid (L+R)/2 is taken out
        # of each ear on its own (the music keeps its stereo width), then the mid's low end goes back in so kick and
        # bass survive. Strength scales how much of the mid is removed.
        k = fx["karaoke"] / 100
        parts += ["[sp]asplit=2[k0][k1]",
                  f"[k0]pan=stereo|c0={1 - k / 2:.4f}*c0-{k / 2:.4f}*c1|c1={1 - k / 2:.4f}*c1-{k / 2:.4f}*c0[ks]",
                  f"[k1]pan=mono|c0=0.5*c0+0.5*c1,lowpass=f=150,lowpass=f=150,volume={k:.4f},"
                  "pan=stereo|c0=c0|c1=c0[kb]",
                  "[ks][kb]amix=inputs=2:weights='1 1':normalize=0[kar]"]
        last = "kar"
    chain = ["anull"]
    if fx["bass"]:
        chain.append(f"bass=g={fx['bass'] * 0.14:.2f}:f=95:w=0.7")
    if fx["muffle"]:
        cut = 20000 * (380 / 20000) ** (fx["muffle"] / 100)
        chain += [f"lowpass=f={cut:.0f}", f"lowpass=f={cut:.0f}"]
    if fx["radio"]:
        # a radio, not a phone: trimmed lows and highs, a little forward in the mids, mostly mono, evened out
        r = fx["radio"] / 100
        low, high = 20 * (320 / 20) ** r, 20000 * (4200 / 20000) ** r
        m = 0.35 * r  # how much each ear borrows from the other
        chain += [f"highpass=f={low:.0f}:poles=2", f"lowpass=f={high:.0f}:poles=2",
                  f"equalizer=f=1700:t=q:w=1.1:g={3.5 * r:.2f}",
                  f"pan=stereo|c0={1 - m:.3f}*c0+{m:.3f}*c1|c1={m:.3f}*c0+{1 - m:.3f}*c1",
                  f"acompressor=threshold={0.25 - 0.13 * r:.3f}:ratio={1 + 2.5 * r:.2f}:attack=8:release=120:makeup={1 + 0.6 * r:.2f}"]
    if fx["spin"]:
        # 8D: the whole song circles your head. It's folded to the middle first, or each side only gets louder and
        # quieter in place instead of moving.
        s = fx["spin"] / 100
        fold = 0.5 * min(1.0, 0.4 + s)
        chain += [f"pan=stereo|c0={1 - fold:.3f}*c0+{fold:.3f}*c1|c1={fold:.3f}*c0+{1 - fold:.3f}*c1",
                  f"apulsator=mode=sine:hz={0.06 + 0.16 * s:.3f}:amount={0.6 + 0.38 * s:.2f}:offset_l=0:offset_r=0.5",
                  f"volume={1 + 0.6 * s:.2f}"]  # panning costs loudness
    parts.append(f"[{last}]" + ",".join(chain) + "[pre]")
    last = "pre"
    if fx["reverb"]:
        wet = 0.9 * fx["reverb"] / 100
        dry = 1 - 0.3 * fx["reverb"] / 100
        parts += ["[pre]asplit[d][w]", "[1:a]aformat=sample_fmts=fltp:channel_layouts=stereo[ir]",
                  "[w][ir]afir=irnorm=-1[wv]", f"[d][wv]amix=inputs=2:weights='{dry:.3f} {wet:.3f}':normalize=0[mix]"]
        last = "mix"
    parts.append(f"[{last}]alimiter=limit=0.95:level=disabled[out]")
    return ";".join(parts)


def _ffmpeg(src, fx, args, hq=False):
    fx = full(fx)
    inputs = ["-i", str(src)]
    if fx["reverb"]:
        _room()
        inputs += ["-i", str(IR)]
    cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", graph(fx, hq), *args]
    r = subprocess.run(cmd, creationflags=NOWIN, timeout=300, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or "ffmpeg failed")


def cached(src, fx):
    st = os.stat(src)
    # the filter recipe itself is part of the key, so improving an effect never replays an old render of it
    key = json.dumps([str(src), st.st_mtime_ns, st.st_size, full(fx), graph(fx)], sort_keys=True)
    return FOLDER / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".wav")


def render(src, fx):
    """Listening copy (wav: quick to write, no quality lost). Returns its path."""
    out = cached(src, fx)
    if out.exists():
        os.utime(out)
        return out
    FOLDER.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(".part.wav")
    _ffmpeg(src, fx, ["-map", "[out]", "-c:a", "pcm_s16le", "-ar", str(RATE), str(part)])
    os.replace(part, out)
    tidy(keep=out)
    return out


def tidy(keep=None):
    old = sorted((f for f in FOLDER.glob("*.wav") if f != IR and f != keep), key=lambda f: f.stat().st_mtime, reverse=True)
    for f in old[KEEP - 1:]:
        try:
            f.unlink()
        except OSError:
            pass  # still open in the player


def export(src, fx, target, title=None):
    """Keepable mp3 with the effect baked in, cover and tags carried over."""
    args = ["-map", "[out]", "-map", "0:v?", "-c:v", "copy", "-disposition:v", "attached_pic",
            "-map_metadata", "0", "-id3v2_version", "3", "-c:a", "libmp3lame", "-b:a", "320k"]
    if title:
        args += ["-metadata", f"title={title}"]
    part = str(target) + ".part.mp3"
    _ffmpeg(src, fx, args + [part], hq=True)
    os.replace(part, target)


ORIGINALS = L.DATA / "originals"  # songs replaced by an edited version, kept so they can be put back


class ReplaceJob(QRunnable):
    """Renders the edited version of a song next to the cache; the window swaps the files once it's ready."""
    def __init__(self, path, fx, signals):
        super().__init__()
        self.path, self.fx, self.signals = path, full(fx), signals

    def run(self):
        FOLDER.mkdir(parents=True, exist_ok=True)
        tag = hashlib.sha1(f"{self.path}|{json.dumps(self.fx, sort_keys=True)}".encode()).hexdigest()[:16]
        out = FOLDER / f"replace-{tag}.mp3"
        try:
            export(self.path, self.fx, out)
            self.signals.replaced.emit(self.path, str(out), "")
        except Exception as e:
            self.signals.replaced.emit(self.path, "", str(e) or "ffmpeg failed")


class FxJob(QRunnable):
    def __init__(self, token, path, fx, signals):
        super().__init__()
        self.token, self.path, self.fx, self.signals = token, path, full(fx), signals

    def run(self):
        try:
            out, problem = str(render(self.path, self.fx)), ""
        except Exception as e:
            out, problem = "", str(e) or "ffmpeg failed"
        self.signals.fx.emit(self.token, self.path, out, problem)


class ExportJob(QRunnable):
    def __init__(self, path, fx, target, title, signals):
        super().__init__()
        self.path, self.fx, self.target, self.title, self.signals = path, full(fx), target, title, signals

    def run(self):
        try:
            export(self.path, self.fx, self.target, self.title)
            self.signals.exported.emit(str(self.target), "")
        except Exception as e:
            self.signals.exported.emit("", str(e) or "ffmpeg failed")
