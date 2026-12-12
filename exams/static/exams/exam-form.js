// Check the current faculty identity before refreshing an open form's token.
const notice = document.querySelector("#exam-session");
const form = notice.closest("form");
let checking = false;
let verified = false;

form.addEventListener("submit", async event => {
    if (verified) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (checking) return;
    checking = true;
    const button = event.submitter;
    try {
        const response = await fetch(notice.dataset.url, {
            credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(10000)
        });
        const session = response.ok && !response.redirected ? await response.json() : null;
        if (session?.user !== notice.dataset.user) {
            throw new Error("Sign in as " + notice.dataset.name +
                " in another tab, then click Save here again. Your edits are still in this form.");
        }
        form.elements.csrfmiddlewaretoken.value = session.token;
        verified = true;
        form.requestSubmit(button || undefined);
    } catch (error) {
        notice.textContent = error.message.startsWith("Sign in as") ? error.message :
            "Could not check your session. Keep this form open and try Save again.";
        notice.hidden = false;
        notice.focus();
    } finally {
        verified = false;
        checking = false;
    }
}, true);
