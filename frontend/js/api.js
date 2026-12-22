// AJ356: Thin wrapper around fetch() so every server call, and every readable error message, is handled in one place.
const API = {
  async json(url, opts) {
    const r = await fetch(url, opts);
    if (!r.ok) {
      let msg = r.statusText;
      try { msg = (await r.json()).detail || msg; } catch (e) { /* AJ357: body was not JSON; keep the status text */ }
      throw new Error(msg);
    }
    return r.json();
  },
  upload(marked, updated) {
    const fd = new FormData();
    fd.append("marked", marked);
    fd.append("updated", updated);
    return API.json("/api/jobs", { method: "POST", body: fd });
  },
  job: (id) => API.json(`/api/jobs/${id}`),
  requests: (id) => API.json(`/api/jobs/${id}/requests`),
  request: (id, rid) => API.json(`/api/jobs/${id}/requests/${rid}`),
  send: (url, method, body) => API.json(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
};
