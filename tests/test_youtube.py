"""YouTube downloads with a fake yt-dlp: queue, finishing as Movie/Video/Audio, CSV, retries, notes -> Unsorted."""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from app import activity, config, naming, processor, youtube
from test_flow import FakeQB, NoSubs, cfg_for, env  # noqa: F401


@pytest.fixture
def cfg(tmp_path):
    c = cfg_for(FakeQB(tmp_path))
    c["youtube"] = {**config.DEFAULTS["youtube"], "pause_seconds": 0}
    c["subtitle_languages"] = ["en"]
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    os.makedirs(c["folders"]["temp"], exist_ok=True)
    return c


def test_guess_movie_from_youtube_titles():
    g = youtube.guess_movie
    assert g("Yavanika (1982) | Malayalam Full Movie | Mammootty") == {"title": "Yavanika", "year": 1982, "language": "Malayalam", "sure": True}
    assert g("Yavanika Full Movie | 4K Remastered | English Subtitles | Bharat Gopi")["language"] is None
    assert g("Kireedam (1989) Malayalam Full Movie - Mohanlal")["title"] == "Kireedam"
    assert g("Boeing Boeing | Mohanlal Comedy Full Movie")["title"] == "Boeing Boeing"
    # clickbait titles: the name in capitals, else not sure (left for you to type)
    assert g("Liam Neeson In DEADLY SHADOWS | A Secret Agent Uncovers a Deadly Conspiracy |Hollywood Action Movie!")["title"] == "Deadly Shadows"
    assert g("THORNFALL (2026)Scott Adkins x Tony Jaa | THORNFALL (2026)") == {"title": "Thornfall", "year": 2026, "language": None, "sure": True}
    assert g("THE PUNISHMENT: Jason Statham Best Action Movie | Full English Movie HD")["title"] == "The Punishment"
    d = g("Allu Arjun | New (2026) Released South Indian Movie Dubbed In Hindi | South Thriller Action Movie")
    assert d["sure"] is False and d["language"] is None
    assert g("\U0001F525 This Action Movie Will Make Your Heart Race! He Hunts a Gang of Killers | English")["sure"] is False


def test_video_id_and_links():
    assert youtube.video_id("https://youtu.be/dhIHm7EvOZ4?t=3") == "dhIHm7EvOZ4"
    assert youtube.video_id("https://www.youtube.com/watch?v=dhIHm7EvOZ4&list=PL1") == "dhIHm7EvOZ4"
    assert youtube.video_id("https://www.youtube.com/shorts/dhIHm7EvOZ4") == "dhIHm7EvOZ4"
    assert youtube.is_link("https://vimeo.com/1") and not youtube.is_link("yavanika")


SHEET = """Title (click to watch),Year,Genre,Director,Starring,Runtime,Quality,Era,Channel,Views (Dec 2026),Note,YouTube link
Yavanika,1982,Mystery,K. G. George,"Bharath Gopi, Mammootty",2:27:08,4K,Classic (pre-1990),Matinee Now,"865,322",,https://www.youtube.com/watch?v=dhIHm7EvOZ4
Panchavadi Palam,1984,Satire,K. G. George,x,2:10:43,,Classic,Sree Movies,1,,https://www.youtube.com/watch?v=PETupH0t9TY
Again,1984,Satire,x,x,1,,x,x,1,,https://youtu.be/PETupH0t9TY
No Link,1990,x,x,x,1,,x,x,1,,not a link
Old Film,1975,x,x,x,1,,x,x,1,,https://www.youtube.com/watch?v=AAAAAAAAAAA
Have It,2001,x,x,x,1,,x,x,1,,https://www.youtube.com/watch?v=BBBBBBBBBBB
"""


def test_csv_from_the_sheet(cfg, tmp_path):
    with open(youtube.archive_file(), "w") as f:
        f.write("youtube AAAAAAAAAAA\n")
    activity.library_add(str(tmp_path / "completed/Movies/Malayalam/Have It (2001)/Have It (2001).mkv"))
    rows = youtube.parse_csv(SHEET)
    st = {r["title"]: r["status"] for r in rows}
    assert st == {"Yavanika": "ready", "Panchavadi Palam": "ready", "Again": "duplicate", "No Link": "bad link",
                  "Old Film": "already downloaded", "Have It": "in library"}
    y = rows[0]
    assert (y["year"], y["mode"], y["quality"], y["video_id"]) == (1982, "movie", "4K", "dhIHm7EvOZ4")


def test_csv_pasted_tab_rows_and_no_header():
    rows = youtube.parse_csv("Title\tYouTube link\tMode\nSong\thttps://youtu.be/dhIHm7EvOZ4\taudio\n")
    assert rows[0]["mode"] == "audio" and rows[0]["status"] == "ready"
    rows = youtube.parse_csv("Yavanika,https://youtu.be/dhIHm7EvOZ4\n")
    assert rows[0]["title"] == "Yavanika" and rows[0]["url"].startswith("https://")


def test_build_args_per_mode_and_cookies(cfg, tmp_path):
    j = {"id": 1, "url": "https://youtu.be/x", "mode": "movie", "opts": {"quality": "720"}}
    a = youtube.build_args(j, cfg, "/w")
    assert "bv*[height<=720]+ba/b[height<=720]/bv*+ba/b" in a and "--write-subs" in a and "mkv" in a
    assert "--download-archive" in a and a[-1] == "https://youtu.be/x"
    a = youtube.build_args({**j, "mode": "audio", "opts": {}}, cfg, "/w")
    assert "-x" in a and "mp3" in a and "--split-chapters" in a and "--write-subs" not in a
    assert "--cookies" not in youtube._cmd([])
    open(youtube.cookies_file(), "w").write("x")
    assert "--cookies" in youtube._cmd([])


def _fake_ytdlp(monkeypatch, files=(), rc=0, out=""):
    """Replace yt-dlp with a tiny script that writes `files` into the job's folder and prints like yt-dlp."""
    def cmd(args):
        o = args[args.index("-o") + 1]
        work = os.path.dirname(o)
        code = f"""
import os, sys
work = {work!r}
for name, size in {list(files)!r}:
    p = os.path.join(work, name); os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").write(b"x" * size)
print("SCANARRINFO|" + '{{"id": "dhIHm7EvOZ4", "title": "Yavanika (1982) | Malayalam Full Movie", "channel": "Matinee Now", "upload_date": "20230105"}}')
print("SCANARR| 50.0%| 1.2MiB/s| 00:10")
for name, size in {list(files)!r}:
    if not name.endswith(".srt") and "chapters" not in name:
        print("SCANARRFILE|" + os.path.join(work, name))
print({out!r})
sys.exit({rc})
"""
        return [sys.executable, "-c", code]
    monkeypatch.setattr(youtube, "_cmd", cmd)


def test_movie_download_goes_to_unsorted_with_note_then_gets_filed(cfg, tmp_path, monkeypatch):
    _fake_ytdlp(monkeypatch, [("Yavanika [dhIHm7EvOZ4].mkv", 3000), ("Yavanika [dhIHm7EvOZ4].en.srt", 50)])
    jid = youtube.add([{"url": "https://www.youtube.com/watch?v=dhIHm7EvOZ4", "mode": "movie", "title": "Yavanika",
                        "year": 1982, "language": "Malayalam"}])[0]
    youtube._run(activity.yt_get(jid), cfg)
    j = activity.yt_get(jid)
    assert j["status"] == "done", j["error"]
    un = tmp_path / "completed/Unsorted"
    assert sorted(os.listdir(un)) == ["Yavanika (1982).en.srt", "Yavanika (1982).mkv", "Yavanika (1982).mkv.scanarr.json"]
    note = json.loads((un / "Yavanika (1982).mkv.scanarr.json").read_text())
    assert note["title"] == "Yavanika" and note["year"] == 1982 and "youtube.com" in note["source"]
    assert not os.listdir(tmp_path / "temp/YouTube")                       # job folder cleaned up
    for n in os.listdir(un):
        os.utime(un / n, (1, 1))
    monkeypatch.setattr(processor, "MIN_VIDEO", 1)
    assert processor.unsorted_pass(NoSubs(), type("T", (), {"key": ""})(), cfg) == 1
    d = tmp_path / "completed/Movies/Malayalam/Yavanika (1982)"
    assert sorted(os.listdir(d)) == ["Yavanika (1982).en.srt", "Yavanika (1982).mkv", "Yavanika (1982).nfo"]
    assert os.listdir(un) == []


def test_video_download_to_channel_folder(cfg, tmp_path, monkeypatch):
    _fake_ytdlp(monkeypatch, [("t [dhIHm7EvOZ4].mkv", 3000)])
    jid = youtube.add([{"url": "https://youtu.be/dhIHm7EvOZ4", "mode": "video", "channel": "Matinee Now"}])[0]
    youtube._run(activity.yt_get(jid), cfg)
    d = tmp_path / "completed/YouTube/Matinee Now"
    names = sorted(os.listdir(d))
    assert names[0].endswith("[dhIHm7EvOZ4].mkv") and names[1].endswith(".nfo")
    assert "<premiered>2023-01-05</premiered>" in (d / names[1]).read_text()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_audio_chapters_are_tagged_tracks(cfg, tmp_path, monkeypatch):
    src = tmp_path / "tone.mp3"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=1", str(src)], check=True)
    data = src.read_bytes()

    def cmd(args):
        work = os.path.dirname(args[args.index("-o") + 1])
        code = f"""
import os
work = {work!r}; data = {data!r}
os.makedirs(os.path.join(work, "chapters"), exist_ok=True)
for n, name in enumerate(["Song One", "Song Two"], 1):
    open(os.path.join(work, "chapters", f"{{n:03d}} - {{name}}.mp3"), "wb").write(data)
open(os.path.join(work, "Jukebox [dhIHm7EvOZ4].mp3"), "wb").write(data)
print("SCANARRFILE|" + os.path.join(work, "Jukebox [dhIHm7EvOZ4].mp3"))
"""
        return [sys.executable, "-c", code]
    monkeypatch.setattr(youtube, "_cmd", cmd)
    jid = youtube.add([{"url": "https://youtu.be/dhIHm7EvOZ4", "mode": "audio", "artist": "M. B. Sreenivasan", "album": "Yavanika (1982)"}])[0]
    youtube._run(activity.yt_get(jid), cfg)
    d = tmp_path / "completed/Music/M. B. Sreenivasan/Yavanika (1982)"
    assert sorted(os.listdir(d)) == ["01 - Song One.mp3", "02 - Song Two.mp3"]
    probe = subprocess.run(["ffprobe", "-loglevel", "error", "-show_entries", "format_tags", "-of", "json", str(d / "02 - Song Two.mp3")],
                           capture_output=True, text=True).stdout
    tags = {k.lower(): v for k, v in json.loads(probe)["format"]["tags"].items()}
    assert tags["artist"] == "M. B. Sreenivasan" and tags["album"] == "Yavanika (1982)" and tags["title"] == "Song Two"


def test_bot_check_retries_later_then_fails(cfg, monkeypatch):
    _fake_ytdlp(monkeypatch, rc=1, out="ERROR: [youtube] dhIHm7EvOZ4: Sign in to confirm you're not a bot")
    jid = youtube.add([{"url": "https://youtu.be/dhIHm7EvOZ4", "mode": "video"}])[0]
    youtube._run(activity.yt_get(jid), cfg)
    j = activity.yt_get(jid)
    assert j["status"] == "queued" and j["attempts"] == 1 and j["next_try"] > time.time() + 3000 and "bot" in j["error"]
    assert activity.yt_next() is None                                        # waits its hour
    for _ in range(2):
        youtube._run(activity.yt_get(jid), cfg)
    assert activity.yt_get(jid)["status"] == "failed"
    assert youtube.retry(jid) and activity.yt_get(jid)["status"] == "queued"


def test_already_downloaded_is_skipped(cfg, monkeypatch):
    with open(youtube.archive_file(), "w") as f:
        f.write("youtube dhIHm7EvOZ4\n")
    _fake_ytdlp(monkeypatch)                                                 # makes no file, like yt-dlp's archive skip
    jid = youtube.add([{"url": "https://youtu.be/dhIHm7EvOZ4", "mode": "video"}])[0]
    youtube._run(activity.yt_get(jid), cfg)
    j = activity.yt_get(jid)
    assert j["status"] == "skipped" and "already" in j["error"]


def test_guards_and_clear_log(cfg, monkeypatch):
    from app import folderguard
    folderguard._status["lost"] = ["completed"]
    try:
        assert "missing" in youtube._blocked(cfg)
    finally:
        folderguard._status["lost"] = []
    cfg["disk_guard_gb"] = 10 ** 9
    assert "free in Temp" in youtube._blocked(cfg)
    a = youtube.add([{"url": "https://youtu.be/AAAAAAAAAAA", "mode": "video"}])[0]
    b = youtube.add([{"url": "https://youtu.be/BBBBBBBBBBB", "mode": "video"}])[0]
    activity.yt_update(a, status="done")
    activity.clear_history()
    assert activity.yt_get(a) is None and activity.yt_get(b)["status"] == "queued"


def test_why_messages():
    assert "private" in youtube._why("ERROR: [youtube] x: Private video. Sign in")
    assert youtube._why("blah\nERROR: [generic] Unsupported URL: https://x") == "Unsupported URL: https://x"


def test_nfo_keeps_original_name():
    assert "<originalfilename>Film.2021.1080p.mkv</originalfilename>" in naming.movie_nfo({"title": "Film", "release": "Film.2021.1080p.mkv"})
