// Each run calls the same replay() as the local Python demo.
const runtimeURL = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/";
let ready;

async function loadSource(name) {
  const response = await fetch(new URL(name, import.meta.url));
  if (!response.ok) throw new Error("Could not load " + name);
  return response.text();
}

async function prepare() {
  const { loadPyodide } = await import(runtimeURL + "pyodide.mjs");
  const [python, store, demo] = await Promise.all([
    loadPyodide({ indexURL: runtimeURL }),
    loadSource("late_reply_check.py"),
    loadSource("deletion_demo.py"),
  ]);
  python.FS.writeFile("late_reply_check.py", store);
  python.FS.writeFile("deletion_demo.py", demo);
  python.runPython("from deletion_demo import replay\nfrom dataclasses import asdict\nimport json");
  return python;
}

self.onmessage = async ({ data: order }) => {
  if (order !== "delete" && order !== "reply") return;
  let failure = "loadError";
  try {
    ready ??= prepare();
    const python = await ready;
    failure = "runError";
    self.postMessage({ type: "running" });
    python.globals.set("delete_first", order === "delete");
    const json = python.runPython("json.dumps(asdict(replay(delete_first=delete_first)))");
    self.postMessage({ type: "done", result: JSON.parse(json) });
  } catch (error) {
    console.error(error);
    self.postMessage({ type: failure });
  }
};
