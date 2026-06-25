(function () {
    const modal = document.getElementById("transcript-modal");
    const closeButton = document.getElementById("transcript-modal-close");
    const titleNode = document.getElementById("transcript-modal-title");
    const metaNode = document.getElementById("transcript-modal-meta");
    const bodyNode = document.getElementById("transcript-modal-body");
    let lastFocusedElement = null;

    if (!modal || !closeButton || !titleNode || !metaNode || !bodyNode) {
        return;
    }

    const readTranscriptPayload = (transcriptId) => {
        const payloadNode = document.getElementById(transcriptId);
        if (!payloadNode) {
            return null;
        }

        try {
            return JSON.parse(payloadNode.textContent);
        } catch (error) {
            console.error(error);
            return null;
        }
    };

    const openModal = (transcript) => {
        lastFocusedElement = document.activeElement;
        titleNode.textContent = transcript.audio_filename || "Transcript";
        metaNode.textContent = [transcript.provider, transcript.updated_at].filter(Boolean).join(" · ");
        bodyNode.textContent = transcript.text || "No transcript text is available.";
        modal.hidden = false;
        document.body.classList.add("modal-open");
        closeButton.focus();
    };

    const closeModal = () => {
        modal.hidden = true;
        document.body.classList.remove("modal-open");
        if (lastFocusedElement && typeof lastFocusedElement.focus === "function") {
            lastFocusedElement.focus();
        }
    };

    document.addEventListener("click", (event) => {
        const trigger = event.target.closest("[data-transcript-id]");
        if (!trigger) {
            return;
        }

        const transcript = readTranscriptPayload(trigger.dataset.transcriptId);
        if (transcript) {
            openModal(transcript);
        }
    });

    closeButton.addEventListener("click", closeModal);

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
