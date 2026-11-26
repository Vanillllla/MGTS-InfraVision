'use strict';

// All geographic layers belong to the same Leaflet camera. Keep DOM work off the drag path.
function mountMap(el, initialItems, mini) {
  let items = initialItems;
  const location = o => [o.latitude, o.longitude];
  function defaultCenter() {
    const points = (items.length ? items : data.items).filter(o =>
      Number.isFinite(o.latitude) && Number.isFinite(o.longitude));
    if (!points.length) return [55.75, 37.62];
    return [0, 1].map(axis => points.reduce((sum, o) => sum + location(o)[axis], 0) / points.length);
  }
  const view = mini ? null : mapView;
  const candidate = !mini && selectedObj();
  const chosen = candidate && Number.isFinite(candidate.latitude) && Number.isFinite(candidate.longitude) ? candidate : null;
  const map = L.map(el, {
    center: view?.center ?? (chosen ? location(chosen) : defaultCenter()),
    zoom: view?.z ?? (chosen ? 15 : 12), minZoom: 3, maxZoom: 19,
    zoomControl: false, attributionControl: false, inertia: true,
    markerZoomAnimation: true, fadeAnimation: false, scrollWheelZoom: true,
    zoomSnap: 0.25, wheelPxPerZoomLevel: 90
  });
  const offlineTile = 'data:image/svg+xml,' + encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"><defs><pattern id="g" width="64" height="64" patternUnits="userSpaceOnUse"><rect width="64" height="64" fill="#edf1f5"/><path d="M0 64V0H64" fill="none" stroke="#cad6df" stroke-width="2"/></pattern></defs><rect width="256" height="256" fill="url(#g)"/></svg>');
  const overlay = document.createElement('div');
  overlay.className = 'map-ui';
  overlay.innerHTML = `<div class="map-legend"><span><i class="dot s2"></i>Ремонт</span><span><i class="dot s1"></i>Проверка</span><span><i class="dot s0"></i>Исправен</span></div>
    <div class="map-controls"><button data-zoom="1" title="Приблизить" aria-label="Приблизить">${icon('plus')}</button><button data-zoom="-1" title="Отдалить" aria-label="Отдалить">${icon('minus')}</button><button data-fit title="К объектам" aria-label="К объектам">${icon('target')}</button></div>
    <span class="map-msg" hidden>Подложка недоступна · Координатная сетка</span>
    <div class="attribution">© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors</div>`;
  el.appendChild(overlay);
  for (const child of overlay.children) {
    L.DomEvent.disableClickPropagation(child);
    L.DomEvent.disableScrollPropagation(child);
  }
  overlay.onclick = e => {
    const control = e.target.closest('button');
    if (control?.hasAttribute('data-fit')) map.setView(defaultCenter(), 12);
    else if (control?.dataset.zoom) map.setZoom(map.getZoom() + Number(control.dataset.zoom));
  };
  const failedTiles = new Set();
  const notice = overlay.querySelector('.map-msg');
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19, keepBuffer: 2, updateWhenIdle: false, updateInterval: 160, errorTileUrl: offlineTile,
    referrerPolicy: 'strict-origin-when-cross-origin'
  }).on('tileerror', ({tile}) => {
    failedTiles.add(tile);
    notice.hidden = false;
  }).on('tileunload', ({tile}) => {
    if (failedTiles.delete(tile)) notice.hidden = !failedTiles.size;
  }).addTo(map);

  const entries = new Map();
  let activeId;
  function setSelected(id) {
    for (const [key, active] of [[activeId, false], [id, true]]) {
      const marker = entries.get('m' + key)?.marker;
      if (marker) {
        marker.getElement().classList.toggle('active', active);
        marker.setZIndexOffset(active ? 10000 : 0);
      }
    }
    activeId = id;
  }
  function updateLayers() {
    const zoom = map.getZoom();
    const heat = !mini && mapMode === 'heat';
    const groups = new Map();
    for (const o of items) {
      if (!Number.isFinite(o.latitude) || !Number.isFinite(o.longitude) || (heat && !o.status)) continue;
      const xy = map.project(location(o), zoom);
      const key = !heat && zoom < 16 ? [Math.floor(xy.x / 48), Math.floor(xy.y / 48)].join('/') : o.id;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(o);
    }
    const keep = new Set();
    for (const [cell, group] of groups) {
      const o = group[0], cluster = group.length > 1;
      const key = heat ? 'h' + o.id : cluster ? 'c' + cell : 'm' + o.id;
      keep.add(key);
      const title = heat ? '' : cluster ? group.length + ' объектов' : idText(o) + ' · ' + statusNames[o.status];
      const pos = cluster ? [0, 1].map(axis =>
        group.reduce((sum, item) => sum + location(item)[axis], 0) / group.length) : location(o);
      const signature = [title, heat ? o.status : '', ...pos].join('|');
      const previous = entries.get(key);
      if (previous?.signature === signature) continue;
      if (previous) previous.marker.remove();
      const size = heat ? 120 : 32;
      const html = heat ? '' : cluster ? String(group.length) :
        `<span class="pin-shape s${o.status}">${icon(['check', 'warn', 'wrench'][o.status])}</span>`;
      const marker = L.marker(pos, {
        icon: L.divIcon({className: heat ? 'heat heat-' + o.status : cluster ? 'cluster' : 'marker',
          html, iconSize: [size, size], iconAnchor: [size / 2, heat || cluster ? size / 2 : size]}),
        interactive: !heat, keyboard: !heat, autoPanOnFocus: false, title,
        pane: heat ? 'overlayPane' : 'markerPane'
      }).addTo(map);
      if (!heat) {
        const node = marker.getElement();
        node.setAttribute('aria-label', title);
        if (cluster) node.dataset.cluster = String(o.id);
        else node.dataset.marker = String(o.id);
        const activate = () => {
          if (cluster) map.setView(pos, Math.min(19, map.getZoom() + 2));
          else if (mini) {
            selected = lastObject = o.id;
            mapView = null;
            go('map');
          } else select(o.id);
        };
        marker.on('click', activate);
        node.addEventListener('keydown', e => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            e.stopPropagation();
            activate();
          }
        });
      }
      entries.set(key, {marker, signature});
    }
    for (const [key, entry] of entries) {
      if (!keep.has(key)) { entry.marker.remove(); entries.delete(key); }
    }
    setSelected(selected);
    for (const b of overlay.querySelectorAll('[data-zoom]')) {
      b.disabled = Number(b.dataset.zoom) > 0 ? zoom >= map.getMaxZoom() : zoom <= map.getMinZoom();
    }
  }
  function saveView() {
    if (!mini) mapView = {z: map.getZoom(), center: map.getCenter()};
  }
  map.on('zoomend', updateLayers).on('moveend', saveView);
  const observer = new ResizeObserver(() => map.invalidateSize({animate: false}));
  observer.observe(el);
  updateLayers();
  saveView();
  return {
    setItems(next) { items = next; updateLayers(); },
    setSelected,
    destroy() { saveView(); observer.disconnect(); map.remove(); }
  };
}
