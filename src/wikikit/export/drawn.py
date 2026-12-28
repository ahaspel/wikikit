"""A diagram set as a table, drawn in plain characters.

A family tree is laid on a grid of narrow columns, its lines the borders of the
cells (`table-layout:fixed`).  Spread out as a Markdown table it says each name
once for every column it spans, and nothing of who descends from whom.  Drawn
in a fixed-width block it is the tree again.
"""
from dataclasses import dataclass

#: Characters to a column of the grid.
STEP = 2
_UP, _DOWN, _LEFT, _RIGHT = 1, 2, 4, 8
_LINE = {_UP: "│", _DOWN: "│", _UP | _DOWN: "│", _LEFT: "─", _RIGHT: "─", _LEFT | _RIGHT: "─",
         _DOWN | _RIGHT: "┌", _DOWN | _LEFT: "┐", _UP | _RIGHT: "└", _UP | _LEFT: "┘",
         _DOWN | _LEFT | _RIGHT: "┬", _UP | _LEFT | _RIGHT: "┴", _UP | _DOWN | _RIGHT: "├",
         _UP | _DOWN | _LEFT: "┤", _UP | _DOWN | _LEFT | _RIGHT: "┼"}


@dataclass
class Cell:
    text: str
    style: str = ""
    columns: int = 1
    rows: int = 1
    row: int = 0
    at: int = 0

    def edge(self, side: str) -> bool:
        return f"border-{side}:" in self.style

    @property
    def low(self) -> bool:
        """A cell with a height of its own (none, or half a line's) holds a
        line of the diagram and no words."""
        return "height:0" in self.style.replace("line-height:0", "")


def _placed(rows: list[list[Cell]]) -> list[Cell]:
    taken, out = set(), []
    for r, row in enumerate(rows):
        at = 0
        for cell in row:
            while (r, at) in taken:
                at += 1
            cell.row, cell.at = r, at
            taken |= {(r + i, at + j) for i in range(cell.rows) for j in range(cell.columns)}
            out.append(cell)
            at += cell.columns
    return out


def draw(rows: list[list[Cell]]) -> str:
    cells = _placed(rows)
    # the lines each row takes: one for a rule along its top, one for its words
    lines: list[tuple[int, str]] = []
    for r in range(len(rows)):
        here = [c for c in cells if c.row == r]
        if any(c.edge("top") for c in here):
            lines.append((r, "rule"))
        if any(c.text or c.edge("left") or c.edge("right") for c in here if not c.edge("top") or not c.low) \
                or not all(c.low for c in here):
            lines.append((r, "words"))
    width = STEP * max(c.at + c.columns for c in cells) + 1
    marks = [[0] * width for _ in lines]
    words = [[""] * width for _ in lines]
    for c in cells:
        a, b = STEP * c.at, STEP * (c.at + c.columns)
        for n, (r, kind) in enumerate(lines):
            if not c.row <= r < c.row + c.rows:
                continue
            ruled = kind == "rule" and r == c.row and c.edge("top")
            if ruled:
                for x in range(a, b):
                    marks[n][x] |= _RIGHT
                    marks[n][x + 1] |= _LEFT
            for x, side in ((a, "left"), (b, "right")):
                if c.edge(side):
                    marks[n][x] |= _DOWN if ruled else _UP | _DOWN
            if c.text and kind == "words" and r == c.row:
                if "text-align:right" in c.style:
                    x = b - 1 - len(c.text)
                elif "text-align:left" in c.style:
                    x = a + 2 * c.edge("left")
                else:
                    x = a + max(0, (b - a - len(c.text)) // 2)
                spot = words[n][x:x + len(c.text)]
                if x < 0 or x + len(c.text) > width or any(spot):
                    raise ValueError(f"no room to draw {c.text!r}")
                words[n][x:x + len(c.text)] = list(c.text)
    # a line that comes down onto a rule joins it
    for n in range(1, len(lines)):
        for x in range(width):
            if marks[n][x] & (_LEFT | _RIGHT) and marks[n - 1][x] & _DOWN:
                marks[n][x] |= _UP
    return "\n".join("".join(w or _LINE.get(m, " ") for w, m in zip(*pair)).rstrip()
                     for pair in zip(words, marks))
