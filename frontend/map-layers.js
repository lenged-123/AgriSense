/* 两种底图共用 GCJ-02 坐标，离线网格不请求外部瓦片。 */
const DeviceMaps = (() => {
  const green = '#236945';
  const icon = '/static/vendor/map-pin.svg';
  let sdk;
  function loadTencent(key, timeoutMs = 12000) {
    if (!sdk) {
      sdk = new Promise((resolve, reject) => {
        const script = document.createElement('script');
        const timer = setTimeout(() => reject(Error('腾讯地图加载超时')), timeoutMs);
        script.src = 'https://map.qq.com/api/gljs?v=1.exp&libraries=service&key=' + encodeURIComponent(key);
        script.onload = () => {
          clearTimeout(timer);
          if (window.TMap?.Map) resolve(window.TMap);
          else reject(Error('腾讯地图未就绪'));
        };
        script.onerror = () => {
          clearTimeout(timer);
          reject(Error('腾讯地图加载失败'));
        };
        document.head.appendChild(script);
      }).catch(error => { sdk = null; throw error; });
    }
    return sdk;
  }

  function tencent(T, el, center, zoom, pick) {
    const ll = p => new T.LatLng(p.lat, p.lng);
    const map = new T.Map(el, { center: ll(center), zoom, viewMode: '2D', showControl: true });
    const layers = [];
    const clear = () => layers.splice(0).forEach(layer => layer.setMap(null));
    const click = e => pick(e.latLng.getLng(), e.latLng.getLat());
    map.on('click', click);
    const area = { color: 'rgba(35,105,69,0.19)', showBorder: true, borderColor: green, borderWidth: 2 };
    function draw(point, radius, vertices) {
      clear();
      if (radius && point) {
        layers.push(new T.MultiCircle({ map, styles: { field: new T.CircleStyle(area) },
          geometries: [{ id: 'circle', styleId: 'field', center: ll(point), radius }] }));
      }
      if (vertices.length >= 3) {
        layers.push(new T.MultiPolygon({ map, styles: { field: new T.PolygonStyle(area) },
          geometries: [{ id: 'boundary', styleId: 'field', paths: vertices.map(ll) }] }));
      }
      if (vertices.length === 2) {
        layers.push(new T.MultiPolyline({ map, styles: { edge: new T.PolylineStyle({color: green, width: 3}) },
          geometries: [{ id: 'edge', styleId: 'edge', paths: vertices.map(ll) }] }));
      }
      const markers = vertices.map((v, i) => ({id: 'v' + i, styleId: 'vertex', position: ll(v)}));
      if (point) markers.push({id: 'device', styleId: 'device', position: ll(point)});
      if (markers.length) {
        layers.push(new T.MultiMarker({map, styles: {
          device: new T.MarkerStyle({width: 30, height: 30, anchor: {x: 15, y: 28}, src: location.origin + icon}),
          vertex: new T.MarkerStyle({width: 12, height: 12, anchor: {x: 6, y: 6}, src: location.origin + '/static/vendor/circle.svg'}),
        }, geometries: markers}));
      }
    }
    return {
      draw, focus(p, z) { map.setCenter(ll(p)); map.setZoom(z); },
      destroy() { clear(); map.off('click', click); map.destroy(); },
    };
  }

  function grid(el, center, zoom, pick) {
    const map = L.map(el, {
      attributionControl: false, doubleClickZoom: false, minZoom: 3, maxZoom: 20,
      maxBounds: [[-85, -180], [85, 180]], zoomControl: false,
    }).setView(center, zoom);
    L.control.scale({imperial: false, position: 'bottomleft'}).addTo(map);
    const grid = L.gridLayer({tileSize: 160, noWrap: true});
    grid.createTile = coord => {
      const tile = L.DomUtil.create('div', 'geo-tile');
      const corner = map.unproject(L.point(coord.x, coord.y).multiplyBy(160), coord.z);
      const n = Math.max(1, Math.floor(coord.z / 3));
      tile.textContent = corner.lng.toFixed(n) + '°, ' + corner.lat.toFixed(n) + '°';
      return tile;
    };
    grid.addTo(map);
    const overlays = L.layerGroup().addTo(map);
    const marker = L.icon({ iconUrl: icon, iconSize: [30, 30], iconAnchor: [15, 28] });
    const style = { color: green, weight: 2, fillOpacity: 0.18, interactive: false };
    map.on('click', e => pick(e.latlng.lng, e.latlng.lat));
    const resize = new ResizeObserver(() => map.invalidateSize());
    resize.observe(el);
    return {
      draw(point, radius, vertices) {
        overlays.clearLayers();
        if (radius && point) L.circle(point, {...style, radius}).addTo(overlays);
        if (vertices.length >= 3) L.polygon(vertices, style).addTo(overlays);
        if (vertices.length === 2) L.polyline(vertices, style).addTo(overlays);
        for (const v of vertices) {
          L.circleMarker(v, {...style, radius: 5, fillColor: 'white', fillOpacity: 1}).addTo(overlays);
        }
        if (point) L.marker(point, {icon: marker, interactive: false}).addTo(overlays);
      },
      zoomBy(delta) { map.zoomIn(delta); },
      focus(p, z) { map.setView(p, z, {animate: false}); },
      destroy() { resize.disconnect(); map.remove(); },
    };
  }
  return {loadTencent, tencent, grid, keyName: 'agrisense.tencent.browserKey'};
})();
