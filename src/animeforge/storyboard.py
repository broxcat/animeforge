"""Schéma du storyboard, règles imposées au modèle, prompts et durée des plans.

Les règles ne lisent que des mots : elles ne voient ni deux actions dites dans une même phrase, ni un objet montré
sans être déclaré dans objects. Ces défauts se jugent à la lecture, pas par des règles fragiles.

`Draft` est ce que Qwen4 écrit : strict, et donné à llama.cpp comme grammaire. `Storyboard` est ce qui est
enregistré : mêmes champs, les nouveaux facultatifs, pour relire les projets plus anciens. Les règles de
`rules` ne visent que le texte du modèle, ni les projets enregistrés ni les corrections faites à la main.
"""

import json
import math
import re
from types import SimpleNamespace
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from animeforge.engines.anisora import describe as video_canvas

FPS = 16
MAX_SECONDS = 5.0
VOICE_MARGIN = 0.3
# HYPOTHÈSE, non mesurée : environ 2,5 mots par seconde d'un jeu posé. À recaler sur Qwen3-TTS (AF-11).
SPEECH_CHARS_PER_SECOND = 14
LINE_PADDING = 0.4  # silences au début et à la fin d'une réplique

# Les identifiants servent aussi de noms de dossiers.
Ident = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _text(maximum: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=maximum)]


Short, Sentence, Long = _text(80), _text(200), _text(320)


class ShotTooLong(ValueError):
    """Les répliques d'un plan dépassent la durée maximale."""


class DraftError(ValueError):
    """Réponse du modèle refusée ; le texte lui est renvoyé tel quel."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- ce qui est enregistré

class Character(Strict):
    id: Ident
    name: Text
    description: Text  # assemblée par le code depuis la fiche, insérée mot pour mot dans les prompts
    voice: Text
    role: str = ""
    kind: str = ""
    species: str = ""
    age: int = 0
    hair: str = ""
    eyes: str = ""
    outfit: str = ""
    mark: str = ""
    extra: list[str] = []


class Place(Strict):
    id: Ident
    description: Text


class Prop(Strict):
    """Objet de l'histoire : inséré seulement dans les plans qui le citent."""

    id: Ident
    description: Text


class Line(Strict):
    character: Ident
    text: Text


class Shot(Strict):
    id: Ident
    framing: Text
    action: Text
    characters: list[Ident] = []
    lines: list[Line] = []
    duration: float = Field(gt=0, le=MAX_SECONDS)
    summary: str = ""
    place: str = ""
    objects: list[Ident] = []
    movements: list[str] = []
    camera: str = ""
    keeps: str = ""
    sounds: list[str] = []


class Storyboard(Strict):
    title: Text
    characters: list[Character]
    shots: list[Shot] = Field(min_length=1)
    places: list[Place] = []
    objects: list[Prop] = []
    music: str = ""

    @model_validator(mode="after")
    def check_ids(self):
        known = {c.id for c in self.characters}
        places = {p.id for p in self.places}
        if len(known) != len(self.characters):
            raise ValueError("identifiant de personnage en double")
        if len(places) != len(self.places):
            raise ValueError("identifiant de décor en double")
        objects = {o.id for o in self.objects}
        if len(objects) != len(self.objects):
            raise ValueError("identifiant d'objet en double")
        if len({s.id for s in self.shots}) != len(self.shots):
            raise ValueError("identifiant de plan en double")
        for shot in self.shots:
            unknown = ({*shot.characters} | {l.character for l in shot.lines}) - known
            if unknown:
                raise ValueError(f"plan {shot.id} : personnage inconnu {sorted(unknown)}")
            if shot.place and shot.place not in places:
                raise ValueError(f"plan {shot.id} : décor inconnu {shot.place}")
            if missing := set(shot.objects) - objects:
                raise ValueError(f"plan {shot.id} : objet inconnu {sorted(missing)}")
        return self

    def character(self, ident: str) -> Character:
        return next(c for c in self.characters if c.id == ident)

    def place(self, ident: str) -> str:
        return next((p.description for p in self.places if p.id == ident), "")

    def prop(self, ident: str) -> str:
        return next(o.description for o in self.objects if o.id == ident)

    def shot(self, ident: str) -> Shot | None:
        return next((s for s in self.shots if s.id == ident), None)


# --- ce que le modèle écrit (ni pattern exotique, ni flottant borné, ni champ facultatif)

Kind = Literal["girl", "boy", "woman", "man", "animal", "robot", "creature"]
HUMANS = {"girl", "boy", "woman", "man"}
Framing = Literal["extreme wide shot", "wide shot", "full shot", "medium shot", "medium close-up", "close-up"]
CLOSE = {"medium close-up", "close-up"}
CAMERAS = {"static": "The camera stays perfectly still.", "pan left": "The camera pans slowly to the left.",
           "pan right": "The camera pans slowly to the right.", "push in": "The camera slowly moves closer.",
           "pull back": "The camera slowly pulls back.", "follow": "The camera follows the character."}


class DraftCharacter(Strict):
    id: Ident = Field(description="identifiant court, en minuscules")
    name: Short
    role: Sentence = Field(description="une phrase en français : qui est ce personnage")
    voice: Short = Field(description="en français : timbre et ton de la voix")
    kind: Kind
    species: Short = Field(description="in English: the animal, robot or creature (e.g. 'tabby cat'); none for humans")
    age: int = Field(ge=0, le=999, description="years; 0 if an age makes no sense")
    hair: Short = Field(description="in English, hair or fur ('short midnight blue hair', 'grey tabby fur') or none")
    eyes: Short = Field(description="in English ('amber eyes') or none")
    outfit: Sentence = Field(description="in English, clothes or equipment, or none")
    mark: Sentence = Field(description="in English, one distinctive sign")
    extra: list[Short] = Field(max_length=3, description="in English, other details always on the character (body, clothes, "
                                                              "something worn all the time)")


class DraftPlace(Strict):
    id: Ident
    description: _text(400) = Field(description="in English: the place, the time of day and the light, without characters")


class DraftObject(Strict):
    id: Ident = Field(description="the English name of the object, as written in the shots ('lantern', 'violin-case')")
    description: Long = Field(description="in English: the permanent look of the object (shape, size, material, "
                                         "colour), without characters, state, contents or position")


class DraftLine(Strict):
    character: Ident
    text: _text(60) = Field(description="réplique en français")


class DraftShot(Strict):
    id: Ident
    summary: Long = Field(description="résumé du plan en français, pour le lecteur")
    framing: Framing
    place: Ident = Field(description="id of an entry of places")
    characters: list[Ident] = Field(max_length=2)
    objects: list[Ident] = Field(max_length=3, description="ids of the entries of objects visible in this shot")
    action: Long = Field(description="in English: the frozen starting pose, drawn as the key image")
    movements: list[Sentence] = Field(min_length=1, max_length=3, description="in English: what moves next, in order")
    camera: Literal["static", "pan left", "pan right", "push in", "pull back", "follow"]
    keeps: Sentence = Field(description="in English: what must not change during the shot")
    lines: list[DraftLine] = Field(max_length=2)
    sounds: list[Short] = Field(max_length=3, description="sound effects, in English")
    duration: int = Field(ge=2, le=5, description="seconds")


class Draft(Strict):
    seconds: ClassVar[tuple[int, int] | None] = (20, 45)  # durée totale d'une scène

    title: Short = Field(description="titre en français")
    music: Sentence = Field(description="in English: music of the whole scene")
    characters: list[DraftCharacter] = Field(min_length=1, max_length=4)
    places: list[DraftPlace] = Field(min_length=1, max_length=4)
    objects: list[DraftObject] = Field(max_length=4, description="objects of the story, apart from what is always worn")
    shots: list[DraftShot] = Field(min_length=6, max_length=10)


class ShortDraft(Draft):
    """La scène factice de 3 plans : mêmes règles, sans le minimum de plans ni de durée."""

    seconds: ClassVar[None] = None
    shots: list[DraftShot] = Field(min_length=3, max_length=10)


class BriefDraft(Draft):
    """Film court : 4 à 6 plans."""

    seconds: ClassVar[tuple[int, int] | None] = (12, 30)
    shots: list[DraftShot] = Field(min_length=4, max_length=6)


LENGTHS = {"short": (BriefDraft, "12 à 30", "4 à 6"), "normal": (Draft, "25 à 40", "6 à 10")}


INSTRUCTIONS = """Tu es réalisateur d'anime. À partir d'une idée, tu écris le storyboard d'une courte scène de 25 à 40
secondes. Réponds par un seul objet JSON conforme au schéma.

LANGUE. En français correct et naturel : title, role, voice, summary et les répliques (lines, text). Des
mots courants, sans faute : accents, accords, élisions (« l'assiette », « l'homme »), et aucun mot
anglais. En anglais, avec
des mots ordinaires et des phrases complètes : tous les autres textes, music et sounds compris. Ces textes anglais sont
lus par les modèles d'image et de vidéo.

HISTOIRE. 6 à 10 plans : un début qui pose le lieu et le désir du personnage, un tournant, une fin qui répond au début.
L'idée entière doit être racontée, avec son moment le plus important montré à l'image, pas seulement dit. Un spectateur
qui ne lit pas les résumés doit comprendre. Alterne plans calmes et plans forts. Peu de répliques, seulement si elles
apportent quelque chose : au plus deux par plan et 50 caractères en tout par plan.

RÉPLIQUES. Des phrases que l'on dirait vraiment, claires pour un spectateur qui n'a pas lu les résumés : on comprend de
qui et de quoi il s'agit. Une question reçoit une réponse, dans le même plan ou au plan suivant. Ce qui est dit s'accorde
avec l'histoire : le moment, le lieu, l'âge et ce que chacun sait déjà.

PERSONNAGES. Seuls les êtres vivants, robots ou créatures ont une fiche dans characters. Une personne est toujours \
girl,
boy (jusqu'à 17 ans), woman ou man, et species vaut alors none. La fiche porte toute l'apparence du personnage, et
rien d'autre : extra ne garde que ce qui est sur lui en permanence (corps, vêtement, accessoire porté tout le \
temps). Dans les plans, ne redis ni couleur, ni vêtement
décrit, ni âge : écris « the girl », « her coat ». Deux personnages au plus par plan. S'ils sont tous deux girl, ou
tous deux man, distingue-les : « the older girl », « the younger girl ».

OBJETS. Un objet de l'histoire (trouvé, tenu, posé, donné) n'est jamais dans une fiche : il est décrit une fois dans
objects, avec pour id son nom anglais (« lantern », « violin-case »). Un plan qui le montre le cite dans objects, et \
lui
seul : avant d'être trouvé, l'objet n'est dans aucun plan. Il peut apparaître sans personnage. Dans les plans, écris \
« the
lantern » sans le redécrire. 4 objets au plus, 3 par plan.
La description d'un objet est relue telle quelle dans chaque plan qui le montre : elle ne donne que son aspect permanent
(forme, taille, matière, couleur, usure). Jamais son état du moment (ouvert, fermé, plein, vide, chaud, allumé), ni son
contenu, ni sa position : cela change pendant l'histoire et s'écrit dans action, pour chaque plan où cela compte.
Ni numéro, ni lettre, ni logo sur les vêtements et les objets : un motif simple à la place.

LIEUX. Chaque lieu est décrit une fois dans places, en 20 à 45 mots, sans personnage, avec l'heure et la lumière. \
Garde la même lumière
tant que le temps ne saute pas.

PLANS. Chaque plan est dessiné seul : le modèle ne voit pas les autres plans.
- action : une pose figée, en une phrase de 15 à 35 mots, qui dit où est chacun (left, right, foreground), sa \
posture et où il regarde.
- movements : un seul geste principal, puis au plus un ou deux petits mouvements qui le suivent (breath, blink, wind in
  the hair, rain). Le premier commence tout de suite.
- Le plan suivant repart de la position, du regard et des objets tenus à la fin du précédent. Chacun garde son côté de
  l'image tant qu'on reste dans le même lieu.
- keeps : ce qui ne change pas pendant le plan (place, objets, positions), sans couleur ni vêtement.
- framing : jamais trois fois le même cadrage de suite ; ouvre par un plan large, garde close-up pour une émotion \
forte.
- En medium close-up et close-up, ne parle jamais de mains ni de doigts, dans aucun champ. Si le geste compte, prends
  medium shot.
- action et movements ne nomment que ce qui est dans l'image. Pour un regard vers quelqu'un ou quelque chose d'absent,
  dis seulement sa direction (« looking to the left »).
- camera : static le plus souvent.

GESTES QUI RÉUSSISSENT : tourner la tête, lever ou baisser les yeux, cligner, sourire, respirer, marcher lentement,
s'asseoir, se lever, s'incliner, tendre un objet déjà tenu. À ÉVITER : course, saut, combat, foule, manipulation fine,
objet qui passe de main en main à l'image (montre avant, puis après), étoffe longue qui flotte, texte ou écran lisible.

EXEMPLE de plan bien écrit, pour une autre histoire :
{"id":"p3","summary":"Le garçon comprend que le chien ne reviendra pas.","framing":"medium shot","place":"yard",
"characters":["tom"],"objects":["leash"],"action":"The boy stands on the left side of the empty yard, holding the \
leash against his chest and
looking down at the kennel on the right.","movements":["He slowly lowers his head and closes his eyes.","His shoulders
drop as he breathes out."],"camera":"static","keeps":"The kennel, the fence and the boy's place in the frame stay the
same.","lines":[],"sounds":["distant wind"],"duration":4}
Avant de répondre, vérifie la langue de chaque champ, la suite des cadrages et le sens de chaque réplique dans l'histoire,
puis relis l'orthographe de chaque texte français, mot par mot."""

# --- règles vérifiées

_COLOURS = ("black|white|grey|gray|silver|golden|gold|blonde|blond|brown|red|blue|green|yellow|orange|purple|violet|"
            "pink|amber|crimson|scarlet|turquoise|teal|emerald|ivory|beige|maroon|indigo|navy|auburn|short|long|"
            "curly|straight|spiky|messy|wavy|dark")
# « the dark eye of the well », « a black cap of a lamp », « a white fur rug » ne décrivent personne.
_WORN = ("hair|eyes|coat|jacket|dress|skirt|scarf|uniform|shirt|hoodie|sweater|cloak|cape|kimono|boots|shoes|"
         "socks|hat(?! (?:shop|stand|rack))|cap(?! of\\b)|gloves|fur(?! (?:rug|blanket|carpet)\\b)|armou?r|outfit")
APPEARANCE = re.compile(rf"\b(?:{_COLOURS})(?:[ -](?!and\b)[a-z]+)?[ -](?:{_WORN})\b|\b\w+-(?:haired|eyed)\b|"
                        rf"\b(?:hair|eyes) (?:is|are) (?:{_COLOURS})\b|"
                        r"\b(?:wearing|wears|dressed in|years?[ -]old)\b", re.IGNORECASE)
# Une apostrophe anglaise est collée à une lettre : elle n'ouvre ni ne ferme une citation.
_SIGN = r"(?:sign|poster|banner|screen|billboard|signboard|label|placard)s?"
TEXT_IN_IMAGE = re.compile(r"[\"«»“”]|(?<!\w)'[^']+'(?!\w)|\b(?:that reads|written|lettering|subtitles?|captions?|"
                           r"title card|with the word|(?:large|big|bold|printed|painted) letters|"
                           rf"{_SIGN} (?:that )?(?:reads?|reading|says?|saying)|"
                           rf"{_SIGN} with (?:the |large |big )?(?:words|letters|writing))\b|"
                           r"with the letters? (?-i:[A-Z]+)|(?:marked|labell?ed) (?-i:[A-Z]{2,})|"
                           # un mot en capitales après « reads », « says » ou « word »
                           r"\b(?:reads?|reading|says|saying|words?) (?-i:[A-Z]{2,})\b", re.IGNORECASE)
HANDS = re.compile(r"\b(?:hands?|fingers?|fingertips?|thumbs?|palms?(?! trees?)|knuckles?|fists?)\b", re.IGNORECASE)
# Chiffres et lettres à dessiner : le modèle d'image les rend mal. « a letter » reste un courrier.
DRAWN = re.compile(r"\b(?:number \d+|numbered \d+|with an? (?:big |large |white |black |red )?\d+(?=\s*(?:$|[.,;]|on\b))|"
                   r"(?:stitched|embroidered|printed|painted|engraved|sewn|carved) (?:[a-z]+ )?"
                   r"(?:letters|numbers|digits|initials|words)|logo (?:with|of)|initials|monogram|"
                   # « a red stitched letter C », « a handwritten address » ; « a handwritten letter » reste un courrier
                   r"letters? (?-i:[A-HJ-Z])|(?:handwritten|printed|scrawled|painted|stitched|embroidered|engraved) "
                   r"(?:address|name|title|slogan))\b", re.IGNORECASE)
# Nommer ce qui est hors champ le fait dessiner : « the detective who is off frame » ajoute une seconde personne.
OFF_SCREEN = re.compile(r"\b(?:off[ -]?(?:frame|screen|camera)|out of (?:the )?(?:frame|shot)|"
                        r"outside (?:of )?the (?:frame|shot)|(?:below|beyond) the frame(?! of\b))\b", re.IGNORECASE)
# États qui se démentent d'un plan à l'autre : seulement les tournures sûres, et seulement dans un objet.
STATE = re.compile(r"\b(?:still (?:sealed|closed|unopened|wrapped|folded|full|steaming)|no longer \w+|unopened|"
                   r"half[ -](?:full|empty|eaten))\b", re.IGNORECASE)
# Les aiguilles d'une horloge se disent aussi « hands ».
OUT_OF_FRAME = re.compile(r"\b(?:hands?|fingers?) (?:stays? |remains? )?(?:out of|off|below)(?: the)? frame\b",
                          re.IGNORECASE)
CLOCK = re.compile(r"\b(?:clock|watch|dial)\b", re.IGNORECASE)
CLOCK_HANDS = re.compile(r"\b(?:minute|hour|second|clock)[ -]hands?\b", re.IGNORECASE)
PAINTED_HANDS = re.compile(r"\b(?:the|its) (?:(?:two|both) )?(?:black|iron|brass|golden|great|long|short|thin|ornate) "
                           r"hands\b", re.IGNORECASE)
# Une course se juge sur qui court : l'eau, la pluie ou une fêlure « runs » aussi.
RUSH = re.compile(r"\b(?:sprint\w*|dashes|dashing|(?:full|top) speed|as fast as (?:she|he|they|it) (?:can|could)|"
                  r"breaks? into a (?:run|sprint))\b",
                  re.IGNORECASE)
RUNNERS = ("she|he|they|both|girls?|boys?|man|men|woman|women|child|children|kid|fox|dog|cat|horse|bird|robot|"
           "creature|fisherman|messenger|pilot|stranger|sister|brother|apprentice|figure")


def running(names) -> re.Pattern:
    """« the girl is running », « he quickly runs away » ; pas « she runs her eyes over », « water runs »."""
    who = "|".join([RUNNERS, *map(re.escape, names)])
    verbs = "runs?|running|races|racing|rushes|rushing|bolts|bolting|hurries|hurrying|hurry|rush"
    # entre le sujet et le verbe : auxiliaire, adverbe, ou un premier verbe (« turns and runs »)
    between = (r"(?:(?:is|are|then|now|starts?|begins?|keeps?|to|suddenly|quickly|fast|[a-z]+ly) |"
               r"(?:[a-z']+ ){0,3}?and (?:then )?)")
    return re.compile(rf"\b(?:{who}) {between}{{0,3}}(?:{verbs})"
                      r"(?! (?:slowly|her|his|their|its|a|an|one|the|of)\b)\b", re.IGNORECASE)


# « the man's shadow » ne montre pas le personnage lui-même : aucune fiche à exiger.
PERSON = re.compile(r"\bthe (?:[a-z]+ )?(?:girl|boy|woman|man)\b"
                    r"(?!'s (?:[a-z]+ ){0,2}?(?:shadow|silhouette|voice|footsteps)\b)", re.IGNORECASE)
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")
FRENCH_SURE = {"avec", "elle", "puis", "sous", "cheveux", "yeux", "vers", "aucun", "aucune"}
FRENCH_MAYBE = {"le", "la", "les", "une", "des", "dans", "sur", "un", "du", "et", "de", "en", "au", "aux"}


# Mots courants sans équivalent français : ils ne se confondent pas avec un mot d'une phrase française.
ENGLISH_ONLY = {"the", "and", "with", "you", "your", "my", "she", "her", "his", "who", "this", "that", "they", "from",
                "is", "was", "of", "voice", "what", "where", "why", "come", "back", "for", "wait", "sorry", "late",
                "look", "let", "again", "smiles", "walks"}
ENGLISH_HINTS = ENGLISH_ONLY | {"a", "an", "in", "on", "at", "to", "he", "it", "its", "their", "are", "by", "into",
                                "over", "under", "up", "down", "near", "behind", "through", "while", "as"}
FRENCH_WORDS = {"il", "ils", "je", "tu", "nous", "vous", "ne", "pas", "qui", "que", "mon", "ma", "ta", "sa", "ses",
                "ce", "cette", "est", "devant", "attend", "regarde", "dort", "sourit", "ciel", "sourire", "triste",
                "perdu", "pleure", "doucement", "fille", "homme", "femme", "garçon", "yeux", "rue", "nuit", "pluie", "neige"}


ACCENTS = re.compile("[àâçéèêëîïôûùœ]")
# « the Rue de Rivoli », « the Cafe de la Gare » : un lieu garde son nom français dans une phrase anglaise.
PLACE_NAME = re.compile(r"\b[A-ZÀ-Ý][\w'-]*(?:\s+(?:de la|de|du|des|la|le|aux|au)\s+[A-ZÀ-Ý][\w'-]*)+")


def words_of(text: str) -> list[str]:
    return re.findall(r"[a-zàâçéèêëîïôûùœ]+", text.lower())


def english_text(text: str) -> bool:
    """Un champ attendu en français : un mot anglais, et aucun signe de français. « Non. » et « Merci » passent."""
    words = set(words_of(text))
    # Seules les lettres accentuées signalent le français : « … » et « ’ » s'écrivent aussi en anglais.
    signs = words & (FRENCH_SURE | FRENCH_MAYBE | FRENCH_WORDS | {"encore"}) or ACCENTS.search(text.lower())
    return bool(words & ENGLISH_ONLY) and not signs


def french(text: str) -> bool:
    """Un mot sans ambiguïté, ou deux mots différents : « La Rochelle » et « a café » restent de l'anglais."""
    words = set(words_of(PLACE_NAME.sub(" ", text)))
    hints = {word for word in words if word in FRENCH_MAYBE | FRENCH_WORDS or not word.isascii()}
    if words & FRENCH_SURE or len(hints) >= 2:
        return True
    return bool(hints) and not words & ENGLISH_HINTS  # « Le chat dort. »


def speech_seconds(lines) -> float:
    return sum(LINE_PADDING + len(line.text) / SPEECH_CHARS_PER_SECOND for line in lines)


# Ce qui peut suivre le nom d'un objet. Tout autre mot peut former un nom composé (« train station ») : au doute, on
# ne refuse pas.
_FOLLOWS = ("at|in|on|under|over|beside|next|near|against|to|from|with|of|and|or|as|while|between|into|onto|across|"
            "behind|above|below|around|inside|is|are|a little|a bit|slowly|gently|slightly|still|open|closed|tucked|"
            "raised|lowered|held|rests|sits|lies|stands|hangs|glows|floats|falls|fills|sways|swings|flickers|drifts|"
            "rolls|slides|burns|shines|opens|closes|tilts|moves|lifts|slips|drops|spins|flutters|trembles|rises|"
            "settles|steadies|arrives|stops|leaves|lit|[a-z]+ing|(?!(?:shed|bed)\\b)[a-z]+ed")
# L'objet est évoqué, pas montré : « thinking of the letter », « the sky where the kite was ».
_ABSENT = re.compile(r"\b(?:think\w*|dream\w*|remember\w*|imagin\w*|talk\w*|without|no|missing|where|waiting for|"
                     r"look\w* for|search\w* for|wait\w* for)\b[^.;,]*$", re.IGNORECASE)


def mentions(ident: str, determined: bool) -> re.Pattern:
    """L'objet « violin-case » dans un texte : « violin case ». Avec `determined`, seulement comme un nom (« the
    watch », pas « they watch »), seul ou suivi d'un mot qui ne le compose pas, et dans l'image."""
    words = r"[ -]".join(map(re.escape, re.split(r"[-_]", ident)))
    if not determined:
        return re.compile(rf"\b{words}s?\b(?![ -](?:case|bag|box|tower|shop)\b)", re.IGNORECASE)
    adjective = r"(?:(?!(?:them|and|to|who|they|she|he)\b)[a-z'-]+\s+)"
    # La virgule couvre « , violin at her chin ».
    lead = rf"(?:\b(?:a|an|the|her|his|their|its|one|two|both|this|that)\s+{adjective}{{0,3}}?|,\s+)"
    after = rf"(?=\s*(?:$|[.,;:!?])|\s+(?:{_FOLLOWS})\b)"
    away = r"(?!(?:\s+[a-z]+){0,2}?\s*(?:off|below|outside|beyond)(?:[ -](?:the|of))*[ -](?:frame|screen)\b)"
    return re.compile(rf"{lead}\b(?P<name>{words}s?)\b{after}{away}", re.IGNORECASE)


def shown(ident: str, text: str) -> str:
    """La façon dont le texte montre l'objet, ou rien."""
    found = next((m for m in mentions(ident, True).finditer(text) if not _ABSENT.search(text[:m.start("name")])), None)
    return found[0].lstrip(", ") if found else ""


def rules(draft: Draft) -> list[str]:
    errors = []
    for label, entries in (("personnage", draft.characters), ("décor", draft.places), ("objet", draft.objects),
                           ("plan", draft.shots)):
        ids = [e.id for e in entries]
        errors += [f"identifiant de {label} en double : « {i} »." for i in sorted({i for i in ids if ids.count(i) > 1})]
    people = {c.id for c in draft.characters}
    places = {p.id for p in draft.places}
    objects = {o.id for o in draft.objects}

    names = {n for c in draft.characters for n in (c.id, c.name)}
    names |= {part for c in draft.characters for part in c.name.split() if len(part) > 3 and part[0].isupper()}
    # « Céline » ou « Aurélie » ne disent pas que la phrase est en français.
    named = re.compile(rf"\b(?:{'|'.join(map(re.escape, names))})\b", re.IGNORECASE)
    # Dans un décor, seul le nom propre compte : l'identifiant « pilot » est aussi un mot (« pilot seat »).
    proper = re.compile(rf"\b(?:{'|'.join(re.escape(c.name) for c in draft.characters)})\b")

    def english(where, text):
        if french(named.sub(" ", text)):
            errors.append(f"{where} : écris ce champ en anglais (« {text[:60]} »).")
        if "_" in text:
            errors.append(f"{where} : écris des mots séparés par des espaces (« {text[:60]} »).")

    def french_field(where, text):
        if english_text(named.sub(" ", text)):
            errors.append(f"{where} : écris ce champ en français (« {text[:60]} »).")

    runs = running(names)

    def drawn(where, text):
        if found := TEXT_IN_IMAGE.search(text):
            errors.append(f"{where} : demande du texte dans l'image (« {found[0]} »). Retire-le.")
        if found := DRAWN.search(text):
            errors.append(f"{where} : demande un motif simple, sans chiffre ni lettre (« {found[0]} »).")

    def visual(where, text):
        english(where, text)
        drawn(where, text)
        if found := RUSH.search(text) or runs.search(text):
            errors.append(f"{where} : course rapide (« {found[0]} »). Choisis un mouvement plus lent.")

    def appearance(where, text):
        if found := APPEARANCE.search(text):
            errors.append(f"{where} : décrit l'apparence (« {found[0]} »). Elle vient des fiches : écris « the scarf » "
                          "sans le décrire. S'il manque, ajoute le détail à extra du personnage (porté en permanence) "
                          "ou à la description dans objects (objet de l'histoire).")

    english("music", draft.music)
    french_field("title", draft.title)
    for c in draft.characters:
        where = f"personnage {c.id}"
        french_field(f"{where}, role", c.role)
        french_field(f"{where}, voice", c.voice)
        for name in ("species", "hair", "eyes", "outfit", "mark"):
            english(f"{where}, {name}", getattr(c, name))
            if name in ("outfit", "mark"):
                drawn(f"{where}, {name}", getattr(c, name))
        for detail in c.extra:
            english(f"{where}, extra", detail)
            drawn(f"{where}, extra", detail)
            for ident in sorted(objects):
                if mentions(ident, False).search(detail):
                    errors.append(f"{where}, extra : « {ident} » est déjà dans objects. Retire-le de extra, sinon il "
                                  "apparaît dans tous les plans du personnage.")
        missing = [n for n in ("hair", "eyes", "outfit") if is_none(getattr(c, n))]
        if c.kind in HUMANS and (missing or c.age < 5):
            errors.append(f"{where} : pour un humain, age (5 au moins), hair, eyes et outfit sont obligatoires.")
        if c.kind not in HUMANS and is_none(c.species):
            errors.append(f"{where} : kind vaut « {c.kind} ». Pour une personne, choisis girl, boy, woman ou man ; "
                          "sinon, dis dans species quel animal, robot ou créature. Un objet va dans objects.")
        if is_none(c.mark):
            errors.append(f"{where}, mark : donne un signe distinctif.")
    for p in draft.places:
        where = f"décor {p.id}"
        visual(where, p.description)
        if proper.search(p.description):
            errors.append(f"{where} : un décor ne cite pas de personnage.")
            appearance(where, p.description)
    for o in draft.objects:
        where = f"objet {o.id}"
        visual(where, o.description)
        if found := STATE.search(o.description):
            errors.append(f"{where} : « {found[0]} » est un état qui change. La description ne garde que l'aspect "
                          "permanent ; écris l'état dans action.")
        if proper.search(o.description):
            errors.append(f"{where} : la description d'un objet ne cite pas de personnage.")
    previous = []
    for shot in draft.shots:
        where = f"plan {shot.id}"
        french_field(f"{where}, summary", shot.summary)
        for number, line in enumerate(shot.lines, 1):
            french_field(f"{where}, lines {number}", line.text)
        if shot.place not in places:
            errors.append(f"{where}, place : « {shot.place} » n'est pas dans places.")
        for ident in sorted(set(shot.objects) - objects):
            errors.append(f"{where}, objects : « {ident} » n'est pas dans objects. Ajoute-le ou retire-le.")
        for ident in sorted(objects - set(shot.objects)):
            if found := next(filter(None, (shown(ident, t) for t in (shot.action, *shot.movements))), ""):
                errors.append(f"{where}, objects : le plan nomme « {found} » sans le citer. S'il est visible à l'image, "
                              f"ajoute « {ident} » dans les objects du plan ; sinon ne le nomme pas.")
        for ident in sorted(({*shot.characters} | {l.character for l in shot.lines}) - people):
            errors.append(f"{where}, characters : « {ident} » n'a pas de fiche. Ajoute-la dans characters "
                          "ou retire-le.")
        seen = next((m for text in (shot.action, *shot.movements) if (m := PERSON.search(text))), None)
        if seen and not shot.characters:
            errors.append(f"{where}, characters : le plan montre « {seen[0]} » sans citer de fiche. Ajoute son "
                          "identifiant dans characters.")
        clock = CLOCK.search(shot.action)
        previous.append(shot.framing)
        if previous[-3:] == [shot.framing] * 3:
            errors.append(f"{where}, framing : troisième « {shot.framing} » de suite. Change de cadrage.")
        for field, text in (("action", shot.action), *(("movements", m) for m in shot.movements),
                            ("keeps", shot.keeps)):
            visual(f"{where}, {field}", text)
            appearance(f"{where}, {field}", text)
            if field != "keeps" and (found := OFF_SCREEN.search(text)):
                errors.append(f"{where}, {field} : « {found[0]} » nomme ce qui est hors de l'image, et le modèle le "
                              "dessine. Dis seulement la direction du regard (« looking to the left »).")
            human = CLOCK_HANDS.sub(" ", text)
            if clock:  # sans personnage, le plan d'une horloge ne montre aucune main
                human = PAINTED_HANDS.sub(" ", human) if shot.characters else ""
            if field == "keeps":
                human = OUT_OF_FRAME.sub(" ", human)
            if shot.framing in CLOSE and (found := HANDS.search(human)):
                errors.append(f"{where}, {field} : mains en gros plan (« {found[0]} »). Élargis le cadrage "
                              "ou retire le geste.")
        if len(shot.keeps.split()) < 2:
            errors.append(f"{where}, keeps : une phrase en anglais sur ce qui ne doit pas changer (« {shot.keeps} »).")
        # « taller then the boy » est une faute de frappe, pas une suite d'actions.
        if re.search(r"(?<!taller )(?<!older )(?<!younger )(?<!smaller )(?<!bigger )\bthen\b", shot.action, re.I):
            errors.append(f"{where}, action : une seule pose. La suite va dans movements.")
        for sound in shot.sounds:
            english(f"{where}, sounds", sound)
        seconds = speech_seconds(shot.lines)
        if seconds > MAX_SECONDS - VOICE_MARGIN:
            errors.append(f"{where}, lines : environ {seconds:.1f} s de parole, {MAX_SECONDS - VOICE_MARGIN:.1f} au "
                          "plus. Raccourcis ou répartis sur deux plans.")
    if draft.seconds:
        total = sum(shot_seconds(shot.lines, shot.duration) for shot in draft.shots)
        low, high = draft.seconds
        if not low <= total <= high:
            errors.append(f"durée totale : {total:.0f} s, il en faut {low} à {high}. Ajuste les durées ou le nombre "
                          "de plans.")
    if found := CJK.search(draft.model_dump_json()):
        errors.append(f"écriture non latine (« {found[0][:20]} »). Écris seulement en français et en anglais.")
    return errors


# --- lecture de la réponse du modèle

MESSAGES = {"missing": "champ manquant", "extra_forbidden": "champ inconnu, retire-le",
            "literal_error": "valeur interdite, choisis parmi {expected}",
            "string_too_long": "trop long, {max_length} caractères au plus", "string_too_short": "texte vide",
            "too_long": "trop d'éléments, {max_length} au plus", "too_short": "pas assez d'éléments, {min_length} au moins",
            "less_than_equal": "{le} au plus", "greater_than_equal": "{ge} au moins",
            "string_pattern_mismatch": "identifiant invalide : minuscules, chiffres, - et _"}
MAX_ERRORS = 8


def _where(data, location) -> str:
    """« plan p2, lines 1, text » plutôt que « shots.1.lines.0.text »."""
    words, node = [], data
    for key in location:
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            node = None
        if isinstance(key, int):
            ident = node.get("id") if isinstance(node, dict) else None
            labels = {"shots": "plan", "characters": "personnage", "places": "décor", "objects": "objet"}
            label = labels.get(words[-1] if words else "")
            words[-1:] = [f"{label} {ident}" if label and ident else f"{words[-1]} {key + 1}"]
        else:
            words.append(key)
    return ", ".join(words) or "réponse"


def parse_draft(text: str, model: type[Draft] = Draft) -> Storyboard:
    """Toute réponse illisible est un essai refusé, jamais une erreur du programme."""
    if not text.strip():
        raise DraftError("Réponse vide. Réponds par le storyboard en JSON.")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        if error.pos >= len(text.rstrip()) or error.msg.startswith("Unterminated"):
            raise DraftError("JSON coupé avant la fin. Écris des textes plus courts.") from None
        raise DraftError(f"JSON illisible ligne {error.lineno}, colonne {error.colno}.") from None
    except (ValueError, RecursionError):  # nombre de milliers de chiffres, listes emboîtées sans fin
        raise DraftError("JSON illisible : un nombre ou un emboîtement démesuré.") from None
    if not isinstance(data, dict):
        raise DraftError("La réponse doit être un objet JSON : title, music, characters, places, objects et shots.")
    try:
        draft = model.model_validate(data)
    except ValidationError as error:
        lines = [f"{_where(data, e['loc'])} : "
                 + MESSAGES.get(e["type"], e["msg"]).format(**e.get("ctx", {})) + "."
                 for e in error.errors()]
    else:
        lines = rules(draft)
        if not lines:
            return from_draft(draft)
    more = [f"et {len(lines) - MAX_ERRORS} autres erreurs."] if len(lines) > MAX_ERRORS else []
    raise DraftError("\n".join(lines[:MAX_ERRORS] + more))


def is_none(value: str) -> bool:
    return value.strip().rstrip(".").lower() == "none"


def describe(c: DraftCharacter) -> str:
    """La fiche en une phrase ; « none » n'est pas écrit."""
    age = f"{c.age} year old " if c.age else ""
    noun = c.kind if c.kind in HUMANS else c.species
    head = f"{age}{noun}"
    article = "an" if head[:1].lower() in "aeio" or head.startswith(("8", "11 ", "18 ")) else "a"
    details = (c.hair, c.eyes, c.outfit, c.mark, *c.extra)
    return ", ".join([f"{article} {head}", *(d.rstrip(". ") for d in details if not is_none(d))])


def shot_seconds(lines, wished: float) -> float:
    """La durée suit la réplique, 5 s au plus. La durée réelle des voix garde le dernier mot."""
    needed = round(speech_seconds(lines) + VOICE_MARGIN, 1) if lines else 0
    return float(min(MAX_SECONDS, max(wished, needed)))


def from_draft(draft: Draft) -> Storyboard:
    characters = [{**c.model_dump(), "description": describe(c)} for c in draft.characters]
    shots = [{**s.model_dump(), "duration": shot_seconds(s.lines, s.duration),
              # un identifiant répété dans un plan n'insère sa description qu'une fois
              "characters": list(dict.fromkeys(s.characters)), "objects": list(dict.fromkeys(s.objects))}
             for s in draft.shots]
    return Storyboard.model_validate({"title": draft.title, "music": draft.music, "characters": characters,
                                      "places": [p.model_dump() for p in draft.places],
                                      "objects": [o.model_dump() for o in draft.objects], "shots": shots})


# --- prompts et durée

def build_prompt(board: Storyboard, shot: Shot) -> str:
    """Prompt de l'image clé. Fiches et décor sont insérés mot pour mot."""
    descriptions = [board.character(c).description for c in shot.characters]
    props = [board.prop(o) for o in shot.objects]
    return "\n".join(filter(None, [shot.framing, shot.action, *descriptions, *props, board.place(shot.place)]))


def video_prompt(board: Storyboard, shot: Shot) -> str:
    """Canevas d'AniSora : décor, personnages, mouvements, caméra, ce qui ne change pas."""
    if not (shot.place and shot.movements and shot.camera and shot.keeps):  # storyboard écrit avant ces champs
        return build_prompt(board, shot)
    return video_canvas(board.place(shot.place), [board.character(c).description for c in shot.characters],
                        shot.movements, CAMERAS.get(shot.camera, shot.camera), shot.keeps,
                        objects=[board.prop(o) for o in shot.objects])


def shot_frames(shot: Shot, voice_seconds: float) -> int:
    """Nombre d'images du plan, de la forme 4n+1 (65 images pour 4 s)."""
    seconds = shot.duration
    if voice_seconds:
        seconds = max(seconds, voice_seconds + VOICE_MARGIN)
    if seconds > MAX_SECONDS:
        raise ShotTooLong(
            f"plan {shot.id} : {seconds:.1f} s nécessaires pour les répliques, "
            f"maximum {MAX_SECONDS:.0f} s"
        )
    return 4 * math.ceil((math.ceil(seconds * FPS) - 1) / 4) + 1


# --- films (AF-10) : longueur demandée, et un plan réécrit seul

def instructions(length: str) -> str:
    _, seconds, shots = LENGTHS[length]
    return INSTRUCTIONS.replace("de 25 à 40\nsecondes", f"de {seconds}\nsecondes").replace(
        "HISTOIRE. 6 à 10 plans", f"HISTOIRE. {shots} plans")


SHOT_INSTRUCTIONS = """

Cette fois, tu n'écris pas la scène : tu réécris UN SEUL plan d'un storyboard existant. Réponds par un seul objet JSON,
celui de ce plan, avec le même identifiant. Les personnages, les décors et les objets existent déjà : cite seulement
leurs identifiants. Le plan doit s'enchaîner avec ceux qui l'entourent."""


def shot_request(idea: str, board: Storyboard, shot_id: str, instruction: str = "") -> str:
    scene = board.model_dump(include={"title": True, "places": True, "objects": True, "shots": True})
    scene["characters"] = [{"id": c.id, "name": c.name, "role": c.role} for c in board.characters]
    asked = f"\nConsigne : {instruction}" if instruction else ""
    return (f"Idée : {idea}\nStoryboard actuel :\n{json.dumps(scene, ensure_ascii=False)}\n\n"
            f"Réécris seulement le plan « {shot_id} ».{asked}")


def parse_shot(text: str, board: Storyboard, shot_id: str) -> Shot:
    """Le plan réécrit, soumis aux mêmes règles que le reste. Les autres plans ne sont pas jugés."""
    try:
        data = json.loads(text)
        written = DraftShot.model_validate({**data, "id": shot_id} if isinstance(data, dict) else data)
    except ValidationError as error:
        raise DraftError("\n".join(
            f"{_where({}, e['loc'])} : " + MESSAGES.get(e["type"], e["msg"]).format(**e.get("ctx", {})) + "."
            for e in error.errors()[:MAX_ERRORS])) from None
    except (ValueError, RecursionError):
        raise DraftError("JSON illisible : réponds par le seul objet JSON du plan.") from None
    shots = [written if s.id == shot_id else s for s in board.shots]
    seen = SimpleNamespace(title=board.title, music=board.music, characters=board.characters, places=board.places,
                           objects=board.objects, shots=shots, seconds=None,
                           model_dump_json=written.model_dump_json)
    errors = [e for e in rules(seen) if e.startswith((f"plan {shot_id}", "écriture non latine"))]
    if errors:
        raise DraftError("\n".join(errors[:MAX_ERRORS]))
    return Shot.model_validate({**written.model_dump(), "duration": shot_seconds(written.lines, written.duration),
                                "characters": list(dict.fromkeys(written.characters)),
                                "objects": list(dict.fromkeys(written.objects))})


def split_shot(shot: Shot, new_id: str) -> tuple[Shot, Shot]:
    """La deuxième réplique part dans un nouveau plan ; les mouvements sont partagés."""
    half = (len(shot.movements) + 1) // 2 if len(shot.movements) > 1 else len(shot.movements)
    second = shot.model_copy(update={
        "id": new_id, "lines": shot.lines[1:], "movements": shot.movements[half:] or list(shot.movements),
        "duration": shot_seconds(shot.lines[1:], 2)}, deep=True)
    first = shot.model_copy(update={"movements": shot.movements[:half], "lines": shot.lines[:1],
                                    "duration": shot_seconds(shot.lines[:1], 2)}, deep=True)
    return first, second
