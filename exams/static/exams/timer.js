const timer = document.querySelector("#timer");
let end = performance.now() + Number(timer.dataset.ms);
let deadline = Number(timer.dataset.deadline);
let preFlushed = false;
let reloading = false;
window.addEventListener("exam-deadline", event => {
    const extended = event.detail;
    if (Number.isFinite(extended) && extended > deadline) {
        end += extended - deadline;
        deadline = extended;
        if (end - performance.now() > 2000) preFlushed = false;
        document.querySelector("#extension-status").textContent = "Extra time approved. Your timer has been updated.";
    }
});
function tick() {
    const remainingMs = Math.max(0, end - performance.now());
    const seconds = Math.ceil(remainingMs / 1000);
    timer.textContent = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
    if (remainingMs <= 2000 && !preFlushed) {
        preFlushed = true;
        window.__flushExamAnswers?.();
    }
    if (seconds === 0) {
        if (reloading) return;
        reloading = true;
        window.dispatchEvent(new Event("exam-ended"));
        Promise.race([
            Promise.resolve(window.__flushExamAnswers?.()),
            new Promise(resolve => setTimeout(resolve, 1500)),
        ]).finally(() => location.reload());
    } else setTimeout(tick, 250);
}
tick();
