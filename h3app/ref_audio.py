"""Dışarıdan ses: her dosyanın bir rolü vardır (rehber: ref-en.txt 2.4, 4.2 ve 5.4).

- Ses tınısı  : yalnızca ses rengi ve konuşma tarzı alınır; replikleri H3 söyler. Kayıttaki sözler önemsizdir.
- Hazır replik: kayıttaki konuşma, karakterin o bloktaki sesi olarak kullanılır; sözler prompt'taki replikle aynı olmalıdır.

Kullanıcının prompt'u değişmez: <Audio N> tanımları üretim anında `inject` ile eklenir. H3 sınırı: üretim (blok) başına
en fazla 3 kayıt, her biri 2-15 sn, toplam 15 sn."""

import os
import re
import subprocess

from . import prompt_audit

TIMBRE, DIALOGUE = "tini", "replik"
ROLE_TR = {TIMBRE: "ses tınısı", DIALOGUE: "hazır replik"}
MAX_PER_BLOCK, MIN_SEC, MAX_TOTAL_SEC = 3, 2.0, 15.0
TIMBRE_SEC = 8.0            # tını için bu kadarı yeter; kalan süre hazır repliklere kalsın
EXTENSIONS = (".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".opus", ".webm")

# '... in a hoarse, low baritone voice with a tired nasal edge, at a weary pace' → kayıtla çelişen ses tarifi
_VOICE_RE = re.compile(r"\bin (?:the same |a |an )[^.<:]{0,90}?\bvoice\b(?: with [^.<:]*?(?=, (?:in|at|now|suddenly|his|her|"
                       r"their|dry|hopeful|and|quiet|loud|slow|fast)\b|[.:]|\s*$))?")


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True, timeout=60)
    try:
        return float(r.stdout.strip())
    except ValueError:
        raise ValueError(f"ses dosyası okunamadı: {os.path.basename(path)}")


def guess(path, names=()):
    """Dosya adından ilk tahmin: 'blok4_hasan.wav' → hazır replik, blok 4, adı geçen karakter. (rol, karakter, blok)"""
    stem = os.path.splitext(os.path.basename(path))[0].casefold()
    block = re.search(r"blo[kc]k?[ _-]*(\d+)", stem)
    char = next((i for i, n in enumerate(names, 1) if n and any(
        len(w) > 2 and w.casefold() in stem for w in re.findall(r"\w+", n))), 1)
    return (DIALOGUE if block or "replik" in stem else TIMBRE), char, int(block.group(1)) if block else 0


def speakers(prompt):
    """{özne no: 'S1'}: bu prompt'ta gerçekten replik söyleyen özneler."""
    desc = prompt_audit.sections(prompt).get("detailed_description:", "")
    masked, out, last = prompt_audit._mask(desc), {}, 0
    owner = {int(s): int(n) for n, s in re.findall(r"<Subject (\d+)>\s*\(S(\d+)\)", masked)}
    for d in re.finditer(r"<d>.*?</d>", desc, re.S):
        for s in prompt_audit._speaker_of(masked[last:d.start()]):
            if s in owner:
                out.setdefault(owner[s], f"S{s}")
        last = d.end()
    return out


def _subject_for(prompt, picture):
    defs = prompt_audit._definitions(prompt_audit.sections(prompt).get("subject_definitions:"))
    hits = [n for n, t in defs.items() if re.search(rf"<Picture {picture}>", t) and prompt_audit._kind(t) == "char"]
    return hits[0] if len(hits) == 1 else None


def plan(specs, prompt, block, seconds, pictures, many=False):
    """Bu blokta kullanılacak kayıtlar. specs: [{'path','role','char','block'}] (block 0: karakterin konuştuğu her blok);
    pictures: {karakter no: görsel no}. ([{'path','role','char','subject','speaker','start_sec'...}], hatalar, notlar)."""
    items, errors, notes = [], [], []
    talking = speakers(prompt)
    tag = f"Blok {block}: " if many else ""
    for sp in specs or []:
        if sp["block"] not in (0, block):
            continue
        name = os.path.basename(sp["path"])
        pic = pictures.get(sp["char"])
        subject = _subject_for(prompt, pic) if pic else None
        if subject not in talking:
            if sp["block"] == block or (sp["role"] == DIALOGUE and not many):
                errors.append(f"{tag}{name}: Karakter {sp['char']} bu prompt'ta replik söylemiyor.")
            continue
        if sp["role"] == DIALOGUE and many and not sp["block"]:
            errors.append(f"{name}: hazır replik için blok numarası seçin.")
            continue
        items.append({**sp, "subject": subject, "speaker": talking[subject], "sec": duration(sp["path"])})
    spoken = {i["subject"] for i in items if i["role"] == DIALOGUE}
    items = [i for i in items if i["role"] == DIALOGUE or i["subject"] not in spoken]     # kayıt varsa tını gereksiz
    for role in (DIALOGUE, TIMBRE):
        subs = [i["subject"] for i in items if i["role"] == role]
        if len(subs) != len(set(subs)):
            errors.append(f"{tag}aynı karakter için birden çok {ROLE_TR[role]} dosyası var; tek dosyada birleştirin.")
    if len(items) > MAX_PER_BLOCK:
        errors.append(f"{tag}en fazla {MAX_PER_BLOCK} ses dosyası kullanılabilir ({len(items)} var).")
    used = 0.0
    for i in items:
        if i["role"] == DIALOGUE:
            i["use"] = max(MIN_SEC, i["sec"])
            used += i["use"]
            if i["sec"] > seconds:
                errors.append(f"{tag}{os.path.basename(i['path'])} {i['sec']:.1f} sn; video {seconds:g} sn.")
    if used > MAX_TOTAL_SEC:
        errors.append(f"{tag}hazır repliklerin toplamı {used:.1f} sn; sınır {MAX_TOTAL_SEC:g} sn. Baştaki ve sondaki sessizliği kırpın.")
    timbres = [i for i in items if i["role"] == TIMBRE]
    share = (MAX_TOTAL_SEC - used) / len(timbres) if timbres else 0
    for i in timbres:
        if i["sec"] < MIN_SEC:
            errors.append(f"{os.path.basename(i['path'])}: ses tınısı örneği en az {MIN_SEC:g} sn olmalı.")
        i["use"] = min(i["sec"], TIMBRE_SEC, share)
    if timbres and MIN_SEC > share >= 0 and not errors:
        notes.append(f"{tag}süre sınırı dolduğu için ses tınısı örnekleri bu blokta kullanılmadı.")
        items = [i for i in items if i["role"] == DIALOGUE]
    return items, list(dict.fromkeys(errors)), notes


def _append(prompt, field, text, sep="\n"):
    body = prompt_audit.sections(prompt)[field]
    return prompt.replace(body, body + sep + text, 1)


def inject(prompt, items):
    """Kayıtları rehbere göre prompt'a yazar. Prompt'ta zaten <Audio N> varsa kullanıcı kendisi yazmıştır; dokunulmaz."""
    if not items or "<Audio " in prompt:
        return prompt
    types = ["audio reuse" if i["role"] == DIALOGUE else "audio reference" for i in items]
    summary = prompt_audit.sections(prompt)["summary:"]
    m = re.match(r"\[([^\]]*)\]\s*", summary)
    have = [t.strip() for t in m.group(1).split("+")] if m else ["reference generation"]
    head = "[" + " + ".join(dict.fromkeys(have + types)) + "] "
    lines = [f"<Audio {j}> is the recorded dialogue of <Subject {i['subject']}> ({i['speaker']}), reused as that character's spoken voice."
             if i["role"] == DIALOGUE else f"<Audio {j}> is the voice-timbre reference for <Subject {i['subject']}> ({i['speaker']})."
             for j, i in enumerate(items, 1)]
    told = [f"The spoken lines of <Subject {i['subject']}> come from the recording <Audio {j}>." if i["role"] == DIALOGUE
            else f"<Subject {i['subject']}> speaks in the vocal timbre of <Audio {j}>." for j, i in enumerate(items, 1)]
    prompt = prompt.replace(summary, head + summary[m.end() if m else 0:] + " " + " ".join(told), 1)
    prompt = _append(prompt, "subject_definitions:", "\n".join(lines))
    prompt = _append(prompt, "retention_analysis:", "\n".join(
        f"<Audio {j}>: partially_copy - the recorded words, voice and delivery are reused as the dialogue of <Subject {i['subject']}>, "
        "while new room ambience and action sounds are added around them." if i["role"] == DIALOGUE else
        f"<Audio {j}>: reference - <Subject {i['subject']}> follows its vocal timbre and delivery without copying the original "
        "signal or its words." for j, i in enumerate(items, 1)))
    by_speaker = {i["speaker"]: (j, i["role"]) for j, i in enumerate(items, 1)}
    desc = prompt_audit.sections(prompt)["detailed_description:"]
    masked, out, last = prompt_audit._mask(desc), [], 0
    for d in re.finditer(r"<d>.*?</d>", desc, re.S):
        lead = desc[last:d.start()]
        ids = prompt_audit._speaker_of(masked[last:d.start()])
        hit = by_speaker.get(f"S{ids[0]}") if len(ids) == 1 else None
        if hit:
            how = f"with the recorded voice of <Audio {hit[0]}>" if hit[1] == DIALOGUE else f"in the voice of <Audio {hit[0]}>"
            voices = list(_VOICE_RE.finditer(lead))
            if voices:
                lead = lead[:voices[-1].start()] + how + lead[voices[-1].end():]
            else:
                body = lead.rstrip()
                colon = body.endswith(":")
                lead = (body[:-1] if colon else body).rstrip(" ,") + ", " + how + (": " if colon else ", ")
        out += [lead, d.group(0)]
        last = d.end()
    return prompt.replace(desc, "".join(out) + desc[last:], 1)


def prepare(item, dest):
    """Kaydı H3'ün ses biçimine çevirir (32 kHz stereo wav); kısa replikler sessizlikle 2 sn'ye tamamlanır."""
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", item["path"], "-vn", "-af",
                    f"apad=whole_dur={MIN_SEC}", "-t", f"{item['use']:.3f}", "-ar", "32000", "-ac", "2", dest],
                   check=True, timeout=120)
    return dest
