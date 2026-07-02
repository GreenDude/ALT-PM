(function () {
    const configNode = document.getElementById("issue-reference-config");
    const sectionNode = document.getElementById("issue-reference-section");
    const feedbackNode = document.getElementById("issue-filter-feedback");

    if (!configNode || !sectionNode) {
        return;
    }

    const partialUrl = configNode.dataset.url;

    const showFeedback = (message, tone) => {
        if (!feedbackNode) {
            return;
        }

        feedbackNode.textContent = message;
        feedbackNode.dataset.tone = tone;
        feedbackNode.hidden = false;
    };

    const hideFeedback = () => {
        if (feedbackNode) {
            feedbackNode.hidden = true;
            feedbackNode.textContent = "";
            delete feedbackNode.dataset.tone;
        }
    };

    const loadIssueReferences = async (issueState) => {
        showFeedback("Refreshing issue references...", "info");
        const url = new URL(partialUrl, window.location.origin);
        if (issueState) {
            url.searchParams.set("issue_state", issueState);
        }

        const response = await fetch(url, {
            headers: {
                "X-Requested-With": "XMLHttpRequest",
            },
        });

        if (!response.ok) {
            if (response.status === 401) {
                const payload = await response.json().catch(() => ({}));
                if (payload.login_url) {
                    window.location.href = payload.login_url;
                    return;
                }
            }
            throw new Error("Issue filter update failed.");
        }

        const payload = await response.json();
        sectionNode.innerHTML = payload.html;
        hideFeedback();

        const pageUrl = new URL(window.location.href);
        if (issueState) {
            pageUrl.searchParams.set("issue_state", issueState);
        } else {
            pageUrl.searchParams.delete("issue_state");
        }
        window.history.replaceState({}, "", pageUrl);
    };

    sectionNode.addEventListener("click", (event) => {
        const filterButton = event.target.closest("[data-issue-state]");
        if (!filterButton) {
            return;
        }

        event.preventDefault();
        loadIssueReferences(filterButton.dataset.issueState || "").catch((error) => {
            console.error(error);
            showFeedback("Could not refresh issue references in place. Opening the filtered page instead...", "error");
            window.setTimeout(() => {
                window.location.href =
                    filterButton.getAttribute("href") ||
                    `${window.location.pathname}?issue_state=${encodeURIComponent(filterButton.value)}`;
            }, 900);
        });
    });
})();
