// Serialize browser writes. A revision check on the server also protects across tabs.
const answersForm = document.querySelector("#answers");
const saveStatus = document.querySelector("#save-status");
const revision = answersForm.elements.revision;
let dirty = false;
let writing = false;
let conflict = false;
let finishing = false;

async function savePending() {
    if (writing || conflict || finishing || !dirty) return;
    dirty = false;
    writing = true;
    saveStatus.textContent = "Saving…";
    let retryDelay = 0;
    try {
        const response = await fetch(location.href, {
            method: "POST", headers: {Accept: "application/json"}, body: new FormData(answersForm),
            signal: AbortSignal.timeout(12000)
        });
        if (response.status === 409 || response.redirected || response.status === 403) {
            conflict = true;
            saveStatus.textContent = "Save paused. Reload to check your session and the latest saved answers.";
            return;
        }
        if (!response.ok) throw new Error();
        const result = await response.json();
        revision.value = result.revision;
        saveStatus.textContent = dirty ? "Saving latest choice…" : "Saved";
    } catch {
        dirty = true;
        retryDelay = 4000;
        saveStatus.textContent = "Save pending. Keep this page open. Retrying…";
    } finally {
        writing = false;
        if (dirty && !conflict) setTimeout(savePending, retryDelay);
    }
}
answersForm.addEventListener("change", () => {
    dirty = true;
    savePending();
});
window.addEventListener("online", savePending);
answersForm.addEventListener("submit", event => {
    event.preventDefault();
    if (conflict) return;
    if (event.submitter?.value !== "submit") {
        dirty = true;
        savePending();
        return;
    }
    if (writing) {
        saveStatus.textContent = "Saving your latest change. Please submit once it finishes.";
        return;
    }
    const count = answersForm.querySelectorAll("fieldset").length -
                  answersForm.querySelectorAll("input[type=radio]:checked").length;
    if (window.confirm(count + " unanswered. Submit final answers and close this attempt?")) {
        finishing = true;
        const action = document.createElement("input");
        action.type = "hidden";
        action.name = "action";
        action.value = "submit";
        answersForm.append(action);
        answersForm.submit();
    }
});
window.addEventListener("beforeunload", event => {
    if ((writing || dirty) && !finishing) event.preventDefault();
});
