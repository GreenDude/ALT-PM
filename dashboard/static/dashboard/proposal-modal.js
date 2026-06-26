(function () {
    const modal = document.getElementById("proposal-modal");
    const closeButton = document.getElementById("proposal-modal-close");
    const cancelButton = document.getElementById("proposal-modal-cancel");
    const form = document.getElementById("proposal-modal-form");
    const titleNode = document.getElementById("proposal-modal-title");
    const metaNode = document.getElementById("proposal-modal-meta");
    const valueNode = document.getElementById("proposal-modal-value");
    let lastFocusedElement = null;

    if (!modal || !closeButton || !cancelButton || !form || !titleNode || !metaNode || !valueNode) {
        return;
    }

    const openModal = (trigger) => {
        lastFocusedElement = document.activeElement;
        titleNode.textContent = trigger.dataset.issueKey || "Proposed update";
        metaNode.textContent = trigger.dataset.updateType || "";
        valueNode.value = trigger.dataset.proposedValue || "";
        form.action = trigger.dataset.approveUrl || "";
        modal.hidden = false;
        document.body.classList.add("modal-open");
        valueNode.focus();
    };

    const closeModal = () => {
        modal.hidden = true;
        document.body.classList.remove("modal-open");
        form.removeAttribute("action");
        valueNode.value = "";
        if (lastFocusedElement && typeof lastFocusedElement.focus === "function") {
            lastFocusedElement.focus();
        }
    };

    document.addEventListener("click", (event) => {
        const trigger = event.target.closest(".proposal-edit-button");
        if (!trigger) {
            return;
        }

        openModal(trigger);
    });

    closeButton.addEventListener("click", closeModal);
    cancelButton.addEventListener("click", closeModal);

    modal.addEventListener("click", (event) => {
        if (event.target === modal) {
            closeModal();
        }
    });

    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !modal.hidden) {
            closeModal();
        }
    });
})();
