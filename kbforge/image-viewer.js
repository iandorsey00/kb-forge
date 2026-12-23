(() => {
    for (const figure of document.querySelectorAll("[data-image-viewer]")) {
        const image = figure.querySelector("img");
        if (!image) continue;
        const viewport = document.createElement("div");
        viewport.className = "drawing-viewport";
        viewport.tabIndex = 0;
        viewport.setAttribute("aria-label", image.alt);
        image.before(viewport);
        viewport.append(image);
        image.draggable = false;
        const toolbar = document.createElement("div");
        toolbar.className = "drawing-tools";
        figure.prepend(toolbar);
        let scale = 1;
        let hand = false;
        let drag = null;

        function setZoom(value) {
            scale = Math.max(1, Math.min(5, value));
            image.style.width = (scale * 100) + "%";
            if (scale === 1) viewport.scrollTo(0, 0);
        }
        function button(label, action) {
            const control = document.createElement("button");
            control.type = "button";
            control.textContent = label;
            control.addEventListener("click", action);
            toolbar.append(control);
            return control;
        }
        const zh = image.alt.startsWith("原始");
        button(zh ? "适应宽度" : "Fit", () => setZoom(1));
        button(zh ? "缩小" : "Zoom out", () => setZoom(scale / 1.25));
        button(zh ? "放大" : "Zoom in", () => setZoom(scale * 1.25));
        const handButton = button(zh ? "手形工具" : "Hand tool", () => {
            hand = !hand;
            handButton.setAttribute("aria-pressed", String(hand));
            viewport.classList.toggle("drawing-hand", hand);
        });
        handButton.setAttribute("aria-pressed", "false");
        viewport.addEventListener("keydown", (event) => {
            if (event.key === "+" || event.key === "=") setZoom(scale * 1.25);
            else if (event.key === "-") setZoom(scale / 1.25);
            else if (event.key === "0") setZoom(1);
            else return;
            event.preventDefault();
        });
        viewport.addEventListener("pointerdown", (event) => {
            if (!hand || event.button !== 0 || drag) return;
            drag = [event.pointerId, event.clientX, event.clientY, viewport.scrollLeft, viewport.scrollTop];
            viewport.setPointerCapture(event.pointerId);
            event.preventDefault();
        });
        viewport.addEventListener("pointermove", (event) => {
            if (drag && drag[0] === event.pointerId)
                viewport.scrollTo(drag[3] + drag[1] - event.clientX, drag[4] + drag[2] - event.clientY);
        });
        viewport.addEventListener("lostpointercapture", () => { drag = null; });
    }
})();
