const tbody = document.querySelector("#monitor-rows");
const activeCount = document.querySelector("#active-count");
const attentionCount = document.querySelector("#attention-count");
const refreshStatus = document.querySelector("#monitor-refresh-status");
const toggleButton = document.querySelector("#toggle-refresh");

if (tbody && toggleButton) {
    let paused = false;
    let timer = null;

    function renderRows(rows) {
        if (!rows.length) {
            const tr = document.createElement("tr");
            const td = document.createElement("td");
            td.colSpan = 7;
            td.textContent = "No matching student attempts found.";
            tr.append(td);
            tbody.replaceChildren(tr);
            return;
        }
        const elements = rows.map(row => {
            const tr = document.createElement("tr");
            if (row.attention) tr.dataset.attention = "true";
            for (const value of [row.student, row.paper, row.status, row.unacked_count, row.review_count, row.latest_label]) {
                const td = document.createElement("td");
                td.textContent = String(value);
                tr.append(td);
            }
            const actionTd = document.createElement("td");
            const link = document.createElement("a");
            link.href = row.watch_url;
            link.textContent = "Open monitoring";
            actionTd.append(link);
            tr.append(actionTd);
            return tr;
        });
        tbody.replaceChildren(...elements);
    }

    async function refresh() {
        if (paused || document.hidden) {
            schedule();
            return;
        }
        try {
            const response = await fetch(location.href, {
                headers: {Accept: "application/json"},
                signal: AbortSignal.timeout(8000),
            });
            if (response.redirected || [403, 404].includes(response.status)) {
                paused = true;
                refreshStatus.textContent = "Session expired. Reload page.";
                return;
            }
            if (!response.ok) throw new Error();
            const data = await response.json();
            activeCount.textContent = String(data.active_count);
            attentionCount.textContent = String(data.attention_count);
            renderRows(data.rows || []);
            refreshStatus.textContent = "Updated " + new Date().toLocaleTimeString();
        } catch {
            refreshStatus.textContent = "Refresh interrupted. Retrying…";
        } finally {
            if (!paused) schedule();
        }
    }

    function schedule() {
        clearTimeout(timer);
        timer = setTimeout(refresh, 5000);
    }

    toggleButton.onclick = () => {
        paused = !paused;
        toggleButton.textContent = paused ? "Resume auto-refresh" : "Pause auto-refresh";
        refreshStatus.textContent = paused ? "Auto-refresh paused" : "Auto-updating every 5s";
        if (!paused) refresh();
        else clearTimeout(timer);
    };

    document.addEventListener("visibilitychange", () => {
        if (!document.hidden && !paused) refresh();
    });
    schedule();
}
