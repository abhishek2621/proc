const video = document.querySelector("#preview");
const enable = document.querySelector("#enable");
const start = document.querySelector("#start");
const statusText = document.querySelector("#status");
const form = document.querySelector("#camera-form");
const calibrationRequired = Boolean(document.querySelector("#calibration"));
let stream, report;
function canStart() {
    const track = stream?.getVideoTracks()[0];
    return Boolean((!calibrationRequired || report) && track?.readyState === "live" && !track.muted);
}
window.addEventListener("gaze-calibrating", () => {
    report = null;
    start.disabled = true;
});
window.addEventListener("gaze-calibrated", event => {
    report = event.detail.report;
    if (report) statusText.textContent = "Ready to capture your start photo.";
    start.disabled = !canStart();
});

function stopCamera() {
    report = null;
    stream?.getTracks().forEach(track => track.stop());
    stream = null;
    video.srcObject = null;
    video.hidden = true;
    start.disabled = true;
}

enable.onclick = async () => {
    stopCamera();
    enable.disabled = true;
    try {
        stream = await navigator.mediaDevices.getUserMedia({video: {width: {ideal: 960}, height: {ideal: 720}, frameRate: {ideal: 12, max: 18}}, audio: false});
        video.srcObject = stream;
        video.hidden = false;
        await video.play();
        stream.getVideoTracks()[0].onended = () => {
            stopCamera();
            statusText.textContent = "Camera disconnected. Reconnect and retry.";
        };
        stream.getVideoTracks()[0].onmute = () => { start.disabled = true; };
        stream.getVideoTracks()[0].onunmute = () => { start.disabled = !canStart(); };
        start.disabled = !canStart();
        statusText.textContent = calibrationRequired ? "Complete gaze calibration to unlock exam start." : "Ready to capture your start photo.";
    } catch {
        stopCamera();
        statusText.textContent = "Check your camera and allow camera access in browser settings, then retry.";
    } finally {
        enable.disabled = false;
        enable.textContent = "Retry camera";
    }
};

form.onsubmit = async event => {
    event.preventDefault();
    if (start.disabled || !canStart()) return;
    start.disabled = enable.disabled = true;
    try {
        const canvas = document.createElement("canvas");
        const scale = Math.min(1, 640 / Math.max(video.videoWidth, video.videoHeight));
        canvas.width = Math.round(video.videoWidth * scale);
        canvas.height = Math.round(video.videoHeight * scale);
        canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
        const photo = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.8));
        if (!photo) throw new Error("Capture failed. Retry camera.");
        const data = new FormData(form);
        if (!canStart()) throw new Error("Check your camera before starting.");
        if (calibrationRequired) data.append("calibration", JSON.stringify(report));
        data.append("photo", photo, "start.jpg");
        statusText.textContent = "Checking photo…";
        const response = await fetch(location.href, {method: "POST", body: data});
        if (!response.ok) {
            const result = await response.json().catch(() => ({}));
            throw new Error(result.error || "Upload failed. Retry camera.");
        }
        if (!response.redirected) throw new Error("Please reload and retry.");
        stopCamera();
        location.replace(response.url);
    } catch (error) {
        statusText.textContent = error.message;
        start.disabled = !canStart();
        enable.disabled = false;
    }
};
window.addEventListener("pagehide", stopCamera);
