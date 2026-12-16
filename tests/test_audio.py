import math
import struct
import wave

from instapro.analyse import audio


def test_lade_ton_resampelt_auf_16k_mono(tmp_path):
    datei = tmp_path / "ton.wav"
    with wave.open(str(datei), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        rahmen = b"".join(struct.pack("<hh", int(8000 * math.sin(i / 20)), 0) for i in range(44100))
        w.writeframes(rahmen)
    ton = audio.lade_ton(datei)
    assert ton.dtype.name == "float32"
    assert abs(ton.size - 16000) < 400                 # 1 s bei 16 kHz
    assert 0 < abs(ton).max() <= 1.0


def test_video_ohne_ton(tmp_path):
    import cv2
    import numpy as np
    datei = tmp_path / "stumm.mp4"
    w = cv2.VideoWriter(str(datei), cv2.VideoWriter_fourcc(*"mp4v"), 10, (64, 64))
    for _ in range(10):
        w.write(np.zeros((64, 64, 3), np.uint8))
    w.release()
    assert audio.lade_ton(datei).size == 0
    assert audio.transkribiere(datei) == []
