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
    corner_detection: true,
    corner_angle: 115,
    limit_curve_offset: true,
    max_curve_offset: 2.0,
    segment_length_smoothing: true,
    bezier_fitting: true,
    render_back_selection: true,
    optimal_path: true,
    optimal_path_penalty: 1.1,
    optimal_path_max_span: 400,
    optimal_curve_deviation: 0.7,
    continuity: true,
    continuity_tolerance: 1.6,
    continuity_min_run: 10.0,
    compact_path: true,
    compact_precision: 0.1,
    mdl_merge: false,
    mdl_merge_tolerance: 0.9,
    mdl_merge_weight: 0.5,
    curve_fairness: true,
    fairness_iou_budget: 0.005,
    intent_dp: false,
    intent_dp_byte_weight: 1.5,
    intent_dp_curvature_weight: 0.05,
    intent_dp_coverage: false,
    coverage_sdf: false,
    semantic_detail_protection: true,
    collection_grammar: false,
    small_size_polish: false,
    fair_curve: true,
    fair_curve_tolerance: 1.6,
    fair_curve_window: 12.0,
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
            button.title = "Cleanup 12, epsilon 1.0, auto Otsu, canvas 512, padding 6.25%, Macumba v2.4.0 optimal path, line continuity and save enabled";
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
