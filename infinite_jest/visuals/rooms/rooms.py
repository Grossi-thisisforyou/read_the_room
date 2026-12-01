"""Haunted rooms: prompts for the machine's dreamt interiors.

A second strand of generated pictures, next to the colour-field abstractions:
photographic, empty, ordinary rooms that feel as if someone has just left, or
has not quite left. Realistic, not painted. No one identifiable is ever in
them: at most a blur, a shadow, a shape under a sheet, a silhouette behind
frosted glass, a stain that almost looks like a face.

Each prompt is built from five parts, most important first, because SD-Turbo
only reads the first ~75 word-pieces:

    room        the place (ordinary, a little out of time)
    haunt       what is wrong with it (an absence, a trace, a presence)
    light       where the light comes from
    camera      what kind of photograph it is
    palette     the colour of the night, named like visuals/palettes.py

The parts are tags in the sidecar .json (kind: room, room, haunt, light,
camera, palette), so the show can pick, e.g. "a sodium room with a presence".

Standing rules: no artist is named or quoted; no crowns, skulls or (c) marks;
no faces. `python3 rooms.py` prints samples, `--stats` counts combinations.
"""
import hashlib
import random

PROMPT_VERSION = 2
KIND = "room"

# (tag, scale, phrase). Keep phrases short and concrete: the model draws nouns, not moods.
# scale: "vast" (the focus since 2026-11-30: big, cavernous, the eye gets lost), "big", or
# "small" (kept only for when a visitor's words ask for it, e.g. someone talks about a kitchen).
ROOMS = [
    # vast
    ("concretehall", "vast", "a vast empty concrete hall, rows of columns vanishing into darkness"),
    ("cistern", "vast", "a huge flooded underground cistern, endless columns reflected in black water"),
    ("stadium", "vast", "an enormous empty indoor arena, thousands of empty seats, one light on"),
    ("ballroom", "vast", "a cavernous empty ballroom, unlit chandeliers, polished floor"),
    ("deskfloor", "vast", "an endless open office floor, hundreds of empty desks, ceiling lights to the horizon"),
    ("warehouse", "vast", "a giant empty warehouse, towering shelves, aisles fading into fog"),
    ("theatre", "vast", "an enormous empty theatre seen from the stage, rows of red seats in darkness"),
    ("domelibrary", "vast", "a vast round reading room under a high dome, empty desks, green lamps"),
    ("mall", "vast", "an empty shopping mall atrium at night, stacked balconies, still escalators"),
    ("swimhall", "vast", "a huge indoor swimming hall, high diving towers, still water"),
    ("station", "vast", "an enormous empty railway hall, iron and glass vault, no trains"),
    ("parkingdeck", "vast", "a vast underground parking level, low ceiling, columns to infinity"),
    ("servervault", "vast", "an endless hall of server racks, tiny blinking lights, cold mist"),
    ("church", "vast", "a huge empty modern church, bare concrete, one slit of light"),
    # big
    ("corridor", "big", "a very long hotel corridor, patterned carpet, every door closed but one"),
    ("hospital", "big", "a long hospital corridor at night, an empty wheelchair against the wall"),
    ("pool", "big", "an indoor swimming pool after closing, still black water, wet tiles"),
    ("classroom", "big", "a school classroom, chairs upside down on the desks"),
    ("stairwell", "big", "a tall concrete stairwell spiralling down into darkness"),
    ("waiting", "big", "a large empty waiting room, rows of plastic chairs, a number display"),
    ("office", "big", "an open-plan office after hours, monitors still glowing on empty desks"),
    ("archive", "big", "a basement archive, long metal shelves of boxes and old files"),
    ("seminar", "big", "a seminar room with black curtains, a projector beam on an empty wall"),
    ("dancefloor", "big", "an empty club dance floor at closing, smoke hanging, one light rig"),
    ("hall", "big", "a community hall, folding chairs in a circle, one chair in the middle"),
    ("gallery", "big", "a museum gallery at night, empty picture frames on the walls"),
    ("train", "big", "an empty train carriage at night, windows black"),
    ("laundromat", "big", "a laundromat at night, rows of machines, one drum still turning"),
    ("dining", "big", "a long dining table set for twelve, food untouched, chairs pushed back"),
    # small: only when asked for
    ("bedroom", "small", "an empty childhood bedroom, unmade single bed, an old television showing static"),
    ("livingroom", "small", "a 1990s living room, sofa under clear plastic, family photos turned to the wall"),
    ("motel", "small", "a motel room, two beds made tight, a bedside lamp left on"),
    ("kitchen", "small", "a kitchen at four in the morning, the fridge door open, its light on the floor"),
    ("bathroom", "small", "a tiled bathroom, fogged mirror, the bath full and still"),
    ("nursery", "small", "a nursery at night, an empty cot, a mobile turning slowly"),
    ("tvroom", "small", "a dark living room lit only by a television, an armchair facing it"),
    ("parlour", "small", "an old sitting room, lace doilies, a clock that has stopped"),
    ("attic", "small", "an attic under the roof, one small window, a rocking chair"),
]
SCALE_WEIGHTS = {"vast": 6, "big": 2, "small": 0}

# Fine rooms: calm, expensive modernist interiors, the same haunting. Described in plain
# words only (open plan, glass walls, stone, steel, high-tech structure); no names.
FINE_ROOMS = [
    ("pavilion", "big", "a glass pavilion at night, floor-to-ceiling glass walls, travertine floor, chrome cross-shaped columns"),
    ("onyxwall", "big", "a minimalist open-plan room, a freestanding wall of polished onyx, one leather lounge chair"),
    ("glasshouse", "big", "a glass house in a dark forest, open plan, thin white steel frame, a low sofa"),
    ("reflecting", "big", "a walled courtyard with a still reflecting pool, marble walls, glass doors"),
    ("lobby", "vast", "a vast marble office lobby, black steel mullions, a single bench"),
    ("library", "vast", "a severe modernist library, long oak tables, glass walls, rows of lamps"),
    ("atrium", "vast", "a towering high-tech glass atrium, exposed white steel structure, escalators"),
    ("canopy", "vast", "a huge glass-roofed courtyard, a curved lattice canopy of steel and glass"),
    ("glasstower", "vast", "the top floor of a curved glass tower, diamond-pattern steel frame, city lights below"),
    ("terminal", "vast", "an empty airport terminal, a light steel roof on slender tree-like columns"),
    ("hangar", "vast", "a sleek white high-tech hall, exposed steel trusses, polished grey floor"),
    ("penthouse", "big", "a penthouse with glass walls, white terrazzo, a grand piano under a dust sheet"),
]
FINE_SHARE = 0.4               # how often the room is a fine one rather than a worn one
FINE = {r[0] for r in FINE_ROOMS}
SCALE = {r[0]: r[1] for r in ROOMS + FINE_ROOMS}

# What is wrong. "presence" ones carry an unidentifiable someone; the others are traces.
# Only big, readable shapes: at 1 step and 384 px the Pi drops small objects
# (footprints, a phone, a cup all vanished in the first Pi samples).
# An optional 4th item limits a haunt to rooms where it makes sense.
HAUNTS = [
    ("door", "trace", "a door left ajar onto pure black"),
    ("chair", "trace", "a chair pulled out as if someone just stood up"),
    ("curtain", "trace", "a curtain lifting with no window open"),
    ("turned", "trace", "every chair turned to face the wall", ("classroom", "waiting", "hall", "dining", "seminar", "office", "library", "lobby", "terminal")),
    ("dust", "trace", "dust turning in a single beam of light"),
    ("bed", "trace", "a hollow in the bed as if someone just got up", ("bedroom", "motel", "nursery", "attic", "glasshouse")),
    ("stain", "trace", "a damp stain on the wallpaper shaped almost like a face"),
    ("sheet", "presence", "a tall shape standing under a white sheet"),
    ("shadow", "presence", "a tall shadow on the wall with no one to cast it"),
    ("coat", "presence", "a long coat hanging on the door like a person"),
]
PRESENCE_SHARE = 0.25          # no figures since 2026-11-30: only sheets, shadows, a coat          # how often the haunt is a presence rather than a trace

LIGHTS = [
    ("bulb", "lit by one bare bulb"),
    ("fluorescent", "cold fluorescent light, one tube flickering"),
    ("blinds", "streetlight through venetian blinds"),
    ("moon", "blue moonlight through net curtains"),
    ("exit", "lit only by a red exit sign"),
    ("tungsten", "one dim tungsten lamp, deep shadows"),
    ("emergency", "green emergency lighting"),
    ("screen", "the cold glow of a screen on the ceiling"),
    ("flash", "harsh direct flash, black behind"),
]

CAMERAS = [
    ("film", "35mm film photograph, heavy grain"),
    ("disposable", "disposable camera flash photo, slightly tilted"),
    ("cctv", "security camera still, high corner angle, low resolution"),
    ("longexp", "long exposure photograph, slight motion blur"),
    ("polaroid", "faded instant photo, soft focus"),
    ("documentary", "documentary photograph, wide angle, still"),
    ("architecture", "architectural photograph, symmetrical, wide lens"),
    ("night", "night photograph, underexposed, high iso noise"),
    ("vastwide", "ultra wide architectural photograph, tiny human scale, deep perspective"),
]

# Keys are visuals/palettes.py names, so the grade in grade.py and the show agree.
PALETTES = {
    "sodium": ["sodium orange light on black shadows", "amber and deep brown, black corners"],
    "bruise": ["violet and blue-black, cold pale highlights", "deep indigo shadows, mauve light"],
    "teal": ["cold teal shadows, warm peach highlights", "deep green-blue darkness, warm pale highlights"],
    "oxblood": ["dried-blood red light, near black shadows", "dark maroon tones, cream highlights"],
    "abyss": ["near black with deep ultramarine blue", "blue-black, one cold grey glint"],
    "abyss_green": ["near black, deep bottle green haze", "murky green-black, pale highlights"],
    "lilac": ["dusky lilac haze, pale peach light", "soft violet-grey dusk"],
    "rose": ["deep pink haze, crimson shadows", "rose light, maroon darkness"],
    "ash": ["black and white, charcoal shadows", "monochrome, deep grey, chalky light"],
}
PALETTE_WEIGHTS = {"sodium": 4, "bruise": 3, "teal": 3, "oxblood": 2, "abyss": 2,
                   "abyss_green": 2, "lilac": 1, "rose": 1, "ash": 1}

# The Pi's painter uses no guidance (cfg 1), so this is stored for other models only.
NEGATIVE = ("painting, illustration, drawing, brush strokes, cartoon, anime, 3d render, "
            "text, watermark, logo, signature, face, portrait, crowd, skull, crown, "
            "bright daylight, cheerful, clean")

MAX_WORDS = 69


class Deck:
    """Deals each list in shuffled rounds so the same room or light does not come back
    until the rest have had a turn; remembers full combinations it has dealt."""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.piles = {}
        self.seen = set()

    def deal(self, key, items):
        pile = self.piles.get(key)
        if not pile:
            pile = list(range(len(items)))
            self.rng.shuffle(pile)
            self.piles[key] = pile
        return items[pile.pop()]


def _palette(rng, deck, forced=None):
    if forced:
        name = forced
    else:
        keys = list(PALETTE_WEIGHTS)
        name = rng.choices(keys, weights=[PALETTE_WEIGHTS[k] for k in keys])[0]
    return name, (deck.deal("pal:" + name, PALETTES[name]) if deck else rng.choice(PALETTES[name]))


# ------------------------------------------------------------------ what was shared
# What a visitor talks about chooses the room and its colour. Only these tags ever leave
# the conversation (never the words themselves): the show uses them at once to pick rooms
# from the library, and the painter paints new rooms from them after the visit ("digesting").
# Word stems -> rooms that answer them, and palettes that answer the feeling.
WORD_ROOMS = {
    ("home", "house", "mother", "mum", "mom", "father", "dad", "family", "grand", "child", "kid"):
        ["livingroom", "parlour", "dining", "bedroom", "kitchen", "tvroom", "glasshouse"],
    ("work", "job", "office", "boss", "money", "career", "company", "meeting", "email"):
        ["deskfloor", "office", "lobby", "glasstower", "servervault", "archive"],
    ("school", "study", "class", "teach", "student", "universit", "learn"):
        ["classroom", "seminar", "domelibrary", "library", "hall"],
    ("water", "sea", "ocean", "swim", "rain", "river", "lake", "drown", "wave"):
        ["cistern", "swimhall", "pool", "reflecting", "bathroom"],
    ("travel", "fly", "flight", "airport", "train", "away", "leave", "trip", "move", "city"):
        ["terminal", "station", "train", "parkingdeck", "motel", "corridor"],
    ("night", "party", "club", "danc", "music", "drink", "techno", "friend"):
        ["dancefloor", "ballroom", "stadium", "mall"],
    ("sick", "hospital", "doctor", "pain", "body", "tired", "sleep", "dream"):
        ["hospital", "waiting", "bedroom", "corridor", "nursery"],
    ("art", "paint", "museum", "gallery", "make", "design", "build", "architect"):
        ["gallery", "pavilion", "onyxwall", "atrium", "canopy", "hangar", "concretehall"],
    ("phone", "internet", "online", "data", "screen", "computer", "instagram", "post"):
        ["servervault", "deskfloor", "office", "tvroom", "mall"],
    ("god", "pray", "church", "faith", "believe", "soul", "die", "death", "dead", "lost"):
        ["church", "concretehall", "theatre", "cistern", "attic"],
    ("love", "miss", "lonely", "alone", "partner", "heart", "kiss", "sex"):
        ["penthouse", "motel", "glasshouse", "ballroom", "bedroom", "reflecting"],
    ("buy", "shop", "store", "sell", "want", "need"):
        ["mall", "warehouse", "laundromat"],
}
WORD_PALETTES = {
    ("love", "miss", "heart", "kiss", "warm", "mother", "mum", "mom", "home", "sex"): ["rose", "sodium", "oxblood"],
    ("fear", "afraid", "scared", "dark", "alone", "lonely", "die", "dead", "death", "lost"): ["abyss", "abyss_green", "ash"],
    ("sad", "cry", "tired", "sick", "pain", "rain", "cold"): ["bruise", "abyss", "lilac"],
    ("angry", "hate", "fight", "blood", "money", "boss"): ["oxblood", "sodium", "ash"],
    ("happy", "joy", "party", "danc", "music", "friend", "sun"): ["rose", "lilac", "sodium"],
    ("water", "sea", "ocean", "swim", "calm", "quiet", "sleep"): ["teal", "abyss", "lilac"],
    ("work", "office", "computer", "data", "screen", "phone"): ["teal", "ash", "abyss_green"],
}


def read_words(text, mood=None):
    """What someone said -> {"rooms": {tag: weight}, "palettes": {name: weight}}. The words are
    looked at here and dropped; only the tags come out. `mood` (the show's mood of the day name)
    leans the colour when the words say nothing about feeling."""
    words = [w.strip(".,!?;:'\"()").lower() for w in str(text or "").split()]
    rooms_w, pals_w = {}, {}
    for w in words:
        if len(w) < 3:
            continue
        for stems, tags in WORD_ROOMS.items():
            if any(w.startswith(s) for s in stems):
                for t in tags:
                    rooms_w[t] = rooms_w.get(t, 0) + 1
        for stems, names in WORD_PALETTES.items():
            if any(w.startswith(s) for s in stems):
                for n in names:
                    pals_w[n] = pals_w.get(n, 0) + 1
    if not pals_w and mood:
        for n in MOOD_PALETTES.get(mood, ()):
            pals_w[n] = 1
    return {"rooms": rooms_w, "palettes": pals_w}


def merge_wishes(a, b, keep=0.6):
    """Older wishes fade (x keep) as new ones come in, like the show's body digesting."""
    out = {"rooms": {}, "palettes": {}}
    for k in out:
        for t, v in (a or {}).get(k, {}).items():
            out[k][t] = out[k].get(t, 0) + v * keep
        for t, v in (b or {}).get(k, {}).items():
            out[k][t] = out[k].get(t, 0) + v
        out[k] = {t: round(v, 3) for t, v in out[k].items() if v > 0.05}
    return out


MOOD_PALETTES = {
    "dread": ["abyss_green", "oxblood"], "boredom": ["ash", "teal"], "calm": ["teal", "lilac"],
    "wonder": ["lilac", "abyss"], "longing": ["rose", "sodium"], "fear": ["abyss", "abyss_green"],
    "elation": ["rose", "sodium"],
}


def _pick_room(rng, deck, fine, wish):
    """A room: from the wish when there is one (60% of the time), else by scale weight."""
    rw = (wish or {}).get("rooms") or {}
    if rw and rng.random() < 0.6:
        tags = list(rw)
        t = rng.choices(tags, weights=[rw[x] * (0.3 if SCALE.get(x) == "small" else 1.0) for x in tags])[0]
        for r in ROOMS + FINE_ROOMS:
            if r[0] == t:
                return r
    is_fine = fine if fine is not None else (rng.random() < FINE_SHARE)
    pool = FINE_ROOMS if is_fine else ROOMS
    pool = [r for r in pool if SCALE_WEIGHTS.get(r[1], 1) > 0]
    weights = [SCALE_WEIGHTS.get(r[1], 1) for r in pool]
    # the deck keeps the same room from coming back soon: draw a few, keep the least recent
    if deck:
        recent = deck.piles.setdefault("recent_rooms", [])
        for _ in range(6):
            r = rng.choices(pool, weights=weights)[0]
            if r[0] not in recent:
                break
        recent.append(r[0])
        del recent[:-12]
        return r
    return rng.choices(pool, weights=weights)[0]


def make(rng=None, deck=None, palette=None, presence=None, fine=None, wish=None, max_tries=25):
    """One prompt as a dict: prompt, negative, tags, tag_list, signature, prompt_version.
    `wish` (from read_words / merge_wishes) leans the room and colour toward what was shared."""
    rng = rng or (deck.rng if deck else random.Random())
    deal = (lambda k, items: deck.deal(k, items)) if deck else (lambda k, items: rng.choice(items))
    pw = (wish or {}).get("palettes") or {}
    for _ in range(max_tries):
        r = _pick_room(rng, deck, fine, wish)
        room = (r[0], r[2])
        want = presence if presence is not None else (rng.random() < PRESENCE_SHARE)
        fits = [h for h in HAUNTS if (h[1] == "presence") == want
                and (len(h) < 4 or room[0] in h[3])]
        haunt = deal("haunt:%s:%s" % (want, room[0]), fits)
        light = deal("light", LIGHTS)
        if SCALE.get(room[0]) == "vast" and rng.random() < 0.5:
            camera = ("vastwide", dict(CAMERAS)["vastwide"])
        else:
            camera = deal("camera", CAMERAS)
        forced = palette
        if not forced and pw and rng.random() < 0.7:
            names = list(pw)
            forced = rng.choices(names, weights=[pw[n] for n in names])[0]
        pal_name, pal_phrase = _palette(rng, deck, forced)
        sig = hashlib.sha1("|".join((room[0], haunt[0], light[0], camera[0], pal_name))
                           .encode()).hexdigest()[:12]
        if not deck or sig not in deck.seen:
            break
    if deck:
        deck.seen.add(sig)
    prompt = ", ".join((room[1], haunt[2], light[1], camera[1], pal_phrase,
                        "empty, eerie, quiet, photorealistic"))
    words = prompt.split()
    if len(words) > MAX_WORDS:
        prompt = " ".join(words[:MAX_WORDS])
    tags = {"kind": KIND, "room": room[0], "scale": SCALE.get(room[0], "big"),
            "style": "fine" if room[0] in FINE else "worn", "haunt": haunt[0],
            "presence": haunt[1] == "presence", "light": light[0], "camera": camera[0],
            "palette": pal_name, "from_visit": bool(wish and (wish.get("rooms") or wish.get("palettes")))}
    return {
        "prompt": prompt,
        "negative": NEGATIVE,
        "tags": tags,
        "tag_list": ["%s:%s" % (k, v) for k, v in tags.items()],
        "signature": sig,
        "prompt_version": PROMPT_VERSION,
    }


def combinations():
    return (len(ROOMS) + len(FINE_ROOMS)) * len(HAUNTS) * len(LIGHTS) * len(CAMERAS) * sum(len(v) for v in PALETTES.values())


if __name__ == "__main__":
    import sys
    if "--stats" in sys.argv:
        print("about %s combinations" % format(combinations(), ","))
        sys.exit(0)
    d = Deck(random.Random(7))
    for _ in range(8):
        r = make(deck=d)
        print("%-40s %2d words\n  %s\n" % (" ".join(r["tag_list"][1:]), len(r["prompt"].split()), r["prompt"]))
