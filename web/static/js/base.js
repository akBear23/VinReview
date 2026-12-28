const KATEX = new URL("../vendor/katex/", import.meta.url);
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
let katexReady;

function loadKatex() {
  katexReady ??= new Promise((resolve, reject) => {
    const css = Object.assign(document.createElement("link"), { rel: "stylesheet", href: new URL("katex.min.css", KATEX) });
    const script = Object.assign(document.createElement("script"), { src: new URL("katex.min.js", KATEX), onload: resolve, onerror: reject });
    document.head.append(css, script);
  });
  return katexReady;
}

/** Turn the `.math` elements render_markdown() produced under `root` into formulas. */
export async function renderMath(root = document) {
  const elements = [...root.querySelectorAll(".math:not([data-rendered])")];
  if (!elements.length) return;
  await loadKatex();
  for (const element of elements) {
    element.dataset.rendered = "";
    katex.render(element.textContent, element, {
      displayMode: element.classList.contains("block"),
      throwOnError: false,
      trust: false,
      maxExpand: 200,
      maxSize: 20,
    });
  }
}

/** POST with the CSRF token. `body` is FormData, URLSearchParams, or an object sent as JSON. */
export function post(url, body) {
  const isForm = body instanceof FormData || body instanceof URLSearchParams;
  return fetch(url, {
    method: "POST",
    headers: {
      "X-CSRFToken": document.querySelector('meta[name="csrf-token"]').content,
      Accept: "application/json",
      ...(isForm ? {} : { "Content-Type": "application/json" }),
    },
    body: isForm ? body : JSON.stringify(body),
  });
}

document.addEventListener("click", async (event) => {
  for (const menu of document.querySelectorAll("details.menu[open]")) {
    if (!menu.contains(event.target)) menu.open = false;
  }
  const tab = event.target.closest(".tabs[data-tabs] > [data-tab]");
  if (tab) showTab(tab);
  const mode = event.target.closest(".markdown-editor [data-mode]");
  if (mode) await switchEditor(mode);
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  const menu = document.querySelector("details.menu[open]");
  if (menu) {
    menu.open = false;
    menu.querySelector("summary").focus();
  }
});

function showTab(tab) {
  for (const other of tab.parentElement.querySelectorAll("[data-tab]")) {
    other.setAttribute("aria-selected", other === tab);
    document.getElementById(other.dataset.tab).hidden = other !== tab;
  }
}

async function switchEditor(button) {
  const editor = button.closest(".markdown-editor");
  const preview = editor.querySelector(".markdown-preview");
  const textarea = editor.querySelector("textarea");
  const previewing = button.dataset.mode === "preview";
  if (previewing) {
    const response = await post("/preview", new URLSearchParams({ text: textarea.value }));
    preview.innerHTML = response.ok ? await response.text() : "Preview is not available right now.";
    await renderMath(preview);
  }
  preview.hidden = !previewing;
  textarea.hidden = previewing;
  for (const other of editor.querySelectorAll("[data-mode]")) other.setAttribute("aria-pressed", other === button);
}

/** Suggest one topic at a time inside a comma-separated input. */
function setUpSuggestions(box) {
  const input = box.querySelector("input");
  const list = box.querySelector("datalist");
  const topics = [...list.options].map((option) => option.value);
  input.setAttribute("list", list.id);
  input.addEventListener("input", () => {
    const typed = input.value.slice(0, input.value.lastIndexOf(",") + 1);
    const prefix = typed && `${typed} `;
    list.replaceChildren(...topics.map((topic) => new Option("", prefix + topic)));
  });
}

/** The email addresses in a search box, one chip per person. */
function setUpPicker(picker) {
  const chips = picker.querySelector(".chips");
  const input = picker.querySelector('input[type="search"]');
  const results = picker.querySelector(".picker-results");

  function add(email, label = email) {
    const taken = [...chips.querySelectorAll("input")].some((chosen) => chosen.value === email);
    if (!taken) {
      const chip = Object.assign(document.createElement("li"), { className: "chip" });
      const remove = Object.assign(document.createElement("button"), { type: "button", textContent: "✕", ariaLabel: `Remove ${label}` });
      const value = Object.assign(document.createElement("input"), { type: "hidden", name: picker.dataset.name, value: email });
      chip.append(Object.assign(document.createElement("span"), { textContent: label }), remove, value);
      chips.append(chip);
    }
    input.value = "";
    results.replaceChildren();
    input.focus();
  }

  function result(text, email, label) {
    const row = document.createElement("li");
    const button = Object.assign(document.createElement("button"), { type: "button", className: "btn-link", textContent: text });
    button.addEventListener("click", () => add(email, label));
    row.append(button);
    return row;
  }

  async function search() {
    const q = input.value.trim();
    const email = q.toLowerCase();
    if (!q) return;
    const response = await fetch(`${picker.dataset.searchUrl}?${new URLSearchParams({ q })}`);
    const { people } = await response.json();
    const rows = people.map((p) => result([p.name, p.email, p.lab].filter(Boolean).join(" · "), p.email, p.name));
    if (EMAIL.test(email) && !people.some((p) => p.email === email)) rows.push(result(`Add ${email}`, email));
    results.replaceChildren(...rows);
    if (!rows.length) results.textContent = "Nobody found. Type a full email address to add someone new.";
  }

  picker.querySelector("[data-find]").addEventListener("click", search);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      search();
    }
  });
  chips.addEventListener("click", (event) => event.target.closest("button")?.closest(".chip").remove());
  // What is typed but not added would be lost without a word.
  input.form.addEventListener("submit", (event) => {
    const typed = input.value.trim().toLowerCase();
    if (EMAIL.test(typed)) {
      add(typed);
    } else if (typed) {
      event.preventDefault();
      const warning = `“${typed}” is not added. Search and choose a person, type a full email address, or clear this box.`;
      results.replaceChildren(Object.assign(document.createElement("li"), { className: "field-error", textContent: warning }));
      input.focus();
    }
  });
}

/** A second click would send the form twice. Runs after the form's own handlers, which may stop it. */
document.addEventListener("submit", (event) => {
  if (event.defaultPrevented || event.target.getAttribute("method") !== "post") return;
  // Not at once: the browser still has to read which button was pressed.
  setTimeout(() => {
    for (const control of event.target.elements) if (control.type === "submit") control.disabled = true;
  });
});
addEventListener("pageshow", () => {
  for (const button of document.querySelectorAll("button:disabled")) button.disabled = false;
});

document.addEventListener("change", ({ target }) => {
  if (target.matches(".file-input input")) {
    target.closest(".file-input").querySelector("output").textContent = target.files[0]?.name ?? "No file chosen";
  }
});

renderMath();
document.querySelectorAll("[data-suggest]").forEach(setUpSuggestions);
document.querySelectorAll(".picker").forEach(setUpPicker);
// A task link such as /papers/7#close opens that dialog.
const linked = document.getElementById(location.hash.slice(1));
if (linked?.popover) linked.showPopover();
