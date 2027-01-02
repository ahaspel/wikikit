// Who was alive, born or dead in the years a reader asks for (the Topics page).
//
// A life is [as shown, kind, from, from in doubt, to, to in doubt], the kinds
// being life, fl (flourished), born and died (only that year known).  The
// answer is "surely", "possibly" where the book itself is in doubt, or null.
(function () {
  const LONG = 80;      // how far a life may reach past the one year known of it
  const NEAR = 20;      // how far past the years a person is known to have flourished
  const SLACK = 10;     // how far out a doubtful year may be

  // "1750", "1740-1760", "1740-60" -> {event, from, to}; null if it is neither.
  function parse(event, words) {
    const m = String(words).trim().match(/^(\d{3,4})(?:\s*[-\u2013\u2014]\s*(\d{1,4}))?$/);
    if (!m) return null;
    const to = m[2] ? (m[2].length < m[1].length ? m[1].slice(0, m[1].length - m[2].length) + m[2] : m[2]) : m[1];
    return +to < +m[1] ? null : { event, from: +m[1], to: +to };
  }

  function match(life, asked) {
    const [, kind, from, fromDoubt, to, toDoubt] = life;
    const meets = (a, b) => a <= asked.to && b >= asked.from;
    if (asked.event !== "alive") {
      const [year, doubt] = asked.event === "born" ? [from, fromDoubt] : [to, toDoubt];
      if (kind === "fl" || year === null || !meets(year, year)) return null;
      return doubt ? "possibly" : "surely";
    }
    const [sure, maybe] = {
      life: [[from + (fromDoubt ? SLACK : 0), to - (toDoubt ? SLACK : 0)], [from, to]],
      fl: [fromDoubt ? null : [from, to], fromDoubt ? [from, to] : [from - NEAR, to + NEAR]],
      born: [fromDoubt ? null : [from, from], [from, from + LONG]],
      died: [toDoubt ? null : [to, to], [to - LONG, to]],
    }[kind];
    if (sure && sure[0] <= sure[1] && meets(...sure)) return "surely";
    return meets(...maybe) ? "possibly" : null;
  }

  const api = { parse, match };
  if (typeof module !== "undefined") module.exports = api; else window.LifeDates = api;
})();
