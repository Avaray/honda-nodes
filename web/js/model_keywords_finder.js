import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";

const STYLE = `
.honda-mkf { display:flex; flex-direction:column; gap:6px; box-sizing:border-box; width:100%;
  color:var(--fg-color); font-family:sans-serif; font-size:12px; overflow-y:auto; }
.honda-mkf-row { display:flex; gap:4px; align-items:center; }
.honda-mkf-select, .honda-mkf-field { flex:1; min-width:0; background:var(--comfy-input-bg);
  color:var(--input-text); border:1px solid var(--border-color); border-radius:3px; padding:4px; font-size:12px; }
.honda-mkf-field { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.honda-mkf-label { width:82px; flex-shrink:0; opacity:0.75; }
.honda-mkf-btn { background:rgba(255,255,255,0.08); border:1px solid rgba(255,255,255,0.15);
  color:var(--fg-color); border-radius:3px; cursor:pointer; padding:3px 7px; flex-shrink:0; font-size:12px; }
.honda-mkf-btn:hover { background:rgba(255,255,255,0.18); }
.honda-mkf-btn:disabled { opacity:0.4; cursor:default; }
.honda-mkf-status { min-height:15px; opacity:0.8; }
.honda-mkf-gallery { position:relative; text-align:center; }
.honda-mkf-gallery img { max-width:100%; max-height:320px; border-radius:4px; }
.honda-mkf-nav { position:absolute; top:45%; transform:translateY(-50%); }
.honda-mkf-checks { display:flex; flex-wrap:wrap; gap:4px 12px; }
.honda-mkf-checks label { display:flex; gap:4px; align-items:center; cursor:pointer; }
`;

function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
}

async function copyText(text, status) {
    try {
        await navigator.clipboard.writeText(text || "");
        status.textContent = "Copied to clipboard.";
    } catch (_) {
        status.textContent = "Copy failed (clipboard unavailable).";
    }
}

app.registerExtension({
    name: "HondaNodes.ModelKeywordsFinder",

    setup() {
        api.addEventListener("honda_model_keywords_progress", (e) => {
            window.dispatchEvent(new CustomEvent("honda_mkf_progress", { detail: e.detail }));
        });
    },

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "Honda_ModelKeywordsFinder") return;
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            if (onNodeCreated) onNodeCreated.apply(this, arguments);
            const node = this;
            const fileWidget = node.widgets?.find(w => w.name === "lora_file");
            const stateWidget = node.widgets?.find(w => w.name === "finder_state");
            [fileWidget, stateWidget].forEach(w => {
                if (w) { w.hidden = true; w.computeSize = () => [0, -4]; }
            });

            let state = {};
            try { state = JSON.parse(stateWidget?.value || "{}"); } catch (_) {}
            state = Object.assign({ show_images: true, include_community: false, show_nsfw: false, show_advanced: false }, state);
            let images = state.images || [];
            let imageIndex = 0;

            const container = el("div", "honda-mkf");
            const style = el("style"); style.textContent = STYLE; container.appendChild(style);

            const fileRow = el("div", "honda-mkf-row");
            const select = el("select", "honda-mkf-select");
            const refreshBtn = el("button", "honda-mkf-btn", "🔄");
            refreshBtn.title = "Reload LoRA file list";
            fileRow.append(select, refreshBtn);
            container.appendChild(fileRow);

            const status = el("div", "honda-mkf-status", "Select a LoRA file to find its keywords.");
            container.appendChild(status);

            const fields = {};
            const addField = (key, label, buttons) => {
                const row = el("div", "honda-mkf-row");
                row.appendChild(el("span", "honda-mkf-label", label));
                const field = el("div", "honda-mkf-field", "");
                field.title = "";
                row.appendChild(field);
                (buttons || []).forEach(b => row.appendChild(b));
                container.appendChild(row);
                fields[key] = { row, field };
                return row;
            };
            const copyBtn = (get) => {
                const b = el("button", "honda-mkf-btn", "📋");
                b.title = "Copy";
                b.addEventListener("click", () => copyText(get(), status));
                return b;
            };
            const openBtn = (get) => {
                const b = el("button", "honda-mkf-btn", "🌐");
                b.title = "Open in browser";
                b.addEventListener("click", () => { const u = get(); if (u) window.open(u, "_blank"); });
                return b;
            };

            addField("keywords", "Keywords", [copyBtn(() => state.keywords || "")]);
            const advanced = el("div");
            advanced.style.display = "flex"; advanced.style.flexDirection = "column"; advanced.style.gap = "6px";
            container.appendChild(advanced);
            const advStart = container.children.length;
            addField("model_name", "Model Name", [copyBtn(() => state.model_name || "")]);
            addField("base_model", "Base Model", [copyBtn(() => state.base_model || "")]);
            addField("model_type", "Model Type", []);
            addField("access", "Access", []);
            addField("model_url", "Model Page", [copyBtn(() => state.model_url || ""), openBtn(() => state.model_url || "")]);
            addField("download_url", "Download URL", [copyBtn(() => state.download_url || ""), openBtn(() => state.download_url || "")]);
            addField("sha256", "SHA-256", [copyBtn(() => state.sha256 || "")]);
            // Move the advanced rows into the advanced container.
            Object.values(fields).slice(1).forEach(({ row }) => advanced.appendChild(row));
            void advStart;

            const gallery = el("div", "honda-mkf-gallery");
            container.appendChild(gallery);

            const checks = el("div", "honda-mkf-checks");
            const mkCheck = (key, label, onChange) => {
                const lab = el("label");
                const cb = document.createElement("input");
                cb.type = "checkbox"; cb.checked = !!state[key];
                cb.addEventListener("change", () => { state[key] = cb.checked; saveState(); onChange?.(); });
                lab.append(cb, document.createTextNode(label));
                checks.appendChild(lab);
                return cb;
            };
            mkCheck("show_advanced", "Advanced fields", render);
            mkCheck("show_images", "Gallery", render);
            mkCheck("include_community", "Community images", () => { if (state.file) lookup(state.file); });
            mkCheck("show_nsfw", "NSFW images", () => { if (state.file) lookup(state.file); });
            container.appendChild(checks);

            const actions = el("div", "honda-mkf-row");
            const fetchAllBtn = el("button", "honda-mkf-btn", "⬇️ Fetch All Metadata");
            const cancelBtn = el("button", "honda-mkf-btn", "⛔ Cancel");
            cancelBtn.style.display = "none";
            const clearBtn = el("button", "honda-mkf-btn", "🗑️ Clear Cache");
            actions.append(fetchAllBtn, cancelBtn, clearBtn);
            container.appendChild(actions);

            function saveState() {
                state.images = images;
                if (stateWidget) stateWidget.value = JSON.stringify(state);
                if (fileWidget && state.file) fileWidget.value = state.file;
                node.graph?.setDirtyCanvas(true, true);
            }

            function renderGallery() {
                gallery.replaceChildren();
                if (!state.show_images || !images.length) {
                    if (state.show_images && state.file) {
                        gallery.appendChild(el("div", "honda-mkf-status",
                            state.not_found ? "Model not found on CivitAI." : "No example images with prompts."));
                    }
                    return;
                }
                imageIndex = Math.min(imageIndex, images.length - 1);
                const img = images[imageIndex];
                const image = document.createElement("img");
                image.src = img.url; image.loading = "lazy";
                gallery.appendChild(image);
                const bar = el("div", "honda-mkf-row");
                bar.style.justifyContent = "center";
                const prev = el("button", "honda-mkf-btn", "🠈");
                const next = el("button", "honda-mkf-btn", "🠊");
                prev.disabled = imageIndex === 0;
                next.disabled = imageIndex >= images.length - 1;
                prev.addEventListener("click", () => { imageIndex--; renderGallery(); });
                next.addEventListener("click", () => { imageIndex++; renderGallery(); });
                const posBtn = el("button", "honda-mkf-btn", "😇 Positive");
                posBtn.title = img.prompt || "";
                posBtn.disabled = !img.prompt;
                posBtn.addEventListener("click", () => {
                    state.positive = img.prompt; state.negative = img.negativePrompt || "";
                    saveState(); copyText(img.prompt, status);
                });
                const negBtn = el("button", "honda-mkf-btn", "😈 Negative");
                negBtn.title = img.negativePrompt || "";
                negBtn.disabled = !img.negativePrompt;
                negBtn.addEventListener("click", () => {
                    state.negative = img.negativePrompt; state.positive = img.prompt || "";
                    saveState(); copyText(img.negativePrompt, status);
                });
                bar.append(prev, el("span", "", `${imageIndex + 1} / ${images.length}`), next, posBtn, negBtn);
                if (img.id) {
                    const open = el("button", "honda-mkf-btn", "🌐");
                    open.title = "Open post on CivitAI";
                    open.addEventListener("click", () => window.open(`https://civitai.com/images/${img.id}`, "_blank"));
                    bar.appendChild(open);
                }
                gallery.appendChild(bar);
            }

            function render() {
                const set = (key, value) => {
                    fields[key].field.textContent = value || "";
                    fields[key].field.title = value || "";
                };
                set("keywords", state.keywords || (state.file ? (state.not_found ? "Not found on CivitAI" : "No keywords specified by the author") : ""));
                set("model_name", state.model_name);
                set("base_model", state.base_model);
                set("model_type", state.model_type);
                set("access", state.access);
                set("model_url", state.model_url);
                set("download_url", state.download_url);
                set("sha256", state.sha256);
                advanced.style.display = state.show_advanced ? "flex" : "none";
                renderGallery();
            }

            async function lookup(file, force = false) {
                if (!file) return;
                status.textContent = `Looking up ${file}… (hashing may take a while for large files)`;
                try {
                    const resp = await api.fetchApi("/honda/tools/model_keywords/lookup", {
                        method: "POST",
                        body: JSON.stringify({ file, include_community: state.include_community, show_nsfw: state.show_nsfw, force }),
                    });
                    const data = await resp.json();
                    if (data.status !== "success") throw new Error(data.error || `HTTP ${resp.status}`);
                    const e = data.entry;
                    Object.assign(state, {
                        file, sha256: data.hash, not_found: !!e.not_found,
                        keywords: (e.keywords || []).join(", "),
                        model_name: e.model_name || "", base_model: e.base_model || "",
                        model_type: e.model_type || "",
                        access: e.not_found ? "" : ((e.licensing_fee || 0) > 0 ? "Paid" : "Free"),
                        model_url: e.model_url || "", download_url: e.download_url || "",
                    });
                    images = data.images || [];
                    imageIndex = 0;
                    if (images.length && !state.positive) {
                        state.positive = images[0].prompt || "";
                        state.negative = images[0].negativePrompt || "";
                    }
                    status.textContent = e.not_found
                        ? "Not found on CivitAI."
                        : `${state.keywords ? "Keywords found." : "Found on CivitAI, but the author specified no keywords."}${data.cached ? " (from cache)" : ""}`;
                    saveState(); render();
                } catch (err) {
                    status.textContent = `Error: ${err.message || err}`;
                }
            }

            async function loadFiles() {
                try {
                    const resp = await api.fetchApi("/honda/tools/model_keywords/list", { method: "POST", body: "{}" });
                    const data = await resp.json();
                    select.replaceChildren();
                    const empty = el("option", "", `Select a LoRA file (${data.files.length} available)`);
                    empty.value = "";
                    select.appendChild(empty);
                    data.files.forEach(f => {
                        const o = el("option", "", f); o.value = f; select.appendChild(o);
                    });
                    select.value = state.file || fileWidget?.value || "";
                } catch (err) {
                    status.textContent = `Could not list LoRA files: ${err.message || err}`;
                }
            }

            select.addEventListener("change", () => {
                state.positive = ""; state.negative = "";
                if (fileWidget) fileWidget.value = select.value;
                lookup(select.value);
            });
            refreshBtn.addEventListener("click", loadFiles);
            fetchAllBtn.addEventListener("click", async () => {
                cancelBtn.style.display = "";
                fetchAllBtn.disabled = true;
                status.textContent = "Fetching metadata for all LoRA files…";
                await api.fetchApi("/honda/tools/model_keywords/fetch_all", { method: "POST", body: "{}" });
            });
            cancelBtn.addEventListener("click", async () => {
                status.textContent = "Cancelling…";
                await api.fetchApi("/honda/tools/model_keywords/cancel", { method: "POST", body: "{}" });
            });
            clearBtn.addEventListener("click", async () => {
                const resp = await api.fetchApi("/honda/tools/model_keywords/clear_cache", { method: "POST", body: "{}" });
                const data = await resp.json();
                status.textContent = `Cache cleared — ${data.removed} files removed.`;
            });
            const onProgress = (e) => {
                const d = e.detail;
                if (d.status === "hashing") status.textContent = `Hashing files… ${d.done}/${d.total}`;
                else if (d.status === "fetching") status.textContent = `Fetching metadata… ${d.done}/${d.total} (skipped ${d.skipped} cached)`;
                else if (d.status === "done") status.textContent = `Done: ${d.done} fetched, ${d.skipped} already cached.`;
                else if (d.status === "cancelled") status.textContent = "Fetch cancelled. Completed entries were saved.";
                else if (d.status === "error") status.textContent = `Error: ${d.error}`;
                if (["done", "cancelled", "error"].includes(d.status)) {
                    cancelBtn.style.display = "none";
                    fetchAllBtn.disabled = false;
                }
            };
            window.addEventListener("honda_mkf_progress", onProgress);
            const onRemoved = node.onRemoved;
            node.onRemoved = function () {
                window.removeEventListener("honda_mkf_progress", onProgress);
                onRemoved?.apply(this, arguments);
            };

            const domWidget = node.addDOMWidget("honda_model_keywords_widget", "div", container, {
                serialize: false,
                getMinHeight: () => 420,
            });
            void domWidget;
            node.setSize([Math.max(node.size[0], 460), Math.max(node.size[1], 560)]);
            loadFiles();
            render();

            const onConfigure = nodeType.prototype.onConfigure;
            nodeType.prototype.onConfigure = function (info) {
                if (onConfigure) onConfigure.apply(this, arguments);
                try { state = Object.assign(state, JSON.parse(stateWidget?.value || "{}")); } catch (_) {}
                images = state.images || [];
                loadFiles();
                render();
            };
        };
    },
});
