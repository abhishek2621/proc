import {calibrate, calibrationScores, defaults, stablePoint} from "./estimate.js?v=gaze-5";
import {sampleVideo} from "./sampler.js?v=gaze-5";

const key = document.querySelector("#calibration").dataset.key;
const video = document.querySelector("#preview, #live-video");
const preview = document.querySelector("#gaze-video");
const button = document.querySelector("#calibrate");
const status = document.querySelector("#calibration-status");
const dialog = document.querySelector("#gaze-target");
const dot = document.querySelector("#gaze-dot");
const ctx = document.querySelector("#eye-debug").getContext("2d");
const targets = [[50,50],[7,8],[93,8],[7,92],[93,92]];
const instruction = document.querySelector("#gaze-instruction");
const feedback = document.querySelector("#gaze-feedback");
let stopSampler, timeout, firstFrameTimeout, started, samples, points;
function hint(text) {
    if (feedback.textContent !== text) feedback.textContent = text;
}
button.disabled = video.readyState < 2 || video.paused;
video.addEventListener("playing", () => { button.disabled = false; });
function finish(message, bounds = null, report = null) {
    clearTimeout(timeout);
    clearTimeout(firstFrameTimeout);
    stopSampler?.();
    preview.srcObject = null;
    dialog.close();
    status.textContent = message;
    button.hidden = Boolean(bounds);
    if (!bounds) button.textContent = "Retry calibration";
    window.dispatchEvent(new CustomEvent("gaze-calibrated", {detail: {bounds, report}}));
    samples = points = [];
    ctx.clearRect(0,0,160,120);
}
function nextPoint() {
    dot.hidden = false;
    started = performance.now();
    samples = [];
    hint("Waiting for fresh camera frames.");
    const [x,y] = targets[points.length];
    dot.style.left = x+"%";
    dot.style.top = y+"%";
    instruction.textContent = "Look at the dot · " + (points.length+1) + " of 5";
    clearTimeout(timeout);
    timeout = setTimeout(() => {
        instruction.textContent = "Keep looking at dot " + (points.length+1) + " of 5. Calibration will continue automatically.";
    }, defaults.pointHintMs);
}
function observe(sample, time, debug, fresh = false) {
    if (!dialog.open) return;
    if (fresh) clearTimeout(firstFrameTimeout);
    ctx.clearRect(0,0,160,120);
    if (debug.length) {
        ctx.fillStyle = "#00ff8a";
        for (const [x,y] of debug) ctx.fillRect(x*160-1,y*120-1,3,3);
    }
    if (dot.hidden || time-started < defaults.settleMs) return;
    samples = samples.filter(entry => time-entry.time <= defaults.sampleWindowMs);
    if (!fresh) {
        samples = [];
        hint("Waiting for fresh camera frames. Keep this tab visible.");
        return;
    }
    if (!sample) {
        hint(debug.length ? "Face detected. Keep both eyes visible and reduce glare." :
            "No face detected. Face the camera with light in front of you.");
        return;
    }
    samples.push({time, sample});
    const point = stablePoint(samples.map(entry => entry.sample));
    if (!point) {
        hint(samples.length < defaults.samplesPerPoint ?
            "Collecting samples: " + samples.length + "/" + defaults.samplesPerPoint :
            "Eyes detected. Hold your gaze on this dot.");
        return;
    }
    points.push(point);
    if (points.length < 5) { nextPoint(); return; }
    const bounds = calibrate(points);
    if (bounds) {
        try { sessionStorage.setItem(key, JSON.stringify(bounds)); }
        catch { finish("Tracking unavailable. Browser session storage is disabled."); return; }
    }
    const success = document.querySelector("#gaze-state") ? "Calibration ready." : "Calibration ready. You can start the exam.";
    const report = bounds && {targets: points.length, scores: calibrationScores(points)};
    finish(bounds ? success : "Five dots completed. The tracker could not reliably distinguish the corners. Try again with your head steady, looking directly at each dot until it moves.", bounds, report);
}
button.onclick = () => {
    try { sessionStorage.removeItem(key); }
    catch { finish("Tracking unavailable. Browser storage is disabled."); return; }
    window.dispatchEvent(new Event("gaze-calibrating"));
    points = [];
    dialog.showModal();
    preview.srcObject = video.srcObject;
    nextPoint();
    hint("Starting eye detection…");
    // Cover the whole startup sequence, including a ready worker receiving no video frames.
    firstFrameTimeout = setTimeout(() => finish(
        "No processed camera frame arrived. Reconnect the camera and retry calibration."
    ), 50000);
    try {
        stopSampler = sampleVideo(preview, observe, reason => finish(reason), true, () => {
            hint("Tracker ready. Waiting for a camera frame…");
        }, hint);
    } catch {
        finish("The camera sampler could not start. Reconnect the camera and retry calibration.");
    }
};
function cancel() { finish("Calibration cancelled. Tracking unavailable until you retry."); }
dialog.addEventListener("cancel", cancel);
document.querySelector("#cancel-calibration").onclick = cancel;
window.addEventListener("exam-ended", () => { if (dialog.open) cancel(); });
document.querySelector("#enable")?.addEventListener("click", () => {
    button.hidden = false;
    button.textContent = "Calibrate gaze";
    button.disabled = true;
    try { sessionStorage.removeItem(key); } catch {}
    status.textContent = "Calibrate after the camera connects.";
});
