const timer = document.querySelector("#timer");
let end = performance.now() + Number(timer.dataset.ms);
let deadline = Number(timer.dataset.deadline);
window.addEventListener("exam-deadline", event => {
    const extended = event.detail;
    if (Number.isFinite(extended) && extended > deadline) {
        end += extended - deadline;
        deadline = extended;
        document.querySelector("#extension-status").textContent = "Extra time approved. Your timer has been updated.";
    }
});
function tick() {
    const seconds = Math.max(0, Math.ceil((end - performance.now()) / 1000));
    timer.textContent = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
    if (seconds === 0) {
        window.dispatchEvent(new Event("exam-ended"));
        location.reload();
    }
    else setTimeout(tick, 250);
}
tick();
