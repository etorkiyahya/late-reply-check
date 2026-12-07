const copy = {
  en: {
    idle: "Choose an order to run the experiment.",
    loading: "Loading Python and SQLite…",
    running: "Running the example and counting the saved rows…",
    loadError: "The browser could not load Python. Check your connection and choose an order to retry, or use the local Python link below.",
    runError: "The experiment could not finish. Choose an order to retry, or run it locally with Python.",
    delete: "The worker tried to save after deletion.",
    reply: "The worker tried to save before deletion.",
    saved: "Saved",
    rejected: "Rejected",
  },
  "ar-MA": {
    idle: "اختار الترتيب باش تبدا التجربة.",
    loading: "كيتحمّلو Python وSQLite…",
    running: "التجربة خدامة ودابا غادي نحسبو الردود اللي بقاو…",
    loadError: "المتصفح ما قدرش يحمّل Python. تفقّد الإنترنت وعاود اختار الترتيب، أو استعمل رابط التشغيل المحلي لتحت.",
    runError: "التجربة ما كملاتش. عاود اختار الترتيب، أو شغّلها بـ Python عندك.",
    delete: "محاولة تسجيل الردّ كانت من بعد الحذف.",
    reply: "محاولة تسجيل الردّ كانت قبل الحذف.",
    saved: "تسجّل",
    rejected: "ترفض",
  },
};

const byId = (id) => document.getElementById(id);
const languageButton = byId("language");
const buttons = [...document.querySelectorAll("[data-order]")];
const labels = [...document.querySelectorAll("[data-ar]")].map((element) => ({
  element,
  en: element.textContent,
  "ar-MA": element.dataset.ar,
}));
let language = navigator.language.toLowerCase().startsWith("ar") ? "ar-MA" : "en";
let phase = "idle";
let order;
let result;
let worker;
let timer;

function render() {
  const words = copy[language];
  const busy = phase === "loading" || phase === "running";
  for (const button of buttons) {
    button.setAttribute("aria-pressed", String(button.dataset.order === order));
    button.setAttribute("aria-disabled", String(busy));
  }
  byId("observations").hidden = phase !== "done";
  if (phase !== "done") {
    byId("status").textContent = words[phase];
    return;
  }
  byId("status").textContent = words[order];
  const spokenCount = document.createElement("span");
  spokenCount.className = "sr-only";
  spokenCount.textContent = " " + byId("deleted-label").textContent + ": " + result.deleted_rows + ".";
  byId("status").append(spokenCount);
  byId("deleted-count").textContent = result.deleted_rows;
  byId("other-count").textContent = result.other_rows;
  byId("first-write").textContent = result.worker_saved ? words.saved : words.rejected;
  byId("retry-write").textContent = result.retry_saved ? words.saved : words.rejected;
}

function setLanguage() {
  const arabic = language === "ar-MA";
  document.documentElement.lang = language;
  document.documentElement.dir = arabic ? "rtl" : "ltr";
  for (const label of labels) label.element.textContent = label[language];
  languageButton.textContent = arabic ? "English" : "الدارجة";
  languageButton.lang = arabic ? "en" : "ar-MA";
  render();
}

function failed(reason) {
  clearTimeout(timer);
  worker?.terminate();
  worker = undefined;
  phase = reason;
  render();
}

function start(selectedOrder) {
  if (phase === "loading" || phase === "running") return;
  order = selectedOrder;
  phase = worker ? "running" : "loading";
  render();
  if (matchMedia("(max-width: 43rem)").matches) {
    document.querySelector(".result").scrollIntoView({ block: "nearest" });
  }
  try {
    if (!worker) {
      worker = new Worker(new URL("./playground-worker.js", import.meta.url), { type: "module" });
      worker.onerror = () => failed(phase === "running" ? "runError" : "loadError");
      worker.onmessage = ({ data }) => {
        if (data.type === "loadError" || data.type === "runError") {
          failed(data.type);
          return;
        }
        phase = data.type;
        if (phase === "done") {
          clearTimeout(timer);
          result = data.result;
        }
        render();
      };
    }
    timer = setTimeout(() => failed(phase === "running" ? "runError" : "loadError"), 120_000);
    worker.postMessage(order);
  } catch {
    failed("loadError");
  }
}

languageButton.hidden = false;
languageButton.addEventListener("click", () => {
  language = language === "en" ? "ar-MA" : "en";
  setLanguage();
});
for (const button of buttons) {
  button.disabled = false;
  button.addEventListener("click", () => start(button.dataset.order));
}
setLanguage();
