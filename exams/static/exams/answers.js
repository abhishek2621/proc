// Serialize browser writes, mirror unsaved drafts in localStorage, and flush before expiry.
const answersForm = document.querySelector("#answers");
const saveStatus = document.querySelector("#save-status");
const revision = answersForm.elements.revision;
const attemptId = answersForm.dataset.attempt;
const backupKey = attemptId ? "attempt-draft:" + attemptId : null;
let dirty = false;
let writing = false;
let conflict = false;
let finishing = false;
let inflight = null;

function snapshotDraft() {
    const answers = {};
    for (const radio of answersForm.querySelectorAll("input[type=radio]:checked")) {
        answers[radio.name] = radio.value;
    }
    for (const box of answersForm.querySelectorAll("input[type=checkbox][name^='question-']")) {
        const choices = answers[box.name] ||= [];
        if (box.checked) choices.push(box.value);
    }
    const flagged = [...answersForm.querySelectorAll("input[name=flagged]:checked")].map(el => el.value);
    return {revision: revision.value, answers, flagged};
}

function saveBackup() {
    if (!backupKey) return;
    try { localStorage.setItem(backupKey, JSON.stringify(snapshotDraft())); } catch {}
}

function clearBackup() {
    if (!backupKey) return;
    try { localStorage.removeItem(backupKey); } catch {}
}

function restoreBackup() {
    if (!backupKey) return;
    let draft;
    try {
        const raw = localStorage.getItem(backupKey);
        if (!raw) return;
        draft = JSON.parse(raw);
    } catch { clearBackup(); return; }
    if (!draft || draft.revision !== revision.value || typeof draft.answers !== "object") {
        clearBackup();
        return;
    }
    let changed = false;
    for (const [name, value] of Object.entries(draft.answers)) {
        if (Array.isArray(value)) {
            const wanted = new Set(value.map(String));
            for (const box of answersForm.querySelectorAll(`input[type=checkbox][name="${CSS.escape(name)}"]`)) {
                const want = wanted.has(box.value);
                if (box.checked !== want) {
                    box.checked = want;
                    changed = true;
                }
            }
        } else {
            const current = answersForm.querySelector(`input[type=radio][name="${CSS.escape(name)}"]:checked`)?.value;
            if (current !== value) {
                const target = answersForm.querySelector(`input[type=radio][name="${CSS.escape(name)}"][value="${CSS.escape(String(value))}"]`);
                if (target) {
                    target.checked = true;
                    changed = true;
                }
            }
        }
    }
    if (Array.isArray(draft.flagged)) {
        const wanted = new Set(draft.flagged.map(String));
        for (const box of answersForm.querySelectorAll("input[name=flagged]")) {
            const want = wanted.has(box.value);
            if (box.checked !== want) {
                box.checked = want;
                changed = true;
            }
        }
    }
    if (changed) {
        window.dispatchEvent(new Event("pageshow"));
        dirty = true;
        saveStatus.textContent = "Restored unsaved choices. Syncing…";
        savePending();
    } else {
        clearBackup();
    }
}

async function savePending() {
    if (inflight) return inflight;
    if (conflict || finishing || !dirty) return;
    inflight = (async () => {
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
                clearBackup();
                saveStatus.textContent = "Save paused. Reload to check your session and the latest saved answers.";
                return;
            }
            if (!response.ok) throw new Error();
            const result = await response.json();
            revision.value = result.revision;
            if (dirty) {
                saveBackup();
                saveStatus.textContent = "Saving latest choice…";
            } else {
                clearBackup();
                saveStatus.textContent = "Saved";
            }
        } catch {
            dirty = true;
            retryDelay = 4000;
            saveBackup();
            saveStatus.textContent = "Save pending. Keep this page open. Retrying…";
        } finally {
            writing = false;
            inflight = null;
            if (dirty && !conflict && !finishing) setTimeout(savePending, retryDelay);
        }
    })();
    return inflight;
}

window.__flushExamAnswers = async () => {
    if (conflict) return;
    if (inflight) await inflight;
    if (dirty && !conflict && !finishing) await savePending();
};

answersForm.addEventListener("change", () => {
    dirty = true;
    saveBackup();
    savePending();
});
window.addEventListener("online", savePending);
answersForm.addEventListener("submit", event => {
    event.preventDefault();
    if (conflict) return;
    if (event.submitter?.value !== "submit") {
        dirty = true;
        saveBackup();
        savePending();
        return;
    }
    if (writing) {
        saveStatus.textContent = "Saving your latest change. Please submit once it finishes.";
        return;
    }
    const fieldsets = [...answersForm.querySelectorAll("fieldset")];
    const answered = fieldsets.filter(fs => fs.querySelector("input[type=radio]:checked, input[type=checkbox][name^='question-']:checked")).length;
    const count = fieldsets.length - answered;
    if (window.confirm(count + " unanswered. Submit final answers and close this attempt?")) {
        finishing = true;
        clearBackup();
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
restoreBackup();
