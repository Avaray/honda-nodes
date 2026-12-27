import { app } from "../../../scripts/app.js";

const NODE_TYPE = "Honda_FlatToSVG";

// Macumba defaults. Keep in sync with nodes/image/flat_vectorize.py.
const MACUMBA_DEFAULTS = {
    filename_prefix: "flat",
    output_directory: "",
    save_svg: true,
    max_colors: 14,
    merge_color_distance: 20.0,
    outline_detection: true,
    outline_threshold: 80,
    min_region_area: 40,
    cleanup: 12,
    tuck_pixels: 3,
    canvas_size: 512,
    padding_percent: 6.25,
    continuity: true,
    fair_curve: true,
    compact_path: true,
    parallel_workers: 1,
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
    name: "HondaNodes.FlatToSVG",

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
            button.textContent = "Reset to Macumba Color defaults";
            button.title = "Macumba Color v0.1.0: 14 colors, outline detection, cleanup 12, canvas 512, padding 6.25%, continuity, fair curve and save enabled";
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
