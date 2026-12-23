// Shared by all map pages. LeafletView defines QWebChannel, COLORS and INITIAL_TILES before.
'use strict';

const WHOLE_WORLD = {center: [20, 0], zoom: 2};

// Style sheets of the pages use the colors as var(--name).
for (const [name, value] of Object.entries(COLORS)) {
  document.documentElement.style.setProperty(`--${name}`, value);
}

// Assigned by the page; the tile provider can also be switched from Python later on.
let map = null;
let tileLayer = null;

function setTileProvider(tiles) {
  if (!map) { return; }
  if (tileLayer) { map.removeLayer(tileLayer); }
  tileLayer = L.tileLayer(tiles.url, tiles.options).addTo(map);
}

function createMap() {
  map = L.map('map');
  setTileProvider(INITIAL_TILES);
}

function showBounds(points, options) {
  if (points.length) { map.fitBounds(points, options); }
  else { map.setView(WHOLE_WORLD.center, WHOLE_WORLD.zoom); }
}

// Calls back with the Python object that LeafletView registered for this page.
function connectBridge(onConnected) {
  new QWebChannel(qt.webChannelTransport, (channel) => onConnected(channel.objects.bridge));
}
