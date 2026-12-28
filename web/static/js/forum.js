/* The filter bar above the discussion. Everything is already on the page, so nothing is fetched. */
const bar = document.querySelector("[data-filters]");
if (bar) setUp(document.querySelector("[data-threads]"));

function setUp(list) {
  const notes = [...list.querySelectorAll(".note")];
  const words = new Map(notes.map((note) => [note, readable(note)]));
  const filters = [...bar.querySelectorAll("[data-filter]")];
  const authors = [...new Set(notes.map((note) => note.dataset.by))];
  bar.querySelector('[data-filter="by"]').append(...authors.map((name) => new Option(name, name)));

  function apply() {
    const { type, by, text } = Object.fromEntries(filters.map((f) => [f.dataset.filter, f.value.trim()]));
    const shows = (note) =>
      (!type || note.dataset.type === type) &&
      (!by || note.dataset.by === by) &&
      text.toLowerCase().split(/\s+/).every((word) => words.get(note).includes(word));
    for (const note of notes) note.hidden = !shows(note);
    const shown = notes.filter((note) => !note.hidden).length;
    bar.querySelector("[data-shown]").textContent = `${shown} / ${notes.length} shown`;
    document.querySelector("[data-nothing]").hidden = shown > 0;
  }

  function sort() {
    const direction = bar.querySelector("[data-sort]").value === "new" ? -1 : 1;
    const threads = [...list.querySelectorAll(".thread")];
    list.append(...threads.sort((a, b) => direction * (a.dataset.at - b.dataset.at)));
  }

  for (const filter of filters) filter.addEventListener("input", apply);
  bar.querySelector("[data-sort]").addEventListener("change", sort);
  bar.addEventListener("click", (event) => {
    const level = event.target.closest("[data-level]");
    if (!level) return;
    list.dataset.level = level.dataset.level;
    for (const other of bar.querySelectorAll("[data-level]")) other.setAttribute("aria-pressed", other === level);
  });
  sort();
  apply();
  bar.hidden = false;
}

/** The note's own words, without its buttons and reply form. */
function readable(note) {
  const copy = note.cloneNode(true);
  for (const extra of copy.querySelectorAll("form, button, .reply-form")) extra.remove();
  return copy.textContent.toLowerCase();
}
