import {classify, Episode} from "./estimate.js?v=gaze-5";
import {sampleVideo} from "./sampler.js?v=gaze-5";

const panel = document.querySelector("#gaze-state");
const video = document.querySelector("#live-video");
const restart = document.querySelector("#restart-tracker");
const endpoint = panel.dataset.events;
const queueKey = "gaze-events:" + endpoint;
const episode = new Episode(Number(panel.dataset.threshold));
let bounds, queue = [], sending = false, closed = false, retry, stopSampler;
try {
    bounds = JSON.parse(sessionStorage.getItem(panel.dataset.key));
    queue = JSON.parse(sessionStorage.getItem(queueKey)) || [];
} catch { bounds = null; }
function persist() {
    try { sessionStorage.setItem(queueKey, JSON.stringify(queue)); } catch {}
}
function close() {
    closed = true;
    stopSampler?.();
    clearTimeout(retry);
}
async function flush() {
    if (sending || !queue.length || closed) return;
    sending = true;
    try {
        while (queue.length && !closed) {
            const response = await fetch(endpoint, {
                method: "POST", redirect: "error", headers: {"Content-Type": "application/json",
                    "X-CSRFToken": document.querySelector("[name=csrfmiddlewaretoken]").value},
                body: JSON.stringify(queue[0]), signal: AbortSignal.timeout(6000),
            });
            if ([403,404,410].includes(response.status)) { close(); return; }
            if (!response.ok && ![400,409].includes(response.status)) throw new Error();
            queue.shift();
            persist();
        }
    } catch {
        if (!closed) retry = setTimeout(flush, 2000);
    } finally { sending = false; }
}
function startTracking(profile) {
    stopSampler?.();
    episode.reset();
    if (closed) return;
    restart.hidden = true;
    bounds = profile;
    if (!Array.isArray(bounds) || bounds.length !== 4 || !bounds.every(b =>
            Array.isArray(b) && b.length === 2 && b.every(Number.isFinite))) {
        panel.textContent = "No usable calibration in this tab. Choose Calibrate gaze.";
        return;
    }
    const button = document.querySelector("#calibrate");
    button.hidden = true;
    panel.textContent = "Starting gaze tracker…";
    stopSampler = sampleVideo(video, (sample,time) => {
        const state = classify(sample,bounds);
        const label = "Gaze estimate: " + state.replaceAll("_"," ");
        if (panel.textContent !== label) panel.textContent = label;
        const duration = episode.observe(state,time);
        if (duration) {
            queue.push({event_type: "POSSIBLE_LOOK_AWAY", duration_ms: duration, client_event_id: crypto.randomUUID()});
            persist();
            flush();
        }
    }, reason => {
        restart.hidden = false;
        panel.textContent = reason;
    }, false, undefined, message => { panel.textContent = message; });
}
window.addEventListener("gaze-calibrating", () => {
    stopSampler?.();
    episode.reset();
    panel.textContent = "Calibration in progress.";
});
window.addEventListener("gaze-calibrated", event => startTracking(event.detail.bounds));
restart.onclick = () => startTracking(bounds);
startTracking(bounds);
flush();
window.addEventListener("online", flush);
window.addEventListener("pagehide", close);
window.addEventListener("exam-ended", close);
// pagehide releases media workers. A restored exam needs fresh session/deadline
// checks and a new shared camera stream before making further observations.
window.addEventListener("pageshow", event => {
    if (event.persisted) location.reload();
});
