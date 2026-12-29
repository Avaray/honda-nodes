import { app } from "../../../scripts/app.js";

const NODE_TYPE = "Honda_MonoPictogramToSVG";

// Macumba defaults. Keep in sync with nodes/image/mono_vectorize.py.
const MACUMBA_DEFAULTS = {
    filename_prefix: "mono-pictogram",
    output_directory: "",
    save_svg: true,
    cleanup: 12,
    epsilon: 1.0,
    threshold_mode: "auto (Otsu)",
    threshold: 128,
    canvas_size: 512,
    padding_percent: 6.25,
    smooth: true,
    optimal_path: true,
    continuity: true,
    compact_path: true,
    semantic_detail_protection: true,
    fair_curve: true,
    parallel_workers: 1,
    preserve_framing: false,
    foreground: "",
    background: "",
    foreground_class: "",
    background_class: "",
};

function resetMacumbaDefaults(node) {
    for (const widget of node.widgets ?? []) {
        if (!(widget.name in MACUMBA_DEFAULTS)) continue;
        const value = MACUMBA_DEFAULTS[widget.name];
        widget.value = value;
        widget.callback?.call(widget, value, app.canvas, node, null, null);
    }
    node.graph?.setDirtyCanvas(true, true);
    node.setDirtyCanvas?.(true, true);
}

app.registerExtension({
    name: "HondaNodes.MonoPictogramToSVG",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            onNodeCreated?.apply(this, arguments);
            const node = this;

            const container = document.createElement("div");
            container.style.cssText = "display:flex;padding:2px 0;";

            const button = document.createElement("button");
            button.type = "button";
            button.textContent = "Reset to Macumba defaults";
            button.title = "Cleanup 12, epsilon 1.0, auto Otsu, canvas 512, padding 6.25%, optimal path, line continuity and save enabled";
            button.style.cssText = [
                "width:100%",
                "padding:6px 10px",
                "border:1px solid var(--border-color, #555)",
                "border-radius:6px",
                "background:var(--comfy-input-bg, #222)",
                "color:var(--input-text, #ddd)",
                "cursor:pointer",
                "font:inherit",
            ].join(";");
            button.addEventListener("click", () => resetMacumbaDefaults(node));
            container.appendChild(button);

            const widget = node.addDOMWidget(
                "macumba_reset_defaults",
                "div",
                container,
                {
                    serialize: false,
                    getMinHeight: () => 34,
                    hideOnZoom: false,
                },
            );
            widget.serialize = false;

            node.setSize(node.computeSize());
            node.graph?.setDirtyCanvas(true, true);
        };
    },
});
