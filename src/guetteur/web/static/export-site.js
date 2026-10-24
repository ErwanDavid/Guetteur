(() => {
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[c]);
  const date = value => value ? new Date(value).toLocaleString() : "—";
  const entityHref = id => `entity.html?id=${encodeURIComponent(id)}`;
  const docHref = id => `doc.html?id=${encodeURIComponent(id)}`;
  const scores = doc => {
    const s = doc.summary;
    if (!s) return "";
    return `<div class="scores"><span class="score relevance">Relevance <b>${esc(s.relevance)}</b></span>` +
      (s.strangeness == null ? "" : `<span class="score strangeness"><span aria-hidden="true">👽</span> Strangeness <b>${esc(s.strangeness)}</b></span>`) +
      `</div>`;
  };
  const entityLinks = (entities, limit = 10) => {
    if (!entities?.length) return "";
    const shown = entities.slice(0, limit);
    return `<div class="entity-list">${shown.map(e =>
      `<a class="entity" href="${entityHref(e.id)}">${esc(e.type.toLowerCase())}: ${esc(e.name)}</a>`
    ).join("")}${entities.length > limit ? `<span class="meta">and ${entities.length - limit} more</span>` : ""}</div>`;
  };
  const relationHtml = r => `<div class="relation"><a href="${entityHref(r.subject.id)}">${esc(r.subject.name)}</a> ` +
    `<b>${esc(r.predicate)}</b> <a href="${entityHref(r.object.id)}">${esc(r.object.name)}</a>` +
    `<div class="meta">${esc(r.asserted_as)} · confidence ${Number(r.confidence).toFixed(1)} · “${esc(r.evidence)}” · ` +
    `<a href="${docHref(r.document_id)}">${esc(r.document_title || `Document ${r.document_id}`)}</a></div></div>`;
  const summaryHtml = doc => doc.summary
    ? `<p>${esc(doc.summary.summary || "")}</p>`
    : `<p class="meta">No summary available (${esc(doc.summary_status)}).</p>`;
  const makeCard = doc => `<article class="card">${scores(doc)}<h2><a href="${docHref(doc.id)}">${esc(doc.title || doc.url)}</a></h2>` +
    `<div class="meta">${esc(doc.source_id)} · ${esc(doc.kind)} · ${doc.published_at ? `published ${esc(date(doc.published_at))} · ` : ""}` +
    `fetched ${esc(date(doc.fetched_at))} · <a href="${esc(doc.url)}" rel="noopener noreferrer">original</a></div>` +
    `${entityLinks(doc.entities)}${summaryHtml(doc)}</article>`;

  async function start() {
    const root = document.querySelector("[data-page]");
    if (!root) return;
    try {
      const response = await fetch("data.json");
      if (!response.ok) throw new Error(`Could not load site data (${response.status})`);
      const data = await response.json();
      const docsById = new Map(data.documents.map(d => [String(d.id), d]));
      const entitiesById = new Map(data.entities.map(e => [String(e.id), e]));
      const page = root.dataset.page;

      if (page === "articles") {
        const search = root.querySelector("[name=q]");
        const source = root.querySelector("[name=source]");
        const minRel = root.querySelector("[name=min-relevance]");
        const minStrange = root.querySelector("[name=min-strangeness]");
        const sort = root.querySelector("[name=sort]");
        const list = root.querySelector("#article-list");
        [...new Set(data.documents.map(d => d.source_id))].sort().forEach(id => {
          const option = document.createElement("option");
          option.value = id;
          option.textContent = id;
          source.append(option);
        });
        const render = () => {
          const q = search.value.trim().toLocaleLowerCase();
          const relevanceThreshold = Number(minRel.value || 0);
          const strangenessThreshold = Number(minStrange.value || 0);
          const docs = data.documents.filter(d => {
            const haystack = [d.title, d.url, d.source_id, d.summary?.summary,
              ...(d.summary?.topics || []), ...(d.entities || []).map(e => `${e.type} ${e.name}`)]
              .join(" ").toLocaleLowerCase();
            return (!q || haystack.includes(q)) && (!source.value || d.source_id === source.value) &&
              (relevanceThreshold <= 0 || (d.summary?.relevance ?? -1) >= relevanceThreshold) &&
              (strangenessThreshold <= 0 || (d.summary?.strangeness ?? -1) >= strangenessThreshold);
          });
          const newestPublished = (a, b) => (Date.parse(b.published_at || b.fetched_at) - Date.parse(a.published_at || a.fetched_at));
          docs.sort((a, b) => {
            if (sort.value === "relevance") return (b.summary?.relevance ?? -1) - (a.summary?.relevance ?? -1) || newestPublished(a, b);
            if (sort.value === "strangeness") return (b.summary?.strangeness ?? -1) - (a.summary?.strangeness ?? -1) ||
              (b.summary?.relevance ?? -1) - (a.summary?.relevance ?? -1) || newestPublished(a, b);
            if (sort.value === "fetched") return Date.parse(b.fetched_at) - Date.parse(a.fetched_at);
            if (sort.value === "latest") return newestPublished(a, b);
            if (sort.value === "published") {
              if (!a.published_at) return b.published_at ? 1 : Date.parse(b.fetched_at) - Date.parse(a.fetched_at);
              if (!b.published_at) return -1;
              return Date.parse(b.published_at) - Date.parse(a.published_at);
            }
            return 0;
          });
          root.querySelector("#article-count").textContent = `${docs.length} articles`;
          list.innerHTML = docs.length ? docs.map(makeCard).join("") : `<p class="empty">No matching articles.</p>`;
        };
        [search, source, minRel, minStrange, sort].forEach(el => el.addEventListener("input", render));
        render();
      } else if (page === "document") {
        const doc = docsById.get(new URLSearchParams(location.search).get("id"));
        if (!doc) { root.innerHTML = `<p class="error">Document not found in this export.</p>`; return; }
        const relations = data.relations.filter(r => r.document_id === doc.id);
        root.innerHTML = `<div class="card">${scores(doc)}<h2>${esc(doc.title || doc.url)}</h2>` +
          `<div class="meta">${esc(doc.source_id)} · ${esc(doc.kind)} · ${doc.author ? `${esc(doc.author)} · ` : ""}` +
          `${doc.published_at ? `published ${esc(date(doc.published_at))} · ` : ""}fetched ${esc(date(doc.fetched_at))} · ` +
          `<a href="${esc(doc.url)}" rel="noopener noreferrer">original</a></div>${summaryHtml(doc)}` +
          `${doc.summary?.key_points?.length ? `<h3>Key points</h3><ul class="keypoints">${doc.summary.key_points.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}` +
          `${doc.summary?.claims?.length ? `<h3>Claims</h3><ul>${doc.summary.claims.map(x => `<li>${esc(x.claim)} <span class="meta">— ${esc(x.source)} (${x.verified ? "verified" : "unverified"})</span></li>`).join("")}</ul>` : ""}` +
          `${doc.summary?.credibility_notes ? `<p class="meta">${esc(doc.summary.credibility_notes)}</p>` : ""}</div>` +
          `<section class="panel"><h3>Entities (${doc.entities.length})</h3>${entityLinks(doc.entities, Infinity) || `<p class="meta">No entities extracted.</p>`}` +
          `<h3>Relations (${relations.length})</h3>${relations.map(relationHtml).join("") || `<p class="meta">No relations extracted.</p>`}</section>`;
      } else if (page === "entities") {
        const search = root.querySelector("[name=q]");
        const list = root.querySelector("#entity-list");
        const render = () => {
          const q = search.value.trim().toLocaleLowerCase();
          const rows = data.entities.filter(e => `${e.type} ${e.name} ${(e.aliases || []).join(" ")}`.toLocaleLowerCase().includes(q));
          list.innerHTML = rows.length ? rows.map(e => `<article class="card"><a href="${entityHref(e.id)}"><b>${esc(e.name)}</b></a>` +
            `<span class="meta">${esc(e.type)} · mentioned in ${e.document_count} documents</span></article>`).join("") :
            `<p class="empty">No matching entities.</p>`;
          root.querySelector("#entity-count").textContent = `${rows.length} entities`;
        };
        search.addEventListener("input", render);
        render();
        root.querySelector("#relation-list").innerHTML = data.relations.slice(0, 200).map(relationHtml).join("") || `<p class="meta">No relations available.</p>`;
      } else if (page === "entity") {
        const entity = entitiesById.get(new URLSearchParams(location.search).get("id"));
        if (!entity) { root.innerHTML = `<p class="error">Entity not found in this export.</p>`; return; }
        const docs = entity.document_ids.map(id => docsById.get(String(id))).filter(Boolean);
        const relations = data.relations.filter(r => r.subject.id === entity.id || r.object.id === entity.id);
        root.innerHTML = `<div class="card"><span class="entity">${esc(entity.type)}</span><h2>${esc(entity.name)}</h2>` +
          `${entity.aliases?.length ? `<p>Aliases: ${entity.aliases.map(esc).join(", ")}</p>` : ""}` +
          `<p class="meta">Mentioned in ${docs.length} documents · <a href="graph.html">view graph</a></p></div>` +
          `<section class="panel"><h3>Relations (${relations.length})</h3>${relations.map(relationHtml).join("") || `<p class="meta">No relations available.</p>`}` +
          `<h3>Documents</h3>${docs.map(d => `<div class="relation"><a href="${docHref(d.id)}">${esc(d.title || d.url)}</a> <span class="meta">${esc(d.source_id)}</span></div>`).join("")}</section>`;
      } else if (page === "graph") {
        if (!window.cytoscape) throw new Error("Graph library is unavailable");
        const focus = new URLSearchParams(location.search).get("doc");
        const relations = focus ? data.relations.filter(r => String(r.document_id) === focus) : data.relations;
        const ids = new Set();
        relations.forEach(r => { ids.add(r.subject.id); ids.add(r.object.id); });
        const entities = data.entities.filter(e => ids.has(e.id));
        const cy = window.cytoscape({
          container: root.querySelector("#graph"),
          elements: [
            ...entities.map(e => ({data:{id:String(e.id),label:e.name,type:e.type}})),
            ...relations.map((r,i) => ({data:{id:`r${i}`,source:String(r.subject.id),target:String(r.object.id),label:r.predicate,doc:r.document_id}}))
          ],
          style: [
            {selector:"node",style:{label:"data(label)",color:"#dde4ef","background-color":"#4d79a8","font-size":11,"text-wrap":"wrap","text-max-width":120,width:32,height:32}},
            {selector:"edge",style:{label:"data(label)",color:"#aab5c5","line-color":"#65758c","target-arrow-color":"#65758c","target-arrow-shape":"triangle","curve-style":"bezier","font-size":9}}
          ],
          layout:{name:"cose",animate:false}
        });
        cy.on("tap","node",event => {
          const e = entitiesById.get(event.target.id());
          if (e) root.querySelector("#graph-selection").innerHTML = `<a href="${entityHref(e.id)}">${esc(e.type.toLowerCase())}: ${esc(e.name)}</a>`;
        });
      }
    } catch (error) {
      root.innerHTML = `<p class="error">${esc(error.message)}</p>`;
    }
  }
  document.addEventListener("DOMContentLoaded", start);
})();
