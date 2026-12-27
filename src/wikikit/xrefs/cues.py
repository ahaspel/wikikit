"""The marks by which a book refers the reader to another of its articles.

Each book lists its own (`Corpus.reference_cues`), written as it prints them:

    reference_cues=(*before("(q.v.)"), *after("see", "see also", "cf."))

How they are found in the text is the engine's, the same for every book
(`pipeline.stages.elements._references`).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReferenceCue:
    """``mark``, and on which side of it the article's ``name`` stands.
    ``small_caps``: a cue only when the name after it is in small capitals —
    for words too common to be one by themselves ("treated under").
    ``volumes``: the only ones it points to ("[q. v. Suppl. I]")."""
    mark: str
    name: str
    small_caps: bool = False
    volumes: tuple[int, ...] = ()

    def __post_init__(self):
        if self.name not in ("before", "after"):
            raise ValueError(f"{self.mark!r}: the name stands before or after, not {self.name!r}")
        if self.name == "before" and (self.mark[:1] + self.mark[-1:] not in ("()", "[]")
                                      or not self.mark[1:].startswith("q.")):
            raise ValueError(f"{self.mark!r}: a cue after the name is a \"q.v.\" in brackets")


def before(*marks: str, volumes: tuple[int, ...] = ()) -> tuple[ReferenceCue, ...]:
    """Cues the name stands before: "Aristotle (q.v.)"."""
    return tuple(ReferenceCue(m, "before", volumes=volumes) for m in marks)


def after(*marks: str, small_caps: bool = False) -> tuple[ReferenceCue, ...]:
    """Cues the name stands after: "see Aristotle"."""
    return tuple(ReferenceCue(m, "after", small_caps) for m in marks)
