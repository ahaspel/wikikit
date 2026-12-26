"""The names a reader knows an article by, when the book heads it otherwise.

Anthon's Horace is under *Horatius* and his Livy the fourth man called *Livius*:
a reader who types "Livy" finds neither.  A book lists such names in
``known_as.json``, by the title as the book prints it:

    {"Livius": {"Livy": "IV", "Livius Andronicus": "I"}, "Aristotĕles": {"Aristotle": ""}}

each with the numbered part it means, or "" for the whole article.  They are
SEARCHED, never printed as a title: the article carries them as ``known_as``,
the index holds them, and a result says which one it matched.
"""
import json
from collections import defaultdict


def known_names(book) -> dict[str, dict[str, str]]:
    if "known_as.json" not in book.data_files:
        return {}
    return json.loads(book.data("known_as.json").read_text(encoding="utf-8"))


def attach(payloads, names: dict[str, dict[str, str]]) -> int:
    """Give each rendered article its names.  A title no article bears, or two
    do, or a part the article has not got, stops the build: a name must lead
    somewhere, and to one place."""
    by_title = defaultdict(list)
    for d in payloads:
        if d["title"] in names and d.get("article_type", "article") == "article":
            by_title[d["title"]].append(d)
    count, wrong = 0, []
    for title, known in names.items():
        if len(by_title[title]) != 1:
            wrong.append(f"{title}: {len(by_title[title])} articles")
            continue
        [d] = by_title[title]
        d["known_as"] = []
        for name, part in known.items():
            section = part.lower()
            if section and f'id="section-{section}"' not in d["rendered_html"]:
                wrong.append(f"{title}: no part {part} for {name}")
            d["known_as"].append({"name": name, **({"section": section} if section else {})})
            count += 1
    if wrong:
        raise ValueError("known_as.json names what the book has not got: " + "; ".join(wrong))
    return count
