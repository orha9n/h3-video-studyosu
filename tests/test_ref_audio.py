"""Dışarıdan ses: rol, blok ve karakter eşleşmesi, prompt'a ekleme, sınırlar, ComfyUI grafiği ve arayüz."""

import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h3app import graphs, prompt_audit, ref_audio  # noqa: E402
from tests.test_prompt_audit import GOOD  # noqa: E402

# GOOD: <Subject 2> kadın (S1, Picture 2), <Subject 1> yaşlı adam (S2, Picture 1), <Subject 3> mekân (Picture 3)
PICS = {1: 1, 2: 2}
T, D = ref_audio.TIMBRE, ref_audio.DIALOGUE


def spec(name, role, char, block=0):
    return {"path": name, "role": role, "char": char, "block": block}


@pytest.fixture
def lengths(monkeypatch):
    table = {}
    monkeypatch.setattr(ref_audio, "duration", lambda p: table.get(os.path.basename(p), 4.0))
    return table


def tone(path, seconds):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=300:duration={seconds}", str(path)],
                   check=True)
    return str(path)


def test_timbre_and_dialogue_are_written_differently(lengths):
    items, errors, _ = ref_audio.plan([spec("adam.wav", T, 1), spec("kadin.wav", D, 2)], GOOD, 1, 10, PICS)
    assert errors == [] and [(i["subject"], i["speaker"]) for i in items] == [(1, "S2"), (2, "S1")]
    p = ref_audio.inject(GOOD, items)
    assert prompt_audit.audit(p, 10, 3)["errors"] == []
    assert "<Audio 1> is the voice-timbre reference for <Subject 1> (S2)." in p
    assert "<Audio 1>: reference - " in p and "<Audio 2>: partially_copy - " in p
    assert "[reference generation + audio reference + audio reuse]" in p
    # Kayıtla çelişen ses tarifi çıkar, replikler aynen kalır
    assert "answers in the voice of <Audio 1>: <d>[Turkish] İsterim kızım.</d>" in p and "gravelly" not in p
    assert "asks with the recorded voice of <Audio 2>: <d>[Turkish] Dede, çay ister misin?</d>" in p
    assert ref_audio.inject(p, items) == p and ref_audio.inject(GOOD, []) == GOOD


def test_voice_description_with_commas_and_missing_description(lengths):
    it = ref_audio.plan([spec("k.wav", T, 2)], GOOD, 1, 10, PICS)[0]
    p = GOOD.replace("in a soft, clear voice:", "in a thin, high-strung tenor voice with crisp, formal diction, in a tense half-whisper, her lips moving:")
    assert "asks in the voice of <Audio 1>, in a tense half-whisper, her lips moving: <d>" in ref_audio.inject(p, it)
    assert "asks, in the voice of <Audio 1>: <d>" in ref_audio.inject(GOOD.replace(" in a soft, clear voice", ""), it)


def test_long_video_rules(lengths):
    specs = [spec("tini.wav", T, 1), spec("b2.wav", D, 1, 2)]
    one = ref_audio.plan(specs, GOOD, 1, 10, PICS, many=True)[0]
    two = ref_audio.plan(specs, GOOD, 2, 10, PICS, many=True)[0]
    assert [i["role"] for i in one] == [T] and [i["role"] for i in two] == [D]      # hazır replik varken tını gereksiz
    assert any("blok numarası" in e for e in ref_audio.plan([spec("r.wav", D, 1)], GOOD, 1, 10, PICS, many=True)[1])
    silent = GOOD.replace("<Subject 1> (S2) answers in a deep, gravelly voice: <d>[Turkish] İsterim kızım.</d>", "He nods.")
    assert ref_audio.plan([spec("tini.wav", T, 1)], silent, 1, 10, PICS, many=True)[:2] == ([], [])     # susan blokta atlanır
    assert any("replik söylemiyor" in e for e in ref_audio.plan([spec("b1.wav", D, 1, 1)], silent, 1, 10, PICS, many=True)[1])


def test_length_and_count_limits(lengths):
    lengths.update({"uzun.wav": 9.0, "uzun2.wav": 8.0, "kisa.wav": 1.2, "tini.wav": 60.0})
    assert any("toplamı 17.0" in e for e in ref_audio.plan([spec("uzun.wav", D, 1), spec("uzun2.wav", D, 2)], GOOD, 1, 10, PICS)[1])
    items = ref_audio.plan([spec("kisa.wav", D, 1), spec("tini.wav", T, 2)], GOOD, 1, 10, PICS)[0]
    assert [i["use"] for i in items] == [2.0, 8.0]
    items = ref_audio.plan([spec("uzun.wav", D, 1), spec("tini.wav", T, 2)], GOOD, 1, 10, PICS)[0]
    assert sum(i["use"] for i in items) == 15.0
    assert any("en az 2" in e for e in ref_audio.plan([spec("kisa.wav", T, 1)], GOOD, 1, 10, PICS)[1])
    assert any("tek dosyada" in e for e in ref_audio.plan([spec("a.wav", D, 1), spec("b.wav", D, 1)], GOOD, 1, 10, PICS)[1])


def test_file_name_guess():
    names = ["Şevket Bey", "Komiser Hasan"]
    assert ref_audio.guess("/x/blok4_hasan.wav", names) == (D, 2, 4)
    assert ref_audio.guess("/x/şevket.mp3", names) == (T, 1, 0) and ref_audio.guess("ses.wav") == (T, 1, 0)


def test_prepare_makes_h3_ready_wav(tmp_path):
    src = tone(tmp_path / "a.wav", 1.2)
    out = ref_audio.prepare({"path": src, "use": 2.0}, str(tmp_path / "o.wav"))
    info = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels", "-of", "csv=p=0", out],
                          capture_output=True, text=True).stdout.strip()
    assert info == "32000,2" and abs(ref_audio.duration(out) - 2.0) < 0.05
    bad = tmp_path / "b.wav"
    bad.write_text("ses degil")
    with pytest.raises(ValueError):
        ref_audio.duration(str(bad))


def test_graph_connects_audio_in_order():
    g = graphs.build("pika", "p", 1, 1344, 768, 124, ref_images=["a.png"], ref_audios=["s1.wav", "s2.wav"])
    assert g["aud1"] == {"class_type": "LoadAudio", "inputs": {"audio": "s2.wav"}}
    assert g["cond"]["inputs"]["ref_audios.ref_audio_0"] == ["aud0", 0] and g["cond"]["inputs"]["audio_vae"] == ["vae_a", 0]
    assert not any(k.startswith("aud") for k in graphs.build("pika", "p", 1, 1344, 768, 124, ref_images=["a.png"]))
    with pytest.raises(ValueError):
        graphs.build("pika", "p", 1, 1344, 768, 124, ref_audios=["s.wav"])


def _run(ui, monkeypatch, tmp_path, audio, prompt=GOOD, long=False):
    img = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "referans.png")
    monkeypatch.setattr(ui, "FAKE", True)
    monkeypatch.setattr(ui.config, "OUTPUT_DIR", str(tmp_path / "out"))
    vid = str(tmp_path / "v.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=192x112:rate=24:duration=1", "-f", "lavfi",
                    "-i", "sine=duration=1", "-pix_fmt", "yuv420p", "-shortest", vid], check=True)
    monkeypatch.setenv("H3APP_FAKE_VIDEO", vid)
    roles = [{"role": "character", "name": ""}] * 2 + [{"role": ui.prompt_writer.ROLE_SCENE, "name": ""}]
    res = list(ui.config.RESOLUTIONS)[0]
    if long:
        text = f"=== BLOK 1 (10 sn) ===\n{prompt}\n\n=== BLOK 2 (10 sn) ===\n{prompt}"
        return list(ui._generate_long_job(text, "", [], "speech", None, False, ["pika"], res, 1, "f", [img] * 3, ref_roles=roles,
                                          audio=audio))[-1]
    return list(ui._generate_job(prompt, ["pika"], res, 10, 1, "f", "", [img] * 3, ref_roles=roles, review_on=False, audio=audio))[-1]


def test_generation_uses_audio_and_leaves_user_prompt_untouched(monkeypatch, tmp_path):
    from h3app import ui
    audio = [spec(tone(tmp_path / "tini.wav", 6), T, 1), spec(tone(tmp_path / "blok2.wav", 3), D, 2, 2)]
    out = _run(ui, monkeypatch, tmp_path, audio, long=True)
    log, state = out[0], out[-1]
    assert "Blok 1: <Audio 1> tini.wav (Karakter 1, ses tınısı)" in log and "blok2.wav (Karakter 2, hazır replik)" in log
    assert "❌" not in log
    assert state["blocks"][1]["prompt"] == GOOD and "voice-timbre" in state["blocks"][1]["sesli_prompt"]
    assert "partially_copy" not in state["blocks"][1]["sesli_prompt"] and "partially_copy" in state["blocks"][2]["sesli_prompt"]
    # Yenilemede alan boşsa ilk üretimin sesleri kullanılır
    log = list(ui._reroll_job(2, 9, "pika", "", "speech", None, False, state))[-1][0]
    assert "🎙️" in log and "blok2.wav" in log and "❌" not in log


def test_audio_problems_stop_before_generation(monkeypatch, tmp_path):
    from h3app import ui
    log = _run(ui, monkeypatch, tmp_path, [spec(tone(tmp_path / "k.wav", 1), T, 1)])[0]
    assert "❌ Üretim başlatılmadı, ses dosyalarında sorun var" in log and not ui._lock.locked()
    said = []
    assert ui._plan_audio([{"block": 1, "seconds": 10, "prompt": GOOD}], [spec("a.wav", T, 1)], [], 0, said.append) is None
    assert "referans görselle" in said[0]


def test_values_reach_the_job_through_both_wrappers():
    from h3app import ui
    seen = {}

    def job(a, roles, b, audio=None):
        seen.update(a=a, roles=roles, b=b, audio=audio)
        yield 1
    state, n, m = object(), ui.config.MAX_AUDIO_FILES, ui.config.MAX_REF_IMAGES
    fn, inputs = ui._with_audio(*ui._live_roles(job, ["a", state, "b"], state, ["r"] * (2 * m)), ["x"] * (1 + 3 * n))
    vals = ["A", *["character"] * m, *["Ad"] * m, "B", ["ses.wav"], *[D] * n, *[2] * n, *[4] * n]
    assert len(vals) == len(inputs) and list(fn(*vals)) == [1]
    assert (seen["a"], seen["b"], seen["roles"][0]["name"]) == ("A", "B", "Ad") and seen["audio"] == [spec("ses.wav", D, 2, 4)]
