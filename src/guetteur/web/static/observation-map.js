(function () {
  const count = document.getElementById("observation-map-count");
  const message = document.getElementById("observation-map-message");
  if (!window.L || !L.markerClusterGroup) {
    count.textContent = "Map unavailable";
    message.textContent = "The map library could not be loaded.";
    return;
  }
  const map = L.map("observation-map", {worldCopyJump: true}).setView([25, 0], 2);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors | City data: <a href="https://www.geonames.org/">GeoNames</a> <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>'
  }).addTo(map);
  const clusters = L.markerClusterGroup({
    maxClusterRadius: 45,
    iconCreateFunction: function (cluster) {
      const reports = cluster.getAllChildMarkers().reduce((sum, marker) => sum + marker.reportCount, 0);
      return L.divIcon({className: "observation-cluster", html: String(reports), iconSize: [36, 36]});
    }
  });
  fetch("/api/observations/map").then(function (response) {
    if (!response.ok) throw new Error("Map data unavailable");
    return response.json();
  }).then(function (data) {
    count.textContent = data.mapped + " mapped / " + data.total + " observations";
    if (!data.mapped) {
      message.textContent = data.total ? "No mapped observations. Geocode city locations to display them." : "No observations to map yet.";
      return;
    }
    const groups = new Map();
    data.observations.forEach(function (item) {
      const key = item.latitude + "," + item.longitude;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(item);
    });
    groups.forEach(function (items) {
      const first = items[0];
      const popup = document.createElement("div");
      popup.className = "observation-map-popup";
      const title = document.createElement("h4");
      title.textContent = first.location || "Approximate location";
      popup.append(title);
      const list = document.createElement("ul");
      items.forEach(function (item) {
        const entry = document.createElement("li");
        const link = document.createElement("a");
        link.href = "/doc/" + encodeURIComponent(item.document_id) + "#observations";
        link.textContent = item.observation;
        const detail = document.createElement("small");
        detail.textContent = [item.date, item.document_title].filter(Boolean).join(" | ");
        entry.append(link, detail);
        list.append(entry);
      });
      popup.append(list);
      const marker = L.marker([first.latitude, first.longitude], {
        title: (first.location || "Location") + ": " + items.length + " observation(s)",
        icon: L.divIcon({className: "observation-location", html: String(items.length), iconSize: [24, 24]})
      });
      marker.reportCount = items.length;
      marker.bindPopup(popup);
      clusters.addLayer(marker);
    });
    map.addLayer(clusters);
  }).catch(function () {
    count.textContent = "Map data unavailable";
    message.textContent = "Could not load observation locations. Please reload the page.";
  });
})();