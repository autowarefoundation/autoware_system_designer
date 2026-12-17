// Sign-in of a network listener: the status bar button of a page a network
// listener served, opening the form of the daemon's users, or signing out.
// What the page offers follows the access of its session, so the page is
// loaded anew on each change of it.
(function () {
  const SD = window.SD;
  const { element } = SD.widgets;

  let popup = null;

  function field(label, type, autocomplete) {
    const input = element("input");
    input.type = type;
    input.autocomplete = autocomplete;
    input.required = true;
    const wrap = element("label", "", label);
    wrap.appendChild(input);
    return { wrap, input };
  }

  function form() {
    if (popup) return popup;
    popup = SD.widgets.popup("Sign in");
    const body = element("form", "sign-in-form");
    const user = field("User", "text", "username");
    const password = field("Password", "password", "current-password");
    const error = element("div", "sign-in-error");
    const submit = element("button", "primary", "Sign in");
    submit.type = "submit";
    body.append(user.wrap, password.wrap, error, submit);
    body.addEventListener("submit", async (event) => {
      event.preventDefault();
      submit.disabled = true;
      error.textContent = "";
      try {
        await SD.daemon.rpc("auth.login", {
          user: user.input.value,
          password: password.input.value,
        });
        window.location.reload();
      } catch (failure) {
        error.textContent = failure.message.replace(/^[a-z_]+: /, "");
        password.input.value = "";
        submit.disabled = false;
      }
    });
    popup.body.appendChild(body);
    popup.focus = () => user.input.focus();
    return popup;
  }

  async function signOut() {
    await SD.daemon.rpc("auth.logout").catch(() => {});
    window.location.reload();
  }

  // `health` is the daemon's health result, null on a static page.
  function show(health) {
    const button = document.getElementById("status-access");
    if (!button) return;
    const signedIn = !!health?.user;
    button.hidden = !health?.sign_in;
    button.textContent = signedIn ? "Sign out" : "Sign in";
    button.title = signedIn
      ? "End this session of the daemon"
      : "Sign in to launch and stop compute units";
    button.onclick = signedIn
      ? signOut
      : () => {
          const opened = form();
          opened.open();
          opened.focus();
        };
  }

  SD.signIn = { show };
})();
