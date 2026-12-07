const byId = (id) => document.getElementById(id);
const connectDialog = byId("connect-dialog");
const uploadDialog = byId("upload-dialog");
const detailDialog = byId("detail-dialog");
const connectForm = byId("connect-form");
const uploadForm = byId("upload-form");
const searchForm = byId("search-form");
const passwordDialog = byId("password-dialog");
const passwordForm = byId("password-form");
const statusLabels = {
  queued: "Queued", processing: "Indexing", partial: "Retrying", complete: "Indexed", failed: "Failed",
};
const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const activeJobs = new Map();
let session = null;
let refreshTimer;
let libraryRequest = 0;
let detailRequest = 0;
let librarySignature = "";
let passwordMode = "login";

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(label, action) {
  const node = element("button", "button outline small", label);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function message(id, text = "", error = false) {
  const node = byId(id);
  node.textContent = text;
  node.hidden = !text;
  node.classList.toggle("error", error);
}

function prettyTime(value) {
  return dateTime.format(new Date(value));
}

function localDate(value) {
  return new Date(value).toISOString();
}

function apiPath(suffix) {
  return "/workspaces/" + encodeURIComponent(session.identity.workspace) + suffix;
}

async function request(path, options = {}, auth = session) {
  const headers = new Headers(options.headers);
  if (options.json !== undefined) headers.set("Content-Type", "application/json");
  if (auth?.token) headers.set("Authorization", "Bearer " + auth.token);
  const response = await fetch("/api/v1" + path, {
    method: options.method,
    body: options.json === undefined ? options.body : JSON.stringify(options.json),
    headers,
    signal: auth?.controller.signal,
    cache: "no-store",
  });
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error("The server did not return a TraceGraph response.");
  }
  if (!response.ok) {
    if (response.status === 401 && auth === session) disconnect();
    throw new Error(data.error?.message || "The request could not be completed.");
  }
  return data;
}

function report(id, error) {
  if (error.name !== "AbortError") message(id, error.message, true);
}

function openConnect() {
  message("connect-message");
  connectForm.reset();
  connectDialog.showModal();
}

function disconnect() {
  session?.controller.abort();
  session = null;
  clearTimeout(refreshTimer);
  activeJobs.clear();
  libraryRequest += 1;
  detailRequest += 1;
  librarySignature = "";
  byId("documents-body").replaceChildren();
  byId("service-filter").replaceChildren(new Option("All services", ""));
  byId("results").replaceChildren();
  byId("result-count").textContent = "";
  byId("detail-body").replaceChildren();
  byId("workspace-name").textContent = "";
  byId("document-count").textContent = "";
  for (const id of ["search-button", "upload-submit", "refresh-documents"]) byId(id).disabled = false;
  byId("answer-controls").hidden = true;
  byId("answer-button").disabled = false;
  byId("search-mode").querySelector('[value="semantic"]')?.remove();
  for (const id of ["workspace-message", "documents-message", "detail-message"]) message(id);
  message("search-message", "Search for a term or question to see matching passages.");
  connectForm.reset();
  uploadForm.reset();
  searchForm.reset();
  for (const dialog of [uploadDialog, detailDialog]) dialog.close();
  byId("welcome").hidden = false;
  byId("workspace").hidden = true;
  document.querySelector(".nav").hidden = true;
  byId("account-button").textContent = "Connect workspace";
}

function showView(view, focus = true) {
  for (const name of ["investigate", "documents"]) {
    const selected = view === name;
    byId(name + "-view").hidden = !selected;
    const tab = document.querySelector("[data-view=" + name + "]");
    if (selected) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  if (focus) byId(view + "-title").focus();
}

connectForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const token = byId("token").value.trim();
  const candidate = { token, controller: new AbortController() };
  byId("connect-submit").disabled = true;
  message("connect-message");
  try {
    const identity = await request("/me", {}, candidate);
    if (!connectDialog.open) return;
    connectForm.reset();
    connectDialog.close();
    showWorkspace(candidate, identity);
  } catch (error) {
    report("connect-message", error);
  } finally {
    byId("connect-submit").disabled = false;
  }
});

function showWorkspace(candidate, identity) {
  session = { ...candidate, identity };
  byId("welcome").hidden = true;
  byId("workspace").hidden = false;
  document.querySelector(".nav").hidden = false;
  byId("account-button").textContent = identity.personal ? "Log out" : "Disconnect";
  byId("workspace-name").textContent = identity.personal ? identity.name + " · Personal workspace" : identity.workspace + " · " + identity.role;
  byId("upload-button").hidden = identity.role !== "admin" || identity.read_only;
  byId("answer-controls").hidden = !identity.groq_answers;
  if (identity.semantic) {
    const modes = byId("search-mode");
    modes.prepend(new Option("Semantic + keyword", "semantic"));
    modes.value = "semantic";
  }
  showView("investigate");
  refreshDocuments();
}

function openPassword(mode) {
  passwordMode = mode;
  passwordForm.reset();
  const signup = mode === "signup";
  const label = signup ? "Sign up" : "Log in";
  byId("password-title").textContent = label;
  byId("password-submit").textContent = label;
  byId("password").minLength = signup ? 12 : 1;
  byId("password").autocomplete = signup ? "new-password" : "current-password";
  byId("password-help").hidden = !signup;
  message("password-message");
  if (!passwordDialog.open) passwordDialog.showModal();
}

passwordForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const credentials = { username: byId("username").value.trim().toLowerCase(), password: byId("password").value };
  const candidate = { controller: new AbortController() };
  const submit = byId("password-submit");
  submit.disabled = true;
  message("password-message");
  try {
    if (passwordMode === "signup") {
      await request("/auth/signup", { method: "POST", json: credentials }, candidate);
      openPassword("login");
      byId("username").value = credentials.username;
    }
    await request("/auth/login", { method: "POST", json: credentials }, candidate);
    const identity = await request("/me", {}, candidate);
    passwordDialog.close();
    showWorkspace(candidate, identity);
  } catch (error) {
    report("password-message", error);
  } finally {
    submit.disabled = false;
  }
});

async function restorePasswordSession() {
  const candidate = { controller: new AbortController() };
  try {
    const status = await request("/auth/status", {}, candidate);
    if (!status.enabled) return;
    byId("password-actions").hidden = false;
    byId("welcome-connect").textContent = "Use a workspace token";
    byId("welcome-connect").className = "button outline";
    const identity = await request("/me", {}, candidate);
    if (!session && !connectDialog.open && !passwordDialog.open) showWorkspace(candidate, identity);
  } catch {
    // An unauthenticated visitor can continue from the welcome screen.
  }
}

async function signOut() {
  if (!session) return openConnect();
  try {
    if (session.identity.personal) await request("/auth/logout", { method: "POST", json: {} });
    disconnect();
  } catch (error) {
    report("workspace-message", error);
  }
}

function badge(status) {
  const node = element("span", "badge", statusLabels[status] || status);
  node.dataset.status = status;
  return node;
}

function renderLibrary(documents) {
  byId("document-count").textContent = String(documents.length);
  const services = [...new Set(documents.map((doc) => doc.service))].sort();
  const select = byId("service-filter");
  const current = select.value;
  const previousOption = current && !services.includes(current) ? [new Option(current, current)] : [];
  select.replaceChildren(new Option("All services", ""), ...services.map((service) => new Option(service, service)), ...previousOption);
  select.value = current;
  byId("documents-body").replaceChildren(...documents.map((doc) => {
    const row = element("tr");
    const title = element("td");
    title.append(element("div", "doc-title", doc.title), element("div", "ref", doc.source));
    const status = element("td");
    status.append(badge(doc.status));
    const actions = element("td");
    actions.append(button("View versions", () => showVersions(doc)));
    row.append(title, element("td", "", doc.service), element("td", "", prettyTime(doc.effective_at)), status, actions);
    return row;
  }));
  byId("library").hidden = !documents.length;
  const empty = session.identity.role === "admin" ? "Upload your first document to start searching." : "No documents are indexed in this workspace yet.";
  message("documents-message", documents.length ? "" : empty);
}

async function refreshDocuments() {
  if (!session) return;
  const requestId = ++libraryRequest;
  const owner = session;
  clearTimeout(refreshTimer);
  byId("refresh-documents").disabled = true;
  try {
    const { documents } = await request(apiPath("/documents"));
    if (session !== owner || requestId !== libraryRequest) return;
    const signature = JSON.stringify(documents);
    if (signature !== librarySignature) {
      renderLibrary(documents);
      librarySignature = signature;
    }
    if (documents.length) message("documents-message");
    const tracked = [...activeJobs];
    const outcomes = await Promise.allSettled(tracked.map(([id]) => request("/jobs/" + encodeURIComponent(id))));
    if (session !== owner || requestId !== libraryRequest) return;
    for (const [index, outcome] of outcomes.entries()) {
      const [id, title] = tracked[index];
      if (outcome.status === "fulfilled" && ["complete", "failed"].includes(outcome.value.status)) {
        activeJobs.delete(id);
        const failed = outcome.value.status === "failed";
        message("workspace-message", failed ? title + " could not be indexed. " + outcome.value.error : title + " is indexed and ready to search.", failed);
      }
    }
    if (activeJobs.size || documents.some((doc) => ["queued", "processing", "partial"].includes(doc.status))) {
      refreshTimer = setTimeout(refreshDocuments, 1800);
    }
  } catch (error) {
    if (session === owner && requestId === libraryRequest) {
      report("documents-message", error);
      if (activeJobs.size) refreshTimer = setTimeout(refreshDocuments, 3000);
    }
  } finally {
    if (requestId === libraryRequest) byId("refresh-documents").disabled = false;
  }
}

function showUpload(source = null) {
  uploadForm.reset();
  byId("upload-title").textContent = source ? "Upload new version" : "Upload document";
  byId("source").readOnly = Boolean(source);
  if (source) {
    byId("source").value = source.source;
    byId("title").value = source.title;
    byId("upload-service").value = source.service;
  }
  message("upload-message");
  uploadDialog.showModal();
}

byId("file").addEventListener("change", () => {
  const file = byId("file").files[0];
  if (!file) return;
  const base = file.name.replace(/\.[^.]+$/, "");
  if (!byId("title").value) byId("title").value = base.slice(0, 160);
  if (!byId("source").value) {
    byId("source").value = base.toLowerCase().replace(/[^a-z0-9_.-]+/g, "-").replace(/^[^a-z0-9]+/, "").slice(0, 96);
  }
});

uploadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const owner = session;
  const fields = new FormData(uploadForm);
  const title = fields.get("title").trim();
  const file = fields.get("file");
  if (!file.size || file.size > 2 * 1024 * 1024 || !/\.(md|txt|pdf)$/i.test(file.name)) {
    message("upload-message", "Choose a nonempty Markdown, text, or PDF file of up to 2 MB.", true);
    return;
  }
  const mime = { md: "text/markdown", txt: "text/plain", pdf: "application/pdf" }[file.name.split(".").pop().toLowerCase()];
  fields.set("file", new Blob([file], { type: mime }), file.name);
  fields.set("title", title);
  byId("upload-submit").disabled = true;
  message("upload-message", "Sending document…");
  try {
    fields.set("effective_at", fields.get("effective_at") ? localDate(fields.get("effective_at")) : new Date().toISOString());
    const uploaded = await request(apiPath("/documents"), { method: "POST", body: fields });
    if (session !== owner) return;
    activeJobs.set(uploaded.job_id, title);
    if (uploadDialog.open) uploadDialog.close();
    uploadForm.reset();
    showView("documents");
    message("workspace-message", uploaded.duplicate ? "This version already exists. Checking its indexing status." : title + " was queued for indexing.");
    refreshDocuments();
  } catch (error) {
    if (session === owner) report("upload-message", error);
  } finally {
    if (session === owner) byId("upload-submit").disabled = false;
  }
});

function reference(passage) {
  const lines = passage.first_line === passage.last_line ? "line " + passage.first_line : "lines " + passage.first_line + "–" + passage.last_line;
  return [passage.source, passage.page ? "page " + passage.page : "", lines].filter(Boolean).join(" · ");
}

function evidenceCard(match, excerpt) {
  const card = element("article", "result");
  const header = element("div", "result-header");
  const title = element("div");
  title.append(element("h3", "", match.title), element("div", "ref", reference(match)));
  header.append(title, button("Open citation", () => showCitation(match)));
  card.append(header, element("blockquote", "excerpt", excerpt));
  return card;
}

function renderMatches(matches) {
  byId("result-count").textContent = matches.length + (matches.length === 1 ? " passage" : " passages");
  message("search-message", matches.length ? "" : "No matching passages. Try different terms or remove a filter.");
  byId("results").replaceChildren(...matches.map((match) => evidenceCard(match, match.passage)));
}

function renderAnswer(result) {
  if (result.abstained) {
    message("search-message", result.answer);
    return;
  }
  const heading = element("h3", "", "Answer from cited passages");
  const citations = result.citations.map((citation) => evidenceCard(citation, citation.quote));
  byId("results").replaceChildren(heading, ...citations);
  byId("result-count").textContent = citations.length + (citations.length === 1 ? " citation" : " citations");
  message("search-message");
}

searchForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const owner = session;
  const data = new FormData(searchForm);
  const question = data.get("question").trim();
  if (question.length < 3) {
    message("search-message", "Enter at least three characters to search.", true);
    return;
  }
  const payload = { workspace: session.identity.workspace, question, mode: data.get("mode") };
  const answering = event.submitter?.id === "answer-button";
  if (answering) payload.send_to_groq = true;
  if (data.get("service")) payload.service = data.get("service");
  byId("search-button").disabled = true;
  byId("answer-button").disabled = true;
  byId("results").replaceChildren();
  byId("result-count").textContent = "";
  message("search-message", answering ? "Checking the answer against source passages…" : "Searching indexed passages…");
  try {
    if (data.get("as_of")) payload.as_of = localDate(data.get("as_of"));
    const result = await request(answering ? "/answers" : "/search", { method: "POST", json: payload });
    if (session === owner) {
      if (answering) renderAnswer(result);
      else renderMatches(result.matches);
    }
  } catch (error) {
    if (session === owner) report("search-message", error);
  } finally {
    if (session === owner) {
      byId("search-button").disabled = false;
      byId("answer-button").disabled = false;
    }
  }
});

function openDetail(title) {
  byId("detail-title").textContent = title;
  byId("detail-body").replaceChildren();
  message("detail-message", "Loading…");
  detailDialog.showModal();
}

async function showCitation(match) {
  openDetail("Source citation");
  const requestId = ++detailRequest;
  const owner = session;
  try {
    const passage = await request("/chunks/" + encodeURIComponent(match.chunk_id));
    if (session !== owner || requestId !== detailRequest || !detailDialog.open) return;
    byId("detail-title").textContent = passage.title;
    const versionText = "Effective " + prettyTime(passage.effective_at);
    const header = element("p", "muted", reference(passage) + " · " + versionText);
    const heading = passage.heading ? element("p", "ref", passage.heading) : null;
    const block = element("div", "source-lines");
    const lines = passage.passage.split(/\r\n|[\n\r\u000b\u000c\u001c-\u001e\u0085\u2028\u2029]/);
    for (const [index, line] of lines.entries()) {
      const row = element("div", "source-line");
      row.append(element("span", "line-number", String(passage.first_line + index)), element("span", "", line));
      block.append(row);
    }
    const ref = passage.title + " · " + reference(passage) + " · effective " + passage.effective_at + " · version " + passage.version_id;
    const actions = element("div", "dialog-actions");
    actions.append(button("Copy citation", async () => {
      try {
        await navigator.clipboard.writeText(ref);
        message("detail-message", "Citation copied.");
      } catch {
        message("detail-message", ref);
      }
    }));
    byId("detail-body").append(header, ...(heading ? [heading] : []), block, actions);
    message("detail-message");
  } catch (error) {
    if (session === owner && requestId === detailRequest && detailDialog.open) report("detail-message", error);
  }
}

async function showVersions(doc) {
  openDetail(doc.title);
  const requestId = ++detailRequest;
  const owner = session;
  try {
    const { versions } = await request("/documents/" + encodeURIComponent(doc.document_id) + "/versions");
    if (session !== owner || requestId !== detailRequest || !detailDialog.open) return;
    const list = element("ul", "version-list");
    for (const version of versions) {
      const item = element("li");
      const details = element("div");
      details.append(element("div", "", prettyTime(version.effective_at)), element("div", "ref", version.version_id));
      item.append(details, badge(version.status));
      list.append(item);
    }
    byId("detail-body").append(element("p", "ref", doc.source), list);
    if (session.identity.role === "admin" && !session.identity.read_only) byId("detail-body").append(button("Upload new version", () => {
      detailDialog.close();
      showUpload(doc);
    }));
    message("detail-message");
    if (["failed", "partial"].includes(doc.status)) {
      const job = await request("/jobs/" + encodeURIComponent(doc.job_id));
      if (session === owner && requestId === detailRequest && detailDialog.open) message("detail-message", job.error || "Indexing is still in progress.", job.status === "failed");
    }
  } catch (error) {
    if (session === owner && requestId === detailRequest && detailDialog.open) report("detail-message", error);
  }
}

byId("account-button").addEventListener("click", signOut);
byId("welcome-connect").addEventListener("click", openConnect);
byId("welcome-signup").addEventListener("click", () => openPassword("signup"));
byId("welcome-login").addEventListener("click", () => openPassword("login"));
byId("upload-button").addEventListener("click", () => showUpload());
byId("refresh-documents").addEventListener("click", refreshDocuments);
for (const button of document.querySelectorAll("[data-view]")) {
  button.addEventListener("click", () => showView(button.dataset.view));
}
for (const button of document.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => button.closest("dialog").close());
}
connectDialog.addEventListener("close", () => connectForm.reset());
passwordDialog.addEventListener("close", () => passwordForm.reset());
restorePasswordSession();
