/* The draft viewer: PDF.js, highlights kept in PDF page units, and the review form beside it. */
import { getDocument, GlobalWorkerOptions } from "../vendor/pdfjs/pdf.min.mjs";
import { EventBus, LinkTarget, PDFLinkService, PDFViewer } from "../vendor/pdfjs/pdf_viewer.mjs";
import { post, renderMath } from "./base.js";

const VENDOR = new URL("../vendor/pdfjs/", import.meta.url);
const LINKS_BUT_NO_FORMS = 1; // PDF.js AnnotationMode.ENABLE
const MAX_QUOTE = 5000; // core.actions.MAX_QUOTE
GlobalWorkerOptions.workerSrc = new URL("pdf.worker.min.mjs", VENDOR).href;

const root = document.querySelector(".review-page");
const find = (selector) => root.querySelector(selector);
const frame = find(".pdf-frame");
const container = find(".pdf-scroll");
const comments = find("[data-comments]");
const popup = find("[data-popup]");
const highlights = JSON.parse(find('script[type="application/json"]').textContent);
let pending = null;
let activeId = null;

const eventBus = new EventBus();
const linkService = new PDFLinkService({
  eventBus,
  externalLinkTarget: LinkTarget.BLANK,
  externalLinkRel: "noopener noreferrer nofollow",
});
const viewer = new PDFViewer({ container, eventBus, linkService, annotationMode: LINKS_BUT_NO_FORMS });
linkService.setViewer(viewer);

/** POST that fails loudly, also when an expired session redirects to the login page. */
async function send(url, body) {
  // Logging in again in another tab changes the token, and this page must not be reloaded to get it.
  const [, token] = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/) ?? [];
  if (token) document.querySelector('meta[name="csrf-token"]').content = token;
  const response = await post(url, body).catch(() => null);
  if (!response) throw new Error("The server cannot be reached. Nothing was saved.");
  if (response.redirected || response.status === 403) {
    throw new Error("You are logged out. Log in again in another tab, then retry here.");
  }
  if (response.ok) return response;
  const { errors, fields } = await response.json().catch(() => ({}));
  const message = errors?.join(" ") ?? "That did not work, and nothing was saved. Reload the page and try again.";
  throw Object.assign(new Error(message), { fields });
}

// Opening the PDF. Range loading stays off, so one open is one request and one log line.

async function open() {
  const status = find("[data-status]");
  try {
    const pdf = await getDocument({
      url: root.dataset.file,
      disableRange: true,
      disableAutoFetch: true,
      cMapUrl: new URL("cmaps/", VENDOR).href,
      standardFontDataUrl: new URL("standard_fonts/", VENDOR).href,
      wasmUrl: new URL("wasm/", VENDOR).href,
      iccUrl: new URL("iccs/", VENDOR).href,
    }).promise;
    viewer.setDocument(pdf);
    linkService.setDocument(pdf);
    status.hidden = true;
  } catch (error) {
    console.error(error);
    status.textContent = "This PDF could not be shown. Try downloading it.";
  }
}

eventBus.on("pagesinit", () => {
  viewer.currentScaleValue = "page-width";
  const pageNumber = find("[data-page-number]");
  pageNumber.max = viewer.pagesCount;
  pageNumber.disabled = false;
  find("[data-page-count]").textContent = viewer.pagesCount;
  goToHash();
});
eventBus.on("pagechanging", ({ pageNumber }) => (find("[data-page-number]").value = pageNumber));
eventBus.on("scalechanging", ({ scale, presetValue }) => {
  const select = find("[data-scale]");
  const value = presetValue ?? String(scale);
  const known = [...select.options].some((option) => option.value === value);
  select.value = known ? value : "custom";
  select.querySelector('[value="custom"]').textContent = `${Math.round(scale * 100)}%`;
});
find("[data-page-number]").addEventListener("change", ({ target }) => {
  const wanted = Number(target.value);
  if (wanted >= 1 && wanted <= viewer.pagesCount) viewer.currentPageNumber = wanted;
  else target.value = viewer.currentPageNumber;
});
find("[data-scale]").addEventListener("change", ({ target }) => (viewer.currentScaleValue = target.value));
find('[data-zoom="in"]').addEventListener("click", () => viewer.increaseScale());
find('[data-zoom="out"]').addEventListener("click", () => viewer.decreaseScale());

// Highlights. Boxes are drawn as percentages of the page, so they follow the page at any zoom.

function draw(pageNumber) {
  const view = viewer.getPageView(pageNumber - 1);
  if (!view?.div) return;
  view.div.querySelector(".highlight-layer")?.remove();
  const here = [...highlights, ...(pending ? [pending] : [])].filter((h) => h.page === pageNumber);
  if (!here.length) return;
  const layer = Object.assign(document.createElement("div"), { className: "highlight-layer" });
  const { width, height } = view.viewport;
  for (const highlight of here) {
    for (const [x0, y0, x1, y1] of highlight.rects) {
      const [ax, ay] = view.viewport.convertToViewportPoint(x0, y0);
      const [bx, by] = view.viewport.convertToViewportPoint(x1, y1);
      const box = Object.assign(document.createElement("div"), { className: "highlight-box" });
      box.dataset.id = highlight.id ?? "";
      box.classList.toggle("is-pending", highlight === pending);
      box.classList.toggle("is-active", highlight.id === activeId);
      box.style.left = `${(Math.min(ax, bx) / width) * 100}%`;
      box.style.top = `${(Math.min(ay, by) / height) * 100}%`;
      box.style.width = `${(Math.abs(bx - ax) / width) * 100}%`;
      box.style.height = `${(Math.abs(by - ay) / height) * 100}%`;
      layer.append(box);
    }
  }
  view.div.append(layer);
}

eventBus.on("pagerendered", ({ pageNumber }) => draw(pageNumber));

function activate(id) {
  activeId = id;
  for (const row of comments?.children ?? []) row.classList.toggle("is-active", Number(row.dataset.id) === id);
  for (const page of new Set(highlights.map((h) => h.page))) draw(page);
}

function goTo(id) {
  const highlight = highlights.find((h) => h.id === id);
  if (!highlight) return;
  const top = Math.max(...highlight.rects.map((rect) => rect[3]));
  const place = highlight.rects.length ? [null, { name: "XYZ" }, null, top + 60, null] : undefined;
  viewer.scrollPageIntoView({ pageNumber: highlight.page, destArray: place });
  activate(id);
}

function goToHash() {
  const [, id] = location.hash.match(/^#highlight-(\d+)$/) ?? [];
  if (id) goTo(Number(id));
}
addEventListener("hashchange", goToHash);

function showComment(id) {
  activate(id);
  document.querySelector('[data-tab="comments"]')?.click();
  comments?.querySelector(`[data-id="${id}"]`)?.scrollIntoView({ block: "nearest" });
}

container.addEventListener("click", ({ clientX, clientY }) => {
  if (!getSelection().isCollapsed) return;
  const hit = [...container.querySelectorAll(".highlight-box:not(.is-pending)")].find((box) => {
    const { left, right, top, bottom } = box.getBoundingClientRect();
    return clientX >= left && clientX <= right && clientY >= top && clientY <= bottom;
  });
  if (hit) showComment(Number(hit.dataset.id));
});

comments?.addEventListener("click", async ({ target }) => {
  const row = target.closest("[data-id]");
  if (target.closest("[data-go]")) goTo(Number(row.dataset.id));
  const button = target.closest("[data-delete]");
  if (!button) return;
  button.disabled = true;
  try {
    await send(root.dataset.delete.replace("/0/", `/${row.dataset.id}/`), {});
  } catch (error) {
    button.disabled = false;
    alert(error.message);
    return;
  }
  const [gone] = highlights.splice(highlights.findIndex((h) => h.id === Number(row.dataset.id)), 1);
  row.remove();
  draw(gone.page);
  countComments();
});

function countComments() {
  find("[data-comment-count]").textContent = comments.children.length;
  find("[data-no-comments]").hidden = comments.children.length > 0;
}

async function addComment({ id, page, quote, body }) {
  const row = find("[data-comment-template]").content.firstElementChild.cloneNode(true);
  row.dataset.id = id;
  row.dataset.page = page;
  row.querySelector("[data-page-label]").textContent = page;
  row.querySelector("q").textContent = quote;
  row.querySelector("q").hidden = !quote;
  const next = [...comments.children].find((other) => Number(other.dataset.page) > page);
  comments.insertBefore(row, next ?? null);
  countComments();
  if (!body) return;
  const text = row.querySelector(".prose");
  text.textContent = body;
  const rendered = await send(root.dataset.preview, new URLSearchParams({ text: body })).catch(() => null);
  if (!rendered) return;
  text.innerHTML = await rendered.text();
  await renderMath(text);
}

// Selecting text. Boxes come from the text nodes, not the whole range: the range also covers empty layers.

/** One box per run of text, joined along each line. */
function lineBoxes(range, layer) {
  const lines = [];
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (!range.intersectsNode(node)) continue;
    const part = document.createRange();
    part.setStart(node, node === range.startContainer ? range.startOffset : 0);
    part.setEnd(node, node === range.endContainer ? range.endOffset : node.length);
    if (!part.toString().trim()) continue;
    for (const { left, right, top, bottom } of part.getClientRects()) {
      if (right - left < 0.5 || bottom - top < 0.5) continue;
      const last = lines.at(-1);
      const overlap = last && Math.min(bottom, last.bottom) - Math.max(top, last.top);
      const lineHeight = bottom - top;
      if (last && overlap > lineHeight / 2 && left - last.right < lineHeight && left >= last.left) {
        last.right = Math.max(last.right, right);
        last.top = Math.min(last.top, top);
        last.bottom = Math.max(last.bottom, bottom);
      } else {
        lines.push({ left, right, top, bottom });
      }
    }
  }
  return lines;
}

function toPdfRects(boxes, view) {
  const { left, top } = view.div.getBoundingClientRect();
  const { clientLeft, clientTop, clientWidth, clientHeight } = view.div;
  const point = (x, y) =>
    view.viewport.convertToPdfPoint(
      ((x - left - clientLeft) / clientWidth) * view.viewport.width,
      ((y - top - clientTop) / clientHeight) * view.viewport.height,
    );
  return boxes.map((box) => {
    const [ax, ay] = point(box.left, box.top);
    const [bx, by] = point(box.right, box.bottom);
    const rect = [Math.min(ax, bx), Math.min(ay, by), Math.max(ax, bx), Math.max(ay, by)];
    return rect.map((value) => Math.round(value * 100) / 100);
  });
}

function readSelection() {
  const selection = getSelection();
  if (!selection.rangeCount || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  const found = [];
  for (const layer of container.querySelectorAll(".textLayer")) {
    if (!range.intersectsNode(layer)) continue;
    const boxes = lineBoxes(range, layer);
    if (boxes.length) found.push({ page: Number(layer.closest(".page").dataset.pageNumber), boxes });
  }
  if (!found.length) return null;
  const [{ page, boxes }] = found;
  const highlight = {
    page,
    rects: toPdfRects(boxes, viewer.getPageView(page - 1)),
    quote: selection.toString().replace(/\s+/g, " ").trim(),
  };
  let problem = "";
  if (found.length > 1) problem = "Select text on one page at a time.";
  else if (highlight.quote.length > MAX_QUOTE) problem = "Select a shorter passage.";
  return { highlight, below: boxes.at(-1), problem };
}

function openPopup(highlight, { left, bottom }, problem = "") {
  closePopup();
  pending = highlight;
  draw(highlight.page);
  find("[data-popup-title]").textContent = highlight.rects.length ? "Comment" : `Comment on page ${highlight.page}`;
  find("[data-popup-error]").textContent = problem;
  popup.querySelector('[type="submit"]').disabled = Boolean(problem);
  popup.hidden = false;
  const box = frame.getBoundingClientRect();
  const within = (value, max) => `${Math.max(8, Math.min(value, max - 8))}px`;
  popup.style.left = within(left - box.left, box.width - popup.offsetWidth);
  popup.style.top = within(bottom - box.top + 6, box.height - popup.offsetHeight);
}

function closePopup() {
  popup.hidden = true;
  const page = pending?.page;
  pending = null;
  if (page) draw(page);
}

function setUpHighlighting() {
  const body = popup.querySelector("textarea");
  document.addEventListener("pointerup", (event) => {
    if (popup.contains(event.target)) return;
    // The browser clears an old selection only after this event.
    setTimeout(() => {
      const selected = readSelection();
      if (selected) openPopup(selected.highlight, selected.below, selected.problem);
      else if (container.contains(event.target) && !body.value.trim()) closePopup();
    });
  });
  find("[data-page-note]").addEventListener("click", () => {
    const { left, top } = frame.getBoundingClientRect();
    openPopup({ page: viewer.currentPageNumber, rects: [], quote: "" }, { left: left + 20, bottom: top + 20 });
    body.focus();
  });
  find("[data-popup-cancel]").addEventListener("click", () => {
    body.value = "";
    closePopup();
  });
  popup.addEventListener("keydown", (event) => {
    if (event.key === "Escape") find("[data-popup-cancel]").click();
  });
  popup.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = popup.querySelector('[type="submit"]');
    const highlight = { ...pending, body: body.value };
    button.disabled = true;
    try {
      const { id } = await (await send(root.dataset.highlights, highlight)).json();
      highlights.push({ id, ...highlight });
      body.value = "";
      getSelection().removeAllRanges();
      closePopup();
      draw(highlight.page);
      await addComment({ id, ...highlight });
    } catch (error) {
      find("[data-popup-error]").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

// The review form is sent without leaving the page, so saving neither reopens the PDF nor loses text.

function setUpReview(form) {
  const errors = form.querySelector("[data-review-errors]");
  const saved = form.querySelector("[data-saved]");
  let unsaved = false;

  function showErrors({ message, fields = {} }) {
    const loose = [];
    for (const [name, texts] of Object.entries(fields)) {
      const field = form.querySelector(`[name="${CSS.escape(name)}"]`)?.closest(".field");
      const error = Object.assign(document.createElement("div"), { className: "field-error", textContent: texts.join(" ") });
      if (field) field.append(error);
      else loose.push(...texts);
    }
    const first = form.querySelector(".field-error");
    errors.textContent = [first && "Some answers need a change. See the notes above.", ...loose].filter(Boolean).join(" ") || message;
    errors.hidden = false;
    first?.scrollIntoView({ block: "center" });
  }

  form.addEventListener("input", () => {
    unsaved = true;
    saved.textContent = "";
  });
  addEventListener("beforeunload", (event) => {
    if (unsaved || popup.querySelector("textarea").value.trim()) event.preventDefault();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const { submitter } = event;
    const buttons = form.querySelectorAll('[type="submit"]');
    errors.hidden = true;
    form.querySelectorAll(".field-error").forEach((old) => old.remove());
    const answers = new FormData(form, submitter);
    answers.delete("csrfmiddlewaretoken"); // send() puts the current one in a header
    unsaved = false;
    buttons.forEach((button) => (button.disabled = true));
    try {
      // Not form.action: the buttons are named "action" and hide that property.
      await send(form.getAttribute("action"), answers);
      if (submitter?.value === "submit") {
        location.assign(root.dataset.forum);
        return;
      }
      saved.textContent = `Saved at ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
    } catch (error) {
      unsaved = true;
      showErrors(error);
    }
    buttons.forEach((button) => (button.disabled = false));
  });
}

if (popup) {
  setUpHighlighting();
  setUpReview(find("[data-review]"));
}
open();
