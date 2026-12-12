// Report tab switches, fullscreen exits, window focus loss, and clipboard attempts.
const liveRoot = document.querySelector("#live");
const eventsUrl = liveRoot?.dataset.events;
if (eventsUrl) {
    const storageKey = "proctor-events:" + eventsUrl;
    const notice = document.querySelector("#proctor-notice");
    const fullscreenButton = document.querySelector("#enter-fullscreen");
    let queue = [];
    let sending = false;
    let closed = false;
    let retryTimer = null;
    let hiddenAt = null;
    let hiddenTimer = null;
    let blurTimer = null;
    let tabReported = false;
    let lastBlurAt = 0;
    let lastClipboardAt = 0;
    let wasFullscreen = Boolean(document.fullscreenElement);

    try {
        queue = JSON.parse(sessionStorage.getItem(storageKey)) || [];
    } catch { queue = []; }

    function showNotice(text) {
        if (notice) notice.textContent = text;
    }

    function syncFullscreenButton() {
        if (!fullscreenButton) return;
        fullscreenButton.hidden = !document.fullscreenEnabled || Boolean(document.fullscreenElement);
    }

    function persist() {
        try { sessionStorage.setItem(storageKey, JSON.stringify(queue)); } catch {}
    }

    async function flush() {
        if (sending || !queue.length || closed) return;
        sending = true;
        try {
            const csrf = document.querySelector("[name=csrfmiddlewaretoken]")?.value || "";
            while (queue.length && !closed) {
                const response = await fetch(eventsUrl, {
                    method: "POST",
                    redirect: "error",
                    headers: {"Content-Type": "application/json", "X-CSRFToken": csrf},
                    body: JSON.stringify(queue[0]),
                    signal: AbortSignal.timeout(6000),
                });
                if ([403, 404, 410].includes(response.status)) { stop(); return; }
                if (!response.ok && ![400, 409].includes(response.status)) throw new Error();
                queue.shift();
                persist();
            }
        } catch {
            if (!closed) retryTimer = setTimeout(flush, 3000);
        } finally { sending = false; }
    }

    function report(eventType, durationMs, noticeText) {
        if (closed) return;
        queue.push({event_type: eventType, duration_ms: Math.max(1, Math.floor(durationMs)), client_event_id: crypto.randomUUID()});
        persist();
        flush();
        if (noticeText) showNotice(noticeText);
    }

    function onVisibility() {
        if (closed) return;
        if (document.hidden) {
            clearTimeout(blurTimer);
            hiddenAt = Date.now();
            tabReported = false;
            clearTimeout(hiddenTimer);
            hiddenTimer = setTimeout(() => {
                if (!closed && document.hidden && hiddenAt && !tabReported) {
                    tabReported = true;
                    report("TAB_SWITCH", Date.now() - hiddenAt, "Tab switch recorded for invigilator review.");
                }
            }, 2000);
        } else {
            clearTimeout(hiddenTimer);
            if (hiddenAt && !tabReported) {
                const elapsed = Date.now() - hiddenAt;
                if (elapsed >= 1000) report("TAB_SWITCH", elapsed, "Tab switch recorded for invigilator review.");
            }
            hiddenAt = null;
            tabReported = false;
        }
    }

    function onBlur() {
        if (closed) return;
        clearTimeout(blurTimer);
        blurTimer = setTimeout(() => {
            const now = Date.now();
            if (!closed && !document.hidden && !document.hasFocus() && now - lastBlurAt >= 10000) {
                lastBlurAt = now;
                report("WINDOW_BLUR", 1000, "Window focus loss recorded for invigilator review.");
            }
        }, 150);
    }

    function onClipboard(event) {
        if (closed) return;
        event.preventDefault();
        const now = Date.now();
        if (now - lastClipboardAt >= 5000) {
            lastClipboardAt = now;
            report("CLIPBOARD_ACTION", 1000, "Copy and paste are disabled and recorded for review.");
        } else {
            showNotice("Copy and paste are disabled during the exam.");
        }
    }

    function onFullscreen() {
        const active = Boolean(document.fullscreenElement);
        syncFullscreenButton();
        if (wasFullscreen && !active) {
            report("FULLSCREEN_EXIT", 1000, "Fullscreen exit recorded for invigilator review.");
        }
        wasFullscreen = active;
    }

    function stop() {
        if (closed) return;
        closed = true;
        clearTimeout(hiddenTimer);
        clearTimeout(blurTimer);
        clearTimeout(retryTimer);
        document.removeEventListener("visibilitychange", onVisibility);
        document.removeEventListener("fullscreenchange", onFullscreen);
        for (const type of ["copy", "cut", "paste"]) document.removeEventListener(type, onClipboard);
        window.removeEventListener("blur", onBlur);
        window.removeEventListener("online", flush);
        window.removeEventListener("exam-ended", stop);
        window.removeEventListener("pagehide", stop);
    }

    if (fullscreenButton) {
        fullscreenButton.onclick = async () => {
            try {
                await document.documentElement.requestFullscreen?.();
                syncFullscreenButton();
                showNotice("Fullscreen enabled.");
            } catch {
                showNotice("Fullscreen was blocked by your browser.");
            }
        };
        syncFullscreenButton();
    }

    document.addEventListener("visibilitychange", onVisibility);
    document.addEventListener("fullscreenchange", onFullscreen);
    for (const type of ["copy", "cut", "paste"]) document.addEventListener(type, onClipboard);
    window.addEventListener("blur", onBlur);
    window.addEventListener("online", flush);
    window.addEventListener("exam-ended", stop);
    window.addEventListener("pagehide", stop);
    flush();
}
