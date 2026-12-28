"""References to people, in a book whose articles are lives.

"William Herbert, third earl of Pembroke (1580-1630) [q. v.]" names an article
filed HERBERT, WILLIAM, one of nine.  The words before the cue hold the name and
what tells its bearer from the rest: dates, a title, "the elder", a kinship
("his brother John").

``named(text, at)`` reads them off the text; ``PeopleIndex`` says whose life
they mean, or nobody's: of several it cannot tell apart it picks none.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import NamedTuple

from wikikit.util.strings import fold_accents

#: Case is ignored in these words only: a capital is a name's mark.
_ORDINAL = (r"(?i:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|"
            r"thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth|twentieth)")
_PEER = r"(?i:duke|duchess|earl|countess|marquis|marquess|marchioness|viscount|viscountess|baron|baroness|lord|lady)"
_CAP = r"[^\W\d_a-zß-öø-ÿ][^\W\d_]*(?:['’-][^\W\d_]+)*"
_PLACE = rf"(?:de\s+)?{_CAP}(?:\s+(?:of|de|and)\s+{_CAP}|\s+{_CAP})?"
_PARTICLE = r"(?:de|of|le|la|van|von|du|des|der|den|ap|ab|the|atte|y|d['’])"
_SHORT = r"(?:Sir|Dr|Mr|Mrs|Rev|St|Col|Capt|Gen|Prof|Lieut|Adm|Hon|[^\W\d_a-zß-öø-ÿ])\."
_NAME = rf"(?P<name>(?:{_SHORT}\s*|{_CAP}\s+)*?(?:(?:{_PARTICLE}\s+)+{_CAP}\s+|(?:{_SHORT}\s*|{_CAP}\s+))*(?:{_PARTICLE}\s+)*{_CAP})"
_AFTER = (rf"(?:\s*\([^()]*\)|,?\s+the\s+(?:elder|younger|poet|[a-z-]+(?:\s[a-z-]+)?)|,?\s+(?:jun|sen|junior|senior)\.?"
          rf"|,?\s+(?:[A-Z]{{1,4}}\.\s?)+[A-Z]?|,?\s+[Bb]art\.?|,?\s+(?:bishop|archbishop|abbot|prior|dean|king|queen|"
          rf"prince|princess|count|lord\s+chancellor)\s+(?:of\s+)?{_PLACE}"
          rf"|,?\s+(?:and\s+|afterwards\s+|created\s+|or\s+)*(?:(?:the\s+)?{_ORDINAL}\s+)?{_PEER}(?:\s+(?:of\s+)?{_PLACE})?|,\s+of\s+{_PLACE})")
_REFERENCE = re.compile(rf"{_NAME}(?P<after>{_AFTER}{{0,4}})[\s,]*\Z", re.S)
_KIN = re.compile(r"\b(?:brothers?|sons?|father|uncle|nephew|grandson|grandfather|cousin|sisters?|daughters?|"
                  r"mother|wife|children)\b[^.;:]{0,60}\Z", re.I)
_YEAR = r"(\d{3,4})\??"
_RANKS = frozenset(
    "sir lady lord dr mr mrs miss dame bishop archbishop dean archdeacon captain colonel general admiral major "
    "rear vice rev col capt gen prof hon reverend canon professor cardinal judge alderman serjeant sergeant king "
    "queen prince princess earl duke marquis marquess baron viscount countess duchess abbot prior chancellor "
    "chief justice lieutenant rear-admiral vice-admiral major-general lieutenant-general lieutenant-colonel "
    "commodore commander president provost principal secretary baronet bart sergeant father mother brother "
    "pope emperor honourable right lord-chancellor".split())
_PARTICLES = frozenset("de of le la van von du des der den ap ab the atte y d".split())
_WORD = re.compile(r"[^\W\d_]+(?:['’.][^\W\d_]+)*")


def _fold(word: str) -> str:
    return fold_accents(word).lower().replace("’", "'")


def _folded_words(text: str) -> list[str]:
    return [_fold(w) for w in _WORD.findall(text)]


def _name_words(text: str) -> list[str]:
    """Its names: no ranks, no particles; "D'Avenant" and "Davenant" alike."""
    ws = _folded_words(text)
    return ["st" if w == "saint" else w.replace("'", "") for i, w in enumerate(ws)
            if w not in _PARTICLES and (w not in _RANKS or 0 < i == len(ws) - 1)]


def years(text: str) -> tuple[int | None, int | None]:
    """(born, died) as "1580-1630", "d. 1742", "b. 1600" state them."""
    if m := re.search(rf"{_YEAR}\s*[–—-]\s*{_YEAR}", text):
        return int(m[1]), int(m[2])
    if m := re.search(rf"\bd\.?\s*{_YEAR}", text, re.I):
        return None, int(m[1])
    if m := re.search(rf"\bb\.?\s*{_YEAR}", text, re.I):
        return int(m[1]), None
    return None, None


class Named(NamedTuple):
    start: int      # of the name, in the text read
    end: int
    clue: str       # the words that tell who: the name and what qualifies it


def named(text: str) -> Named | None:
    """The person named at the END of `text` (plain, the cue cut off)."""
    # a sentence's stop before a capital ends the search; an initial's does not
    start = 0
    for m in re.finditer(r"[^\W\d_]{4,}[.’'”]*\.\s+(?=\W?[A-Z])|[;:!?]\s|\d\.\s|\.\W*\s—", text):
        start = m.end()
    m = _last_name(text, start)
    if m is None:
        return None
    a, b = m.span("name")
    kin = _KIN.search(text[start:a])
    clue = (re.match(r"\w+", kin.group(0))[0] + ": " if kin else "") + text[a:b] + m["after"]
    return Named(a, b, " ".join(clue.split()))


def _last_name(text: str, start: int):
    """The longest name that ends the text."""
    for w in re.finditer(r"[^\W\d_]", text[start:]):
        at = start + w.start()
        if at and (text[at - 1].isalnum() or text[at - 1] in "'’-") or not text[at].isupper():
            continue
        m = _REFERENCE.match(text, at)
        if m:
            return m
    return None


class _Life(NamedTuple):
    filename: str
    surnames: tuple
    given: tuple
    sir: bool
    born: int | None
    died: int | None
    volume: int
    peerages: frozenset     # {("first", "mansfield"), ("", "mansfield")}
    opening: str
    double: frozenset       # those of its surnames that are double: "alma tadema"
    before_double: tuple    # and the forenames that go with them
    placed: frozenset       # his name and the place he is called of: "john salisbury"


#: between two surnames of one man: "HARCOURT, alias PERSALL, JOHN"
_LATER = r"(?:afterwards|formerly|alias|otherwise)"
_OR = re.compile(rf"\s*(?:or|{_LATER})\s+")
_STUB = re.compile(r"\[\s*See\s+(?:under\s+)?(?P<name>[^\].,]+)", re.I)
_PEERAGE = re.compile(rf"\b(?:({_ORDINAL})\s+(?:\(?(?:and|or)\s+\w+\)?\s+)?)?({_PEER})\s+(?:of\s+)?({_PLACE})")
#: how near the best another may score and still be a rival
_CLEAR = .7


def _peerages(text: str) -> frozenset:
    out = set()
    for m in _PEERAGE.finditer(text):
        place = [w for w in _folded_words(m[3]) if w not in _PARTICLES and w != "and"]
        for n in (place[:1], place):
            out |= {((m[1] or "").lower(), " ".join(n)), ("", " ".join(n))}
    return frozenset(out)


class PeopleIndex:
    """Who a clue names.  ``rows``: index.json's; ``text_of(filename)``: the
    article's plain text; ``own_marks``: volumes a cue of their own points to
    (the DNB's supplements, "[q. v. Suppl. I]")."""

    def __init__(self, rows, text_of, own_marks: frozenset = frozenset()):
        self.lives: dict[str, _Life] = {}
        self.by_surname = defaultdict(list)
        self.alone = defaultdict(list)          # known by one name, or "Peter of Blois"
        self.by_peerage = defaultdict(list)
        self.own_marks = own_marks
        self.text_of = text_of
        self._folds: dict[str, str] = {}
        stubs = []
        self.stubs: set[str] = set()            # "[See Henryson.]" and no more
        self.also: set[tuple] = set()           # (life, a surname only a stub gives it)
        for row in rows:
            if row.get("article_type", "article") != "article":
                continue
            life = self._life(row, text_of(row["filename"])[:300])
            self.lives[life.filename] = life
            see = _STUB.search(life.opening) if row.get("body_length", 999) < 60 else None
            if see:
                stubs.append((life, see["name"]))
                self.stubs.add(life.filename)
                continue
            for s in life.surnames:
                self._file(s, life)
            for key in life.peerages:
                self.by_peerage[key].append(life)
        # "HENDERSON or HENRYSON, ROBERT. [See Henryson.]": the name is that life's
        for life, name in stubs:
            sur = " ".join(_name_words(name.split(",")[0]))
            to = [x for x in [*self.by_surname.get(sur, ()), *self.alone.get(sur, ())]
                  if x.given[:len(life.before_double)] == life.before_double
                  and self._dates((life.born, life.died), x) is not None]
            for x in to if len(to) == 1 else ():
                for s in life.surnames:
                    if x not in self.by_surname[s] + self.alone[s]:
                        self._file(s, x)
                        self.also.add((x.filename, s))

    def _file(self, surname: str, life: _Life):
        if life.given:
            self.by_surname[surname].append(life)
        else:
            self.alone[surname].append(life)

    @staticmethod
    def _life(row, opening) -> _Life:
        title = re.sub(r"(?:,?\s*\b(?:D\.D|M\.D|LL\.D|R\.A|D\.C\.L|F\.R\.S)\.?)+$", "", row["title"])
        sur, *rest = title.split(",")
        # "ATWELL, ATTAWEL, or ATTEWELL, HUGH", "HALLIWELL, afterwards
        # HALLIWELL-PHILLIPPS, JAMES": the names before the last "or"
        if len(rest) > 1 and re.match(rf"\s*{_LATER}\s", rest[-1]):    # "PARNELL, WILLIAM, afterwards PARNELL-HAYES"
            sur += " or " + _OR.sub("", rest.pop())
        while rest and any(_OR.match(p) for p in rest):
            sur += " or " + _OR.sub("", rest.pop(0)).strip()
        fore = rest[0] if rest else ""
        surnames = {" ".join(_name_words(v)) for v in re.split(rf"\s+\(?(?:or|{_LATER})\s+", sur)}
        # "TADEMA, SIR LAWRENCE ALMA-": Alma-Tadema, whose forename is Lawrence
        double, placed, alone = frozenset(), frozenset(), None
        if m := re.search(r"\s([^\s,]+)-$", fore.rstrip()):
            double = frozenset(" ".join([*_name_words(m[1]), v]) for v in surnames)
            surnames |= double
            alone = tuple(_name_words(fore[:m.start()]))
        given = tuple(_name_words(re.split(r"\s+or\s+", fore)[0]))
        if not given and not re.search(r"\bof\b", sur, re.I) and (m := re.match(
                r"\s*,?\s*((?:[A-Z][A-Z.'’]+\s*)+)[,(\s]", opening)):
            given = tuple(_name_words(m[1]))       # the forenames strayed into the body
        if not given and (m := re.match(
                rf"\s*(?:\([^()]*\))?[\s,]*(?:(?:Saint,\s+)?called\s+)?(?:of|de)\s+({_CAP})", opening)):
            placed = frozenset(f"{s} {_fold(m[1])}" for s in surnames if s and " " not in s)
            surnames |= placed                     # "JOHN (d. 1180), called of Salisbury"
        return _Life(row["filename"], tuple(sorted(surnames - {""})), given, "sir" in _folded_words(fore),
                     *years(opening[:200]), row["volume"], _peerages(title.title() + " " + opening[:220]), opening,
                     double, given if alone is None else alone, placed)

    # -- choosing ----------------------------------------------------------
    def find(self, clue: str, self_fn: str = None, volumes: tuple = ()) -> tuple[str | None, str | None]:
        """(filename, the words of the clue that are the name), or (None, None)."""
        best = self._weigh(clue, self_fn, volumes)
        if not best:
            return None, None
        top = max(score for score, _ in best.values())
        near = {fn: x for fn, x in best.items() if x[0] > top - _CLEAR}
        if top < 1:
            return None, None
        if len(near) > 1 and clue.startswith("filed: ") and self_fn in self.stubs:
            # "SMYTH. [See Smith.]": any of them, unless the entry's own dates tell
            own = self.lives[self_fn]
            near = {fn: x for fn, x in near.items() if self._dates((own.born, own.died), self.lives[fn]) == 4}
            return next((fn, cut) for fn, (_, cut) in near.items()) if len(near) == 1 else (None, None)
        if len(near) > 1:
            near = self._by_mention(near, self_fn)
        return next(((fn, cut) for fn, (_, cut) in near.items()), (None, None)) if len(near) == 1 else (None, None)

    def _by_mention(self, near: dict, self_fn: str) -> dict:
        """Of namesakes, the one whose life speaks of the life referring to
        it: by full name, or failing that by surname."""
        own = self.lives.get(self_fn)
        if own is None or not own.surnames:
            return near
        sur = rf"(?:{'|'.join(re.escape(s).replace(' ', '.') for s in own.surnames)})"
        full = rf"\b{re.escape(own.given[0])}\b[^.;:]{{0,30}}\b{sur}\b" if own.given else rf"\b{sur}\b"
        for pattern in (full, rf"\b{sur}\b"):
            got = {fn: x for fn, x in near.items() if re.search(pattern, self._folded(fn))}
            if got:
                return got
        return near

    def _folded(self, fn: str) -> str:
        if fn not in self._folds:
            self._folds[fn] = _fold(self.text_of(fn))
        return self._folds[fn]

    def _weigh(self, clue, self_fn, volumes) -> dict[str, tuple[float, str]]:
        kin, sep, said = clue.partition(": ")
        if not sep or " " in kin:
            kin, said = "", clue
        m = _REFERENCE.match(said)
        name, after = (m["name"], m["after"]) if m else (said, "")
        own = self.lives.get(self_fn)
        filed = kin == "filed"
        if filed:                                         # "[See Talbot, Richard de, …]"
            kin, (name, _, after) = "", said.partition("; ")
            after = after if "(" in after else f"({after})"
            said = f"{name}, {after}"
            if own and len(_name_words(name)) == 1 and self_fn in self.stubs and own.given:
                # "GUYLDFORDE, SIR RICHARD. [See Guildford.]": himself, there
                name = " ".join([*own.before_double, name])
                after += f" ({own.born or ''}-{own.died or ''})" if own.born and own.died else f" (d. {own.died})" if own.died else ""
        words = _WORD.findall(name)
        when = next((y for p in re.findall(r"\(([^()]*)\)", after) if any(y := years(p))), (None, None))
        sir = bool(re.search(r"\bsir\b", name, re.I))
        junior = re.search(r"\bthe\s+(elder|younger)|\b(jun|sen)", after, re.I)
        peerages = _peerages(said)
        ranked = any(n for n, _ in peerages)
        best: dict[str, tuple[float, str]] = {}

        def offer(life, score, cut):
            if life.filename == self_fn:
                return
            d = self._dates(when, life)
            if d is None:
                return
            score += d + (.6 if sir and life.sir else -.4 if sir != life.sir else 0)
            shared = peerages & life.peerages
            if peerages:
                score += 3 if any(n for n, _ in shared) else 0 if ranked and any(n for n, _ in life.peerages) else 1.5 if shared else 0
            if volumes:
                score += 2 if life.volume in volumes else -4
            elif life.volume in self.own_marks and own and own.volume not in self.own_marks:
                score -= 4
            if junior and re.search(rf"\bthe\s+{junior[1]}\b" if junior[1] else rf"\b{junior[2]}",
                                    life.opening[:160], re.I):
                score += 1
            if own and (own.died or own.born) and (life.died or life.born):
                score += .8 if self._met(own, life) else -.8
            if kin and own and own.given and re.search(
                    rf"\b{re.escape(own.given[0])}\b", _fold(life.opening[60:])):
                score += .5
            if score > best.get(life.filename, (-9, ""))[0]:
                best[life.filename] = score, cut

        for i in range(len(words)):                       # "When John Newton": drop from the left
            cut = " ".join(words[i:])
            ws = _name_words(cut)
            if not ws or _fold(words[i]) in _PARTICLES or (i and (best or filed)):
                continue
            for read in (ws, ws[1:]) if ws[0] == "st" and len(ws) > 1 else (ws,):
                for life in self.alone.get(" ".join(read), ()):
                    if " ".join(read) in life.placed and not re.search(r"\s(?:of|de)\s", cut):
                        continue                          # "Dr. John London" is not John of London
                    # "John of Salisbury" is himself before he is a John Salisbury
                    offer(life, (1.5 if sir else 2) + len(read) - 1 + (len(read) > 1 and " of " in cut), cut)
                for k in range(1, min(4, len(read))):
                    sur = " ".join(read[-k:])
                    for life in self.by_surname.get(sur, ()):
                        g = self._given(read[:-k], life.before_double if sur in life.double else life.given)
                        if g is not None:             # a life filed so comes first, unless "Sir" is against it
                            also = (life.filename, sur) in self.also and not sir
                            offer(life, g - (_CLEAR + .1 if also else 0), cut)
            if own and len(ws) <= 2 and own.given and not filed:        # "his brother John", "Sir Robert"
                for s in own.surnames:
                    if ws[-1] not in s:
                        for life in self.by_surname.get(s, ()):
                            g = self._given(ws, life.given)
                            if g is not None:
                                offer(life, g - (.5 if kin else 1.2), cut)
        ws = set(_name_words(name))
        for key in peerages if not ranked else [k for k in peerages if k[0]]:
            for life in self.by_peerage.get(key, ()):     # "Edward, lord North"; "Lord Howe"
                same = len(ws & {*life.given, *(w for s in life.surnames for w in s.split())})
                if same or not ws or ws <= set(key[1].split()):
                    offer(life, same, name)
        return best

    @staticmethod
    def _given(said: list, given: tuple) -> float | None:
        """How well the forenames said fit a life's: all in order, or None."""
        at, score = 0, 2.0
        for g in said:
            for j in range(at, len(given)):
                if given[j] == g or len(g) == 1 and given[j].startswith(g):
                    score += (.5 if len(g) == 1 else 1) - .8 * (j - at)
                    at = j + 1
                    break
            else:
                return None
        return score - .8 * (len(given) - at)

    @staticmethod
    def _dates(when: tuple, life: _Life) -> float | None:
        """4 where a year agrees, 3 where it is one out; None where they are
        another's: a year ten out is no misprint."""
        off = [abs(a - b) for a, b in zip(when, (life.born, life.died)) if a and b]
        if not off:
            return 0.0
        return None if min(off) > 1 or max(off) > 9 else 3.0 if min(off) else 4.0

    @staticmethod
    def _met(a: _Life, b: _Life) -> bool:
        """Could the two have been alive together?"""
        def span(x):
            return (x.born or x.died - 70), (x.died or x.born + 70)
        (a0, a1), (b0, b1) = span(a), span(b)
        return a0 <= b1 and b0 <= a1
