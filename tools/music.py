"""
Music by mood: "something rocky", "some romantic", "play lofi".

Spotify's search looks for words, not moods. Asked for "lofi" it gives a song called "Lofi Lovee", asked for "rock"
it gives "Rockstar" and "Rockabye", and its playlists are whatever a stranger gave that name. So the songs are chosen
here: known ones for the common moods, the model's pick for the rest. They are looked up by title and artist, queued
together, and remembered in ~/.alfred/music.json, so asking a second time costs no searching. After playing, a few more
of the same kind are added in the background. (Told what the user usually listens to, the model called Starboy jazz.)
"""
import json
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

STORE = Path.home() / ".alfred" / "music.json"
_API = "https://api.spotify.com/v1/"
_QUEUE = 20
_MORE_AFTER = 2 * 86400         # how often a mood gets fresh songs
_AT_MOST = 80                   # songs kept for one mood
_lock = threading.RLock()

# mood: (how he says it, what it is called, songs)
MOODS = {
    "lofi": ("some lofi", r"lo[\s-]?fi|low[\s-]?fi|lofy|loafy", """Tum Tak - Lofi Flip|Deepanshu Ruhela; Dil Ibaadat - Lofi Flip|Deepanshu Ruhela; Apna Bana Le - Lofi Mix|Deepanshu Ruhela; Ve Kamleya - LoFi|Deepanshu Ruhela;
        Iktara - Lofi Flip|VIBIE; Hawayein - Lofi Flip|VIBIE; Saibo - Lofi Flip|VIBIE; Jeena Jeena - Lofi Flip|VIBIE; Woh Lamhe Woh Baatein - Lofi Flip|VIBIE; Snowman|WYS; Lavender|Kupla; death bed (coffee for your head)|Powfu;
        Places|ENRA; A Better Place|Project AER; bridge to my heart|Blue Wednesday"""),
    "rock": ("some rock", r"rock(?:y|ing|s)?(?: (?:and|n|&) roll)?|hard rock", """Do I Wanna Know?|Arctic Monkeys; Smells Like Teen Spirit|Nirvana; In the End|Linkin Park; Numb|Linkin Park; We Will Rock You|Queen; Thunderstruck|AC/DC;
        Back In Black|AC/DC; Sweet Child O' Mine|Guns N' Roses; Livin' On A Prayer|Bon Jovi; Saadda Haq|Mohit Chauhan; Rock On!!|Farhan Akhtar; Choo Lo|The Local Train; Aaoge Tum Kabhi|The Local Train; Believer|Imagine Dragons;
        Boulevard of Broken Dreams|Green Day; Sayonee|Junoon; Zinda|Siddharth Mahadevan; Elephant|Tame Impala"""),
    "romantic": ("something romantic", r"romantic|romance|love|lovey dovey|pyaar(?: wale| bhare)?", """Raabta|Arijit Singh; Tum Hi Ho|Arijit Singh; Tere Liye|Atif Aslam; Jeene Laga Hoon|Atif Aslam; Tu Jaane Na|Atif Aslam; Tum Se Hi|Mohit Chauhan;
        Pehla Nasha|Udit Narayan; Kesariya|Arijit Singh; Raataan Lambiyan|Jubin Nautiyal; Zara Sa|KK; Perfect|Ed Sheeran; Until I Found You|Stephen Sanchez; Jo Tum Mere Ho|Anuv Jain; Samjhawan|Arijit Singh; I Wanna Be Yours|Arctic Monkeys;
        Tum Ho|Mohit Chauhan; Main Rang Sharbaton Ka|Atif Aslam"""),
    "sad": ("something sad", r"sad|heart\s?broken|break\s?up|crying|emotional|melancholy|melancholic|dard bhare", """Channa Mereya|Arijit Singh; Agar Tum Saath Ho|Arijit Singh; Tum Hi Aana|Jubin Nautiyal; Tujhe Kitna Chahne Lage|Arijit Singh; Bekhayali|Sachet Tandon;
        Aadat|Atif Aslam; Husn|Anuv Jain; Let Me Down Slowly|Alec Benjamin; Someone Like You|Adele; Fix You|Coldplay; Phir Le Aya Dil|Arijit Singh; Alvida|KK; Nafrat|Darshan Raval; Kabira|Arijit Singh"""),
    "happy": ("something cheerful", r"happy|cheerful|feel[\s-]?good|upbeat|fun|good mood|joyful", """Ilahi|Arijit Singh; Love You Zindagi|Jasleen Royal; Matargashti|Mohit Chauhan; Gallan Goodiyaan|Farhan Akhtar; Senorita|Farhan Akhtar; Badtameez Dil|Benny Dayal; Ude Dil Befikre|Benny Dayal;
        Happy|Pharrell Williams; Can't Stop the Feeling!|Justin Timberlake; Uptown Funk|Bruno Mars; Viva La Vida|Coldplay; Walking On Sunshine|Katrina & The Waves; A Sky Full of Stars|Coldplay"""),
    "party": ("some party songs", r"party|dance|dancing|club|dj", """Party All Night|Yo Yo Honey Singh; Kala Chashma|Badshah; Badtameez Dil|Benny Dayal; Kar Gayi Chull|Badshah; Abhi Toh Party Shuru Hui Hai|Badshah; Blue Eyes|Yo Yo Honey Singh; Lungi Dance|Yo Yo Honey Singh;
        Tauba Tauba|Karan Aujla; Balam Pichkari|Vishal Dadlani; Cheap Thrills|Sia; Uptown Funk|Bruno Mars; On The Floor|Jennifer Lopez; Afghan Jalebi|Pritam; Naatu Naatu|Rahul Sipligunj"""),
    "energetic": ("something with energy", r"work\s?out|gym|energetic|energy|pump(?:ed)?(?: up)?|motivation(?:al)?|motivated|running|exercise|hype|angry|power(?:ful)?", """Till I Collapse|Eminem; Lose Yourself|Eminem; Stronger|Kanye West; Eye of the Tiger|Survivor; Zinda|Siddharth Mahadevan;
        Dangal|Daler Mehndi; Believer|Imagine Dragons; Remember the Name|Fort Minor; Can't Hold Us|Macklemore; Kar Har Maidaan Fateh|Sukhwinder Singh; Malhari|Vishal Dadlani; Chak De India|Sukhwinder Singh; Beast Mode|Anirudh Ravichander; Jadal Zamana|Anirudh Ravichander"""),
    "chill": ("something easy", r"chill(?:ed|ing|out)?|relax(?:ing|ed)?|calm(?:ing)?|sooth(?:ing|e)|peaceful|soft|easy|gentle|comfort(?:ing)?|mellow|quiet|soft comforting", """Baarishein|Anuv Jain; Co2|Prateek Kuhad; Kasoor|Prateek Kuhad; Iktara|Kavita Seth; Kho Gaye Hum Kahan|Jasleen Royal;
        Phir Se Ud Chala|Mohit Chauhan; Kun Faya Kun|A.R. Rahman; Sunflower|Post Malone; Yellow|Coldplay; The Less I Know The Better|Tame Impala; Coffee|beabadoobee; Sweater Weather|The Neighbourhood; Apocalypse|Cigarettes After Sex; Ilahi|Arijit Singh"""),
    "focus": ("something to work to", r"focus(?:ing|ed)?|stud(?:y|ying)|concentrat(?:e|ion|ing)|cod(?:e|ing)|work(?:ing)?|reading|instrumental|ambient", """Time|Hans Zimmer; Cornfield Chase|Hans Zimmer; Experience|Ludovico Einaudi; Nuvole Bianche|Ludovico Einaudi; River Flows In You|Yiruma; Snowman|WYS; Lavender|Kupla;
        Weightless|Marconi Union; Places|ENRA; A Better Place|Project AER; bridge to my heart|Blue Wednesday; As Time Goes By|Ivylake; Berlin|Sebastian Kamae"""),
    "sleep": ("something to sleep to", r"sleep(?:ing|y)?|bed\s?time|lullaby|night time", """Weightless|Marconi Union; River Flows In You|Yiruma; Nuvole Bianche|Ludovico Einaudi; Clair de Lune|Claude Debussy; Snowman|WYS; Lavender|Kupla; Places|ENRA; Experience|Ludovico Einaudi; Cornfield Chase|Hans Zimmer"""),
    "devotional": ("something devotional", r"devotional|bhajans?|bhakti|spiritual|god|prayer|religious", """Shree Hanuman Chalisa|Hariharan; Achyutam Keshavam|Vikram Hazra; Shiv Tandav Stotram|Shankar Mahadevan; Kun Faya Kun|A.R. Rahman; Arziyan|Javed Ali; Khwaja Mere Khwaja|A.R. Rahman; Namo Namo|Amit Trivedi;
        Deva Shree Ganesha|Ajay Gogavale; Bolo Har Har Har|Mithoon"""),
    "rainy": ("something for the rain", r"rain(?:y)?(?: day)?|monsoon|baarish|barish", """Baarishein|Anuv Jain; Barso Re|Shreya Ghoshal; Baarish|Mohammed Irfan; Phir Se Ud Chala|Mohit Chauhan; Tum Se Hi|Mohit Chauhan; Rimjhim Gire Sawan|Kishore Kumar; Iktara|Kavita Seth; Zara Zara|Bombay Jayashri; Co2|Prateek Kuhad"""),
}
_SAID = {mood: re.compile(rf"(?:{words})") for mood, (_, words, _) in MOODS.items()}
# On their own these are more likely the name of a song: "play happy", "play party"
_ALSO_TITLES = re.compile(r"happy|love|fun|power|energy|stronger|god|rain|sleep|running|dance|work|easy|soft|calm|crying|quiet|breakup|numb|angry|party|prayer|gym|comfort")
_LANGUAGES = r"hindi|english|kannada|tamil|telugu|malayalam|punjabi|bengali|marathi|urdu|korean|spanish|bollywood"
_NOUNS = r"songs?|music|tracks?|tunes?|playlists?|beats|vibes?|numbers|hits|mix|gaan[ae]|ganas?|stuff|mood|type|kind|ones?|something|anything|some|any"
_RE_NOUN = re.compile(rf"\b(?:{_NOUNS})\b")
_RE_PADDING = re.compile(rf"\b(?:{_NOUNS}|a|an|the|of|good|nice|really|very|more|bit|little|kinda|kind|like|me|us|please|now|sir|man|bro|dude|you know|for|to|on spotify|right|in|and|day|old|new|when i(?:'m| am)|i(?:'m| am)|feeling)\b")


def mood_of(query: str, sure: bool = False):
    """(mood, language) if this asks for a kind of music and not a title; None otherwise. "rocky songs" -> ("rock", ""). Set sure when it is
    already known that a mood is meant ("something rocky" came down to "rocky")."""
    text = " ".join(re.sub(r"[^\w\s'&-]", " ", (query or "").lower().replace("\u2019", "'")).split())
    if not text or re.search(r"\bby\b", text):
        return None
    asked = sure or bool(_RE_NOUN.search(text))
    language = re.search(rf"\b(?:{_LANGUAGES})\b", text)
    core = " ".join(_RE_PADDING.sub(" ", re.sub(rf"\b(?:{_LANGUAGES})\b", " ", text)).split())
    language = language.group(0) if language else ""
    if not core:
        return None
    for mood, said in _SAID.items():
        words = said.sub(" ", core).split() if said.search(core) else None
        if said.fullmatch(core) or (words is not None and asked and not words):
            return (mood, language) if asked or language or not _ALSO_TITLES.fullmatch(core) else None
    if asked and len(core.split()) == 2:                       # "something lofi and chill": the first of the two
        first, second = core.split()
        moods = [m for w in (first, second) for m, said in _SAID.items() if said.fullmatch(w)]
        if len(moods) == 2:
            return moods[0], language
    return None


# ── Spotify ──

_token = ("", 0.0)


def _user_token() -> str:
    global _token
    if time.time() > _token[1]:
        from tools import core_tools
        fresh = core_tools._get_spotify_user_token()
        _token = (fresh, time.time() + (3000 if fresh else 0))
    return _token[0]


def _headers() -> dict:
    return {"Authorization": f"Bearer {_user_token()}"}


def _plain(title: str) -> str:
    title = re.split(r"\s[-(\[]|\s?[(\[]", title.lower())[0]
    return re.sub(r"[^\w]", "", title)


def _find(song: tuple):
    """[uri, name, artist] for a (title, artist), or None if Spotify hasn't got that song by that artist."""
    title, artist = song
    try:
        res = requests.get(_API + "search", headers=_headers(), params={"q": f"{title} {artist}", "type": "track", "limit": 5}, timeout=6)
        items = res.json().get("tracks", {}).get("items", []) if res.ok else []
    except Exception:
        return None
    wanted = re.sub(r"[^\w]", "", artist.lower())
    for item in items:
        names = [a.get("name", "") for a in (item or {}).get("artists", [])]
        by_them = any(wanted in re.sub(r"[^\w]", "", n.lower()) for n in names)
        if by_them and _plain(item["name"]) == _plain(title) and not re.search(r"karaoke|instrumental version|8d audio", item["name"].lower()):
            shown = next((n for n in names if wanted in re.sub(r"[^\w]", "", n.lower())), names[0])
            return [item["uri"], re.sub(r"\s*[(\[](?:from|feat|with)\b.*|\s+-\s+from\b.*", "", item["name"], flags=re.IGNORECASE), shown]
    return None


def _look_up(songs) -> list:
    with ThreadPoolExecutor(8) as pool:
        found = [f for f in pool.map(_find, songs) if f]
    return list({_plain(f[1]): f for f in found}.values())


def _devices() -> list:
    try:
        res = requests.get(_API + "me/player/devices", headers=_headers(), timeout=5)
        return [d for d in res.json().get("devices", []) if d.get("id") and not d.get("is_restricted")] if res.ok else []
    except Exception:
        return []


def _start(uris: list) -> bool:
    """Plays these on whatever he is listening on, else on this laptop, opening Spotify if it is closed."""
    def play(device=None):
        try:
            res = requests.put(_API + "me/player/play", headers=_headers(), params={"device_id": device} if device else None,
                               json={"uris": uris, "offset": {"position": 0}}, timeout=6)
            if not res.ok:
                print(f"[Music] Spotify said {res.status_code}: {res.text[:120]}")
            return res.ok
        except Exception as e:
            print(f"[Music] {type(e).__name__}")
            return False
    if play():
        return True
    devices = _devices()
    if not devices:
        try:
            os.startfile("spotify:")
        except OSError:
            return False
        until = time.time() + 12
        while not devices and time.time() < until:
            time.sleep(0.7)
            devices = [d for d in _devices() if d.get("type") == "Computer"]
    devices.sort(key=lambda d: d.get("type") != "Computer")
    return bool(devices) and play(devices[0]["id"])


# ── The songs ──

def _load() -> dict:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: dict):
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        part = STORE.with_suffix(".tmp")
        part.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(part, STORE)
    except OSError as e:
        print(f"[Music] Couldn't remember that: {e}")


def _suggested(what: str, known: list = ()) -> list:
    """(title, artist) pairs from the model. It may make some up; looking them up on Spotify sorts those out."""
    import brain_pool
    try:
        res = brain_pool.quietly(messages=[{"role": "user", "content":
            f"Someone in India asked to hear: {what}. List 18 real, well-known songs that truly ARE that, in sound and mood. The word itself must not matter: not songs with it in their title. "
            "If a language, country or artist was asked for, every song must be that; otherwise mix Indian and English ones where both exist."
            + (" Not these: " + ", ".join(known[-40:]) + "." if known else "") + ' JSON only: {"songs": [{"title": "", "artist": ""}]}'}],
            response_format={"type": "json_object"}, temperature=0.7, max_tokens=1500)
        text = res.choices[0].message.content or ""
        # Picked out one by one: an answer cut short is still a good list up to there
        songs = re.findall(r'"title"\s*:\s*"((?:[^"\\]|\\.)+)"\s*,\s*"artist"\s*:\s*"((?:[^"\\]|\\.)+)"', text)
        if not songs:
            print(f"[Music] No list in: {text[:120]!r}")
        return [(json.loads(f'"{t}"'), json.loads(f'"{a}"')) for t, a in songs][:18]
    except Exception as e:
        print(f"[Music] No suggestions: {type(e).__name__}")
        return []


def _songs_for(key: str, mood: str, what: str) -> list:
    with _lock:
        songs = _load().get(key, {}).get("songs", [])
    if songs:
        return songs
    if mood in MOODS and key == mood:
        wanted = [tuple(p.strip() for p in s.split("|")) for s in MOODS[mood][2].split(";")]
    else:
        wanted = _suggested(what)
    songs = _look_up(wanted)
    if songs:
        with _lock:
            data = _load()
            data[key] = {"songs": songs, "added": time.time() if key != mood else 0}
            _save(data)
    return songs


def _add_more(key: str, what: str):
    """Fresh songs for next time. Runs in the background, and seldom."""
    with _lock:
        data = _load()
        entry = data.get(key)
        if not entry or time.time() - entry.get("added", 0) < _MORE_AFTER:
            return
        entry["added"] = time.time()
        _save(data)
    more = _look_up(_suggested(what, [s[1] for s in entry["songs"]]))
    with _lock:
        data = _load()
        entry = data.get(key, entry)
        have = {_plain(s[1]) for s in entry["songs"]}
        new = [s for s in more if _plain(s[1]) not in have]
        entry["songs"] = (entry["songs"] + new)[-_AT_MOST:]
        data[key] = entry
        _save(data)
    print(f"[Music] {len(new)} more for {key}")


def needs_a_moment(wanted: str) -> bool:
    """A kind of music nobody has asked for yet, so the songs still have to be thought of (some ten seconds)."""
    from tools import core_tools
    mood = mood_of(wanted)
    if mood:
        key = " ".join(w for w in (mood[1], mood[0]) if w)
    elif core_tools._is_kind_of_music(wanted):
        key = wanted
    else:
        return False
    return key not in MOODS and key not in _load()


last = ("", 0.0)            # the kind of music last put on, and when: "no, something rocky" follows from it


def play_mood(mood: str, language: str = "", what: str = "") -> str:
    """Queue songs of a mood. "" if none could be found or started, so the caller can try another way."""
    global last
    if not _user_token():
        return ""
    phrase = MOODS[mood][0] if mood in MOODS else what
    if language:
        phrase = f"some {language} {mood if mood in MOODS else what} songs"
    key = " ".join(w for w in (language, mood or what) if w)
    asked_for = phrase.removeprefix("some ").removeprefix("something ") + ("" if re.search(r"\b(?:songs?|music)\b", phrase) else " songs")
    songs = _songs_for(key, mood, asked_for)
    if not songs:
        return play_mood(mood) if language and mood in MOODS else ""
    with _lock:
        played = _load().get("_played", [])
    # those not heard lately first, so it isn't the same opening song each time
    fresh = [s for s in songs if s[0] not in played]
    stale = [s for s in songs if s[0] in played]
    random.shuffle(fresh)
    random.shuffle(stale)
    queue = (fresh + stale)[:_QUEUE]
    if not _start([s[0] for s in queue]):
        return ""
    last = (key, time.time())
    with _lock:
        data = _load()
        data["_played"] = (data.get("_played", []) + [s[0] for s in queue[:4]])[-40:]
        _save(data)
    threading.Thread(target=_add_more, args=(key, asked_for), daemon=True, name="More-Music").start()
    return f"Playing {phrase}, starting with {queue[0][1]} by {queue[0][2]}."
