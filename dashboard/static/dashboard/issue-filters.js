(function () {
    const configNode = document.getElementById("issue-reference-config");
    const sectionNode = document.getElementById("issue-reference-section");

    if (!configNode || !sectionNode) {
        return;
    }

    const partialUrl = configNode.dataset.url;

    const loadIssueReferences = async (issueState) => {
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
            throw new Error("Issue filter update failed.");
        }

        const payload = await response.json();
        sectionNode.innerHTML = payload.html;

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
            window.location.href = filterButton.getAttribute("href") || `${window.location.pathname}?issue_state=${encodeURIComponent(filterButton.value)}`;
        });
    });
})();
