import { app } from "../../../scripts/app.js";

const NODE_TYPE = "Honda_SVGPreview";
const SMALL_SIZES = [24, 32, 48, 64, 128];

function svgImage(svg, size, background) {
    let text = String(svg ?? "");
    // Preview-only recoloring: currentColor cannot be styled inside an <img>.
    text = text.replaceAll("currentColor", background === "black" ? "#ffffff" : "#000000");
    const img = document.createElement("img");
    img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`;
    img.alt = "SVG preview";
    img.style.cssText = `width:${size}px;height:${size}px;max-width:100%;object-fit:contain;display:block;`;
    return img;
}

function backgroundCss(background) {
    if (background === "black") return "#000";
    if (background === "transparent") {
        return "repeating-conic-gradient(#cfcfcf 0% 25%, #ffffff 0% 50%) 50% / 16px 16px";
    }
    return "#fff";
}

function renderPreview(container, payload) {
    container.replaceChildren();
    const items = payload?.items ?? [];
    if (!items.length) {
        const empty = document.createElement("div");
        empty.textContent = "(SVG preview will appear here after execution)";
        empty.style.cssText = "padding:10px;color:var(--descrip-text,#999);font-size:12px;";
        container.appendChild(empty);
        return;
    }

    const background = payload.background ?? "white";
    const thumb = Math.max(48, Math.min(512, Number(payload.thumbnail_size) || 160));
    const grid = document.createElement("div");
    grid.style.cssText = [
        "display:grid",
        `grid-template-columns:repeat(auto-fill,minmax(${(payload.show_originals ? thumb * 2 + 28 : thumb + 16)}px,1fr))`,
        "gap:8px",
        "padding:6px",
        "overflow:auto",
        "max-height:640px",
        "box-sizing:border-box",
    ].join(";");

    for (const item of items) {
        const card = document.createElement("div");
        card.style.cssText = "border:1px solid var(--border-color,#444);border-radius:6px;padding:6px;box-sizing:border-box;background:var(--comfy-input-bg,#222);";

        const main = document.createElement("div");
        main.style.cssText = "display:flex;gap:6px;justify-content:center;align-items:stretch;";
        const makePanel = (label, image) => {
            const panel = document.createElement("div");
            panel.style.cssText = `flex:1;display:flex;flex-direction:column;align-items:center;gap:4px;background:${backgroundCss(background)};border-radius:4px;padding:6px;box-sizing:border-box;min-width:0;`;
            panel.appendChild(image);
            const caption = document.createElement("span");
            caption.textContent = label;
            caption.style.cssText = `font-size:10px;color:${background === "black" ? "#fff" : "#555"};`;
            panel.appendChild(caption);
            return panel;
        };
        if (payload.show_originals && item.original) {
            const original = document.createElement("img");
            original.src = item.original;
            original.alt = "Original preview";
            original.style.cssText = `width:${thumb}px;height:${thumb}px;max-width:100%;object-fit:contain;display:block;`;
            main.appendChild(makePanel("Original", original));
            main.appendChild(makePanel("SVG", svgImage(item.svg, thumb, background)));
        } else {
            main.appendChild(makePanel("SVG", svgImage(item.svg, thumb, background)));
        }
        card.appendChild(main);

        if (payload.show_small_sizes) {
            const sizes = document.createElement("div");
            sizes.style.cssText = `display:flex;align-items:flex-end;gap:6px;margin-top:6px;padding:5px;background:${backgroundCss(background)};border-radius:4px;overflow:hidden;`;
            for (const size of SMALL_SIZES) {
                const cell = document.createElement("div");
                cell.style.cssText = "display:flex;flex-direction:column;align-items:center;gap:2px;flex:none;";
                cell.appendChild(svgImage(item.svg, size, background));
                const label = document.createElement("span");
                label.textContent = `${size}`;
                label.style.cssText = `font-size:9px;color:${background === "black" ? "#fff" : "#555"};`;
                cell.appendChild(label);
                sizes.appendChild(cell);
            }
            card.appendChild(sizes);
        }

        if (payload.show_filenames) {
            const name = document.createElement("div");
            name.textContent = item.filename ?? "";
            name.title = item.path ?? item.filename ?? "";
            name.style.cssText = "margin-top:6px;font-size:11px;color:var(--input-text,#ddd);word-break:break-all;";
            card.appendChild(name);
        }
        grid.appendChild(card);
    }
    container.appendChild(grid);
}

app.registerExtension({
    name: "HondaNodes.SVGPreview",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            onNodeCreated?.apply(this, arguments);
            const container = document.createElement("div");
            container.style.cssText = "width:100%;height:100%;box-sizing:border-box;";
            this._hondaSvgPreview = container;
            renderPreview(container, null);
            const widget = this.addDOMWidget("svg_preview_widget", "div", container, {
                serialize: false,
                getMinHeight: () => 260,
                hideOnZoom: false,
            });
            widget.serialize = false;
        };

        const onExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function (message) {
            onExecuted?.apply(this, arguments);
            const payload = message?.honda_svg_preview?.[0];
            if (payload && this._hondaSvgPreview) {
                renderPreview(this._hondaSvgPreview, payload);
                this.setDirtyCanvas(true, true);
            }
        };
    },

    onNodeOutputsUpdated(outputs) {
        for (const [nodeId, message] of Object.entries(outputs)) {
            const node = app.graph.getNodeById(nodeId);
            const payload = message?.honda_svg_preview?.[0];
            if (node?.type === NODE_TYPE && payload && node._hondaSvgPreview) {
                renderPreview(node._hondaSvgPreview, payload);
                node.setDirtyCanvas(true, true);
            }
        }
    },
});
