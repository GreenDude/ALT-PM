(function () {
    const panels = document.querySelectorAll("[data-panel-id]");

    panels.forEach((panel) => {
        const storageKey = `alt-pm-panel-${panel.dataset.panelId}`;
        const savedState = window.localStorage.getItem(storageKey);

        if (savedState === "closed") {
            panel.removeAttribute("open");
        } else if (savedState === "open") {
            panel.setAttribute("open", "");
        }

        panel.addEventListener("toggle", () => {
            window.localStorage.setItem(storageKey, panel.open ? "open" : "closed");
        });
    });
})();
