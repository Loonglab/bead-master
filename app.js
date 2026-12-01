const state = {
  file: null,
  sourceUrl: null,
  selectedGrid: "auto",
  primary: null,
  economy: null,
  worker: null,
  generationId: 0,
  generating: false,
  patternUrl: null,
  lastFocusedElement: null,
};

const $ = (id) => document.getElementById(id);
const input = $("fileInput");
const preview = $("sourcePreview");
const dropzone = $("dropzone");
const gridOptions = $("gridOptions");
const generateButton = $("generateButton");
const result = $("result");
const progress = $("progress");
const progressText = $("progressText");
const patternPreview = $("patternPreview");
const imageViewer = $("imageViewer");
const viewerImage = $("viewerImage");
const viewerCanvas = $("imageViewerCanvas");
const viewerZoom = $("viewerZoom");
const siteShell = document.querySelector(".shell");

function toast(message) {
  const node = document.createElement("div");
  node.className = "toast";
  node.textContent = message;
  document.body.append(node);
  window.setTimeout(() => node.remove(), 3100);
}

function formatCm(value) {
  return value.toFixed(2) + "cm";
}

function stockFor(count) {
  return Math.max(10, Math.ceil(count * 1.1 / 10) * 10);
}

function setViewerZoomed(zoomed) {
  viewerCanvas.classList.toggle("is-zoomed", zoomed);
  viewerZoom.setAttribute("aria-pressed", String(zoomed));
  viewerZoom.textContent = zoomed ? "适应屏幕" : "放大";
  if (!zoomed) viewerCanvas.scrollTo({ left: 0, top: 0 });
}

function closePatternViewer(restoreFocus = true) {
  if (imageViewer.hidden) return;
  imageViewer.hidden = true;
  setViewerZoomed(false);
  siteShell.removeAttribute("aria-hidden");
  siteShell.inert = false;
  document.body.classList.remove("viewer-open");
  if (restoreFocus && state.lastFocusedElement && document.contains(state.lastFocusedElement)) {
    state.lastFocusedElement.focus({ preventScroll: true });
  }
  state.lastFocusedElement = null;
}

function clearPatternPreview() {
  closePatternViewer(false);
  if (state.patternUrl) URL.revokeObjectURL(state.patternUrl);
  state.patternUrl = null;
  patternPreview.removeAttribute("src");
  viewerImage.removeAttribute("src");
}

function openPatternViewer() {
  if (!state.patternUrl || !state.primary) {
    toast("施工图生成完成后可查看高清图。");
    return;
  }
  state.lastFocusedElement = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  setViewerZoomed(false);
  viewerImage.src = state.patternUrl;
  imageViewer.hidden = false;
  siteShell.setAttribute("aria-hidden", "true");
  siteShell.inert = true;
  document.body.classList.add("viewer-open");
  $("closePatternViewer").focus({ preventScroll: true });
}

function setFile(file) {
  if (!file) return;
  if (!/image\/(png|jpeg|webp|bmp|x-ms-bmp)/.test(file.type) && !/\.bmp$/i.test(file.name)) {
    toast("请上传 PNG、JPG、WebP 或 BMP 图片。");
    return;
  }
  if (file.size > 30 * 1024 * 1024) {
    toast("图片超过 30MB，请先压缩后再试。");
    return;
  }
  state.generationId++;
  if (state.worker) {
    state.worker.terminate();
    state.worker = null;
  }
  clearPatternPreview();
  state.primary = null;
  state.economy = null;
  result.hidden = true;
  if (state.sourceUrl) URL.revokeObjectURL(state.sourceUrl);
  state.file = file;
  state.sourceUrl = URL.createObjectURL(file);
  preview.src = state.sourceUrl;
  preview.hidden = false;
  $("dropCopy").hidden = true;
  $("fileName").textContent = "已选择：" + file.name;
  $("fileName").hidden = false;
  $("settingsPanel").setAttribute("aria-disabled", "false");
  setGenerating(false);
  generateButton.disabled = false;
}

$("trySample").addEventListener("click", async () => {
  const generation = state.generationId;
  try {
    const response = await fetch("./assets/bead-master-icon.png");
    if (!response.ok) throw new Error();
    const image = await response.blob();
    if (state.generationId === generation) {
      setFile(new File([image], "拼豆大师示例.png", { type: "image/png" }));
    }
  } catch {
    toast("示例图加载失败，请重试或选择自己的图片。");
  }
});

input.addEventListener("change", () => setFile(input.files && input.files[0]));
dropzone.addEventListener("dragover", (event) => event.preventDefault());
dropzone.addEventListener("drop", (event) => {
  event.preventDefault();
  setFile(event.dataTransfer.files && event.dataTransfer.files[0]);
});

gridOptions.addEventListener("click", (event) => {
  const target = event.target.closest("button[data-grid]");
  if (!target) return;
  state.selectedGrid = target.dataset.grid;
  $("customGrid").value = "";
  gridOptions.querySelectorAll("button").forEach((button) => {
    button.classList.toggle("selected", button === target);
  });
  const manual = state.selectedGrid !== "auto";
  $("sizeHint").textContent = manual && Number(state.selectedGrid) > 104
    ? "约 40.56cm，适合高细节大图"
    : "默认成品不超过 35cm";
});

$("colorsRange").addEventListener("input", (event) => {
  $("colorsValue").textContent = event.target.value + " 色";
});

function options() {
  return {
    grid: $("customGrid").value.trim().replace(/[×*]/g, "x") || state.selectedGrid,
    maxColors: $("colorsRange").value,
    removeWhite: String($("removeWhite").checked),
    clearEdges: String($("clearEdges").checked),
    includeEconomy: String($("economy").checked),
    economyColors: $("economyColors").value,
    maxCm: $("maxCm").value,
    title: $("chartTitle").value.trim(),
    palette: $("palette").value,
  };
}

function setGenerating(active, message) {
  state.generating = active;
  result.classList.toggle("is-generating", active);
  generateButton.disabled = active || !state.file;
  generateButton.textContent = active ? "正在生成…" : "生成拼豆图纸";
  progress.hidden = !active;
  progress.classList.toggle("is-running", active);
  progressText.textContent = active ? (message || "正在识别主体与细节…") : "";
  if (active) {
    result.hidden = false;
    result.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function finishGeneration(runId) {
  if (runId !== state.generationId) return false;
  if (state.worker) {
    state.worker.terminate();
    state.worker = null;
  }
  setGenerating(false);
  return true;
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}

function csvFor(data) {
  const rows = [
    ["拼豆大师 · MARD 221 用豆清单"],
    ["图纸规格", data.cols + " × " + data.rows + " 格"],
    ["成品尺寸", formatCm(data.cols * 0.26) + " × " + formatCm(data.rows * 0.26)],
    ["预计用豆", data.beads + " 颗"],
    ["需要底板", data.boardSetup],
    [],
    ["MARD 色号", "HEX", "RGB", "用量（颗）", "建议备量（颗）"],
    ...data.colors.map((color) => ["MARD 221 " + color.code, color.hex, color.rgb.join(", "), color.count, stockFor(color.count)]),
  ];
  return "\ufeff" + rows.map((row) => row.map((value) => '"' + String(value).replaceAll('"', '""') + '"').join(",")).join("\n");
}

function renderMetrics(data) {
  const items = [
    ["图纸规格", data.cols + " × " + data.rows + " 格"],
    ["成品尺寸", formatCm(data.cols * 0.26) + " × " + formatCm(data.rows * 0.26)],
    ["预计用豆", data.beads.toLocaleString() + " 颗"],
    ["需要底板", data.boardSetup],
  ];
  const target = $("metrics");
  target.replaceChildren();
  for (const item of items) {
    const node = document.createElement("div");
    const label = document.createElement("span");
    const value = document.createElement("b");
    node.className = "metric";
    label.textContent = item[0];
    value.textContent = item[1];
    node.append(label, value);
    target.append(node);
  }
}

function renderLegend(data) {
  const legend = $("legend");
  legend.replaceChildren();
  for (const color of data.colors) {
    const item = document.createElement("div");
    const swatch = document.createElement("span");
    const copy = document.createElement("div");
    const name = document.createElement("b");
    const values = document.createElement("small");
    item.className = "legend-item";
    swatch.className = "swatch";
    swatch.style.background = color.hex;
    name.textContent = "MARD 221 " + color.code + " · " + color.count + "颗";
    values.textContent = color.hex + " · RGB " + color.rgb.join(", ") + " · 备 " + stockFor(color.count) + "颗";
    copy.append(name, values);
    item.append(swatch, copy);
    legend.append(item);
  }
}

function adaptResult(summary, bytes, colorTable) {
  if (!summary || !bytes) return null;
  const colors = summary.codes.map((code, index) => {
    const color = colorTable.find(entry => entry.code === code);
    const rgb = color.rgb || color.hex.match(/[a-f\d]{2}/gi).map(value => parseInt(value, 16));
    const hex = color.hex || "#" + rgb.map(value => value.toString(16).padStart(2, "0")).join("");
    return { code, rgb, hex, count: summary.counts[index] };
  });
  const detail = summary.auto_selection.detail_score;
  return {
    cols: summary.grid[0], rows: summary.grid[1], beads: summary.total_beads,
    boardSetup: summary.board_setup, colors, blob: new Blob([bytes], { type: "image/png" }),
    limited: summary.grid_mode === "auto" && summary.auto_selection.at_high_detail_limit,
    detail, target: summary.auto_selection.detail_target,
    reason: detail == null ? "已按指定格数生成。" : `细节保留 ${Math.round(detail * 100)}%，已按成品尺寸上限选择标准底板。`,
  };
}

function showResult(primary, economy) {
  clearPatternPreview();
  state.primary = primary;
  state.economy = economy;
  document.querySelectorAll(".variant-picker").forEach(group => { group.hidden = !economy; });
  const warning = $("limitWarning");
  warning.hidden = !primary.limited;
  warning.textContent = primary.limited ? `智能模式已选到尺寸上限内最大的标准底板（${primary.cols} 格）。预计细节保留 ${(primary.detail * 100).toFixed(1)}%，低于 ${Math.round(primary.target * 100)}% 目标。小字或密集纹理可能变形，建议放大主图查看。` : "";
  selectVariant("primary");
}

function selectVariant(key) {
  const primary = state[key];
  if (!primary) return;
  const before = state.selectedVariant;
  const zoomed = before && !imageViewer.hidden && viewerCanvas.classList.contains("is-zoomed");
  const viewport = viewerCanvas.getBoundingClientRect();
  const previous = viewerImage.getBoundingClientRect();
  const centerX = viewport.left + viewport.width / 2;
  const centerY = viewport.top + viewport.height / 2;
  // Compare the same location within the bead grid, even when chart margins differ.
  const gridPixels = data => data.cols * Math.max(18, Math.min(44, Math.round(5800 / Math.max(data.cols, data.rows))));
  if (zoomed && viewerImage.naturalWidth && previous.width) {
    const pixelsPerCss = viewerImage.naturalWidth / previous.width;
    const x = ((centerX - previous.left) * pixelsPerCss - 150) / gridPixels(before);
    const y = ((centerY - previous.top) * pixelsPerCss - 512) / gridPixels(before);
    viewerImage.onload = () => {
      viewerImage.onload = null;
      const next = viewerImage.getBoundingClientRect();
      const scale = next.width / viewerImage.naturalWidth;
      viewerCanvas.scrollBy(next.left + (150 + x * gridPixels(primary)) * scale - centerX,
        next.top + (512 + y * gridPixels(primary)) * scale - centerY);
    };
  } else viewerImage.onload = null;
  state.selectedVariant = primary;
  document.querySelectorAll("[data-variant]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.variant === key)));
  if (state.patternUrl) URL.revokeObjectURL(state.patternUrl);
  state.patternUrl = URL.createObjectURL(primary.blob);
  patternPreview.src = state.patternUrl;
  viewerImage.src = state.patternUrl;
  renderMetrics(primary);
  renderLegend(primary);
  const exceeds = Math.max(primary.cols, primary.rows) > 134;
  $("detailNote").textContent = primary.reason + (exceeds ? " 当前成品超过 35cm，适合需要高细节的大型作品。" : "");
  $("downloadEconomy").hidden = !state.economy || key === "economy";
  $("imageViewerTitle").textContent = key === "primary" ? `主图 · ${primary.cols} × ${primary.rows} 格` : "52 格省豆版";
  $("downloadPattern").textContent = key === "primary" ? "下载高清施工图" : "下载当前省豆图";
  progress.hidden = true;
  progress.classList.remove("is-running");
  progressText.textContent = "";
}

document.querySelectorAll("[data-variant]").forEach(button => button.addEventListener("click", () => selectVariant(button.dataset.variant)));

generateButton.addEventListener("click", async () => {
  if (!state.file) return;
  if (!window.Worker || !window.WebAssembly) {
    toast("当前浏览器版本较旧，请用最新版 Safari、Chrome 或微信浏览器打开。");
    return;
  }
  if (state.worker) state.worker.terminate();
  const config = options();
  if (config.grid !== "auto" && (!/^\d{2,3}(x\d{2,3})?$/.test(config.grid) || config.grid.split("x").some(value => Number(value) < 16 || Number(value) > 300))) {
    toast("自定义格数需要在 16–300 之间，例如 200×120。");
    return;
  }
  const runId = ++state.generationId;
  setGenerating(true, "正在识别主体与细节…");
  $("legend").replaceChildren();
  $("metrics").replaceChildren();
  try {
    const image = await state.file.arrayBuffer();
    if (runId !== state.generationId) return;
    const worker = new Worker("./engine-worker.js");
    state.worker = worker;
    worker.onmessage = (event) => {
      if (runId !== state.generationId) return;
      const data = event.data;
      if (data.progress) {
        progressText.textContent = data.progress;
        return;
      }
      if (data.summary) {
        if (finishGeneration(runId)) showResult(adaptResult(data.summary, data.primary, data.colorTable), adaptResult(data.summary.minimum_52_version, data.economy, data.colorTable));
        return;
      }
      if (data.error) {
        toast(data.error);
        finishGeneration(runId);
        result.hidden = true;
      }
    };
    worker.onerror = () => {
      if (runId !== state.generationId) return;
      toast("生成过程中出现问题，请换一张较小的图片重试。");
      finishGeneration(runId);
      result.hidden = true;
    };
    worker.postMessage({ image, config }, [image]);
  } catch {
    if (runId !== state.generationId) return;
    toast("图片读取失败，请换一张图片再试。");
    finishGeneration(runId);
  }
});

$("downloadPattern").addEventListener("click", () => {
  if (state.selectedVariant) downloadBlob(state.selectedVariant.blob, "拼豆大师_施工图_" + state.selectedVariant.cols + "x" + state.selectedVariant.rows + ".png");
});
$("downloadList").addEventListener("click", () => {
  if (state.selectedVariant) downloadBlob(new Blob([csvFor(state.selectedVariant)], { type: "text/csv;charset=utf-8" }), "拼豆大师_用豆清单_" + state.selectedVariant.cols + "x" + state.selectedVariant.rows + ".csv");
});
$("downloadEconomy").addEventListener("click", () => {
  if (state.economy) downloadBlob(state.economy.blob, "拼豆大师_52格省豆版.png");
});
$("openPatternViewer").addEventListener("click", openPatternViewer);
$("closePatternViewer").addEventListener("click", () => closePatternViewer());
$("viewerDownload").addEventListener("click", () => {
  if (state.selectedVariant) downloadBlob(state.selectedVariant.blob, "拼豆大师_施工图_" + state.selectedVariant.cols + "x" + state.selectedVariant.rows + ".png");
});
viewerZoom.addEventListener("click", () => {
  setViewerZoomed(!viewerCanvas.classList.contains("is-zoomed"));
});
imageViewer.addEventListener("click", (event) => {
  if (event.target === imageViewer) closePatternViewer();
});
window.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !imageViewer.hidden) closePatternViewer();
});
$("resetButton").addEventListener("click", () => {
  $("settingsPanel").scrollIntoView({ behavior: "smooth", block: "start" });
});

window.addEventListener("pagehide", (event) => {
  if (event.persisted) return;
  if (state.sourceUrl) URL.revokeObjectURL(state.sourceUrl);
  if (state.patternUrl) URL.revokeObjectURL(state.patternUrl);
});

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => navigator.serviceWorker.register("./sw.js").catch(() => {}));
}
