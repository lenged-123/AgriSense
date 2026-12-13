const DeviceMap = {
  props: ['devices'],
  emits: ['saved'],
  template: '#device-map-template',
  setup(props, {emit}) {
    const {ref, computed, watch, onMounted, onBeforeUnmount} = Vue;
    const el = ref(null), selected = ref(props.devices[0].device_id);
    const device = computed(() => props.devices.find(d => d.device_id === selected.value));
    const lng = ref(''), lat = ref(''), mode = ref('point'), radius = ref(100);
    const vertices = ref([]), drawing = ref(false), saving = ref(false);
    const error = ref(''), saved = ref(null), settingsOpen = ref(false);
    const provider = ref('坐标网格'), notice = ref(''), browserKey = ref('');
    const keyName = DeviceMaps.keyName;
    const keySaved = ref(false), keyError = ref('');
    const searchReady = ref(false);
    let map, disposed = false;
    const point = computed(() => Number.isFinite(lng.value) && Math.abs(lng.value) <= 180 &&
      Number.isFinite(lat.value) && Math.abs(lat.value) <= 85
      ? {lng: lng.value, lat: lat.value} : null);
    const validRadius = computed(() => Number.isFinite(radius.value) && radius.value >= 1 && radius.value <= 100000);
    const payload = computed(() => ({
      ...point.value, mode: mode.value,
      ...(mode.value === 'circle' ? {radius_m: radius.value} : {}),
      vertices: mode.value === 'polygon' ? vertices.value : [],
    }));
    const dirty = computed(() => JSON.stringify(payload.value) !== saved.value);
    const valid = computed(() => point.value && (mode.value !== 'circle' || validRadius.value)
      && (mode.value !== 'polygon' || vertices.value.length >= 3));
    const area = computed(() => {
      if (!valid.value || mode.value === 'point') return '';
      let m2 = Math.PI * radius.value ** 2;
      if (mode.value === 'polygon') {
        const points = vertices.value, rad = Math.PI / 180;
        let sum = 0;
        points.forEach((p, i) => {
          const q = points[(i + 1) % points.length];
          sum += (q.lng - p.lng) * rad * (Math.sin(p.lat * rad) + Math.sin(q.lat * rad));
        });
        m2 = Math.abs(sum) * 6371008.8 ** 2 / 2;
      }
      return Math.round(m2).toLocaleString() + ' m² · ' + (m2 * 0.0015).toFixed(2) + ' 亩';
    });
    function view() {
      if (!point.value) return [{lng: 116.397, lat: 39.908}, 10];
      const p = point.value;
      let span = mode.value === 'circle' && validRadius.value ? radius.value : 50;
      const cos = Math.cos(p.lat * Math.PI / 180);
      for (const v of payload.value.vertices) {
        span = Math.max(span, Math.abs(v.lng - p.lng) * 111320 * cos, Math.abs(v.lat - p.lat) * 111320);
      }
      const z = Math.floor(Math.log2(156543 * cos * Math.min(el.value.clientWidth, el.value.clientHeight) / (2.6 * span)));
      return [p, Math.min(18, Math.max(3, z))];
    }
    function focus() { map?.focus(...view()); }
    function restore() {
      const loc = device.value?.location;
      lng.value = loc?.lng ?? '';
      lat.value = loc?.lat ?? '';
      radius.value = loc?.radius_m ?? 100;
      mode.value = loc?.mode || 'point';
      vertices.value = [...(loc?.vertices || [])];
      drawing.value = false;
      error.value = '';
      saved.value = JSON.stringify(payload.value);
      focus();
    }
    function select(event) {
      if (dirty.value && !confirm('放弃当前设备未保存的更改？')) {
        event.target.value = selected.value;
        return;
      }
      selected.value = event.target.value;
      restore();
    }
    function locatePlace(place) {
      if (saving.value) return;
      drawing.value = false;
      pick(place.lng, place.lat);
      map?.focus(point.value, 16);
    }
    function pick(x, y) {
      if (saving.value) return;
      const p = {lng: +x.toFixed(6), lat: +y.toFixed(6)};
      if (Math.abs(p.lng) > 180 || Math.abs(p.lat) > 85) return;
      if (drawing.value) {
        const vs = vertices.value;
        if (vs.length === 100) { error.value = '边界最多 100 个点'; return; }
        if (vs.some(v => v.lng === p.lng && v.lat === p.lat)) return;
        vs.push(p);
      } else {
        lng.value = p.lng;
        lat.value = p.lat;
      }
    }
    function changeMode(value) {
      mode.value = value;
      drawing.value = value === 'polygon' && !!point.value;
    }
    function draw() {
      map?.draw(point.value, mode.value === 'circle' && validRadius.value ? radius.value : null,
        payload.value.vertices);
    }
    function offline(message) {
      map?.destroy();
      el.value.replaceChildren();
      map = DeviceMaps.grid(el.value, ...view(), pick);
      provider.value = '坐标网格';
      notice.value = message;
      draw();
    }
    function readBrowserKey() {
      let key = '';
      try {
        key = localStorage.getItem(keyName);
        const legacy = sessionStorage.getItem(keyName);
        if (!key && legacy) {
          key = legacy;
          localStorage.setItem(keyName, key);
        }
        if (legacy) sessionStorage.removeItem(keyName);
        keySaved.value = !!key;
      } catch {
        keyError.value = '浏览器存储不可用，无法保证 Key 长期保存';
      }
      return key;
    }
    async function load() {
      notice.value = '正在加载地图…';
      try {
        const configuredKey = readBrowserKey() || (await api('/map-config')).key;
        if (disposed) return;
        if (!configuredKey) return offline('腾讯地图未配置 Key');
        const sdk = await DeviceMaps.loadTencent(configuredKey);
        if (disposed) return;
        searchReady.value = !!(sdk.service?.Suggestion || sdk.service?.Search || sdk.service?.Geocoder);
        map = DeviceMaps.tencent(sdk, el.value, ...view(), pick);
        provider.value = '腾讯地图';
        notice.value = '';
        draw();
      } catch (e) {
        if (!disposed) offline('腾讯地图不可用，请检查网络和 Key');
      }
    }
    function applyKey(clear = false) {
      const key = browserKey.value.trim();
      if (!clear && !key) return;
      if (dirty.value && !confirm('更换 Key 将刷新页面并放弃未保存的更改，继续？')) return;
      try {
        sessionStorage.removeItem(keyName);
        if (clear) localStorage.removeItem(keyName);
        else localStorage.setItem(keyName, key);
      } catch {
        keyError.value = '无法更新 Key，请检查浏览器的站点存储权限';
        return;
      }
      location.reload();
    }
    async function save() {
      if (!valid.value || saving.value) return;
      saving.value = true;
      error.value = '';
      const body = JSON.stringify(payload.value);
      try {
        const result = await api('/devices/' + encodeURIComponent(selected.value) + '/location',
          {method: 'PUT', body});
        if (disposed) return;
        saved.value = body;
        drawing.value = false;
        emit('saved', selected.value, result.location);
        focus();
      } catch (e) {
        error.value = e.message;
      } finally { saving.value = false; }
    }
    restore();
    watch(payload, () => {
      error.value = '';
      try { draw(); } catch { offline('腾讯地图绘制失败'); }
    }, {deep: true});
    watch(() => JSON.stringify(device.value?.location), value => {
      if (!device.value) { selected.value = props.devices[0].device_id; restore(); }
      else if (!dirty.value && value !== undefined) restore();
    });
    onMounted(load);
    onBeforeUnmount(() => { disposed = true; map?.destroy(); });
    return {el, selected, select, mode, changeMode, radius, lng, lat, point, valid, validRadius,
      vertices, drawing, area, error, dirty, saving, save, restore, focus, provider, notice,
      settingsOpen, browserKey, keySaved, keyError, applyKey, searchReady, locatePlace, zoom: delta => map?.zoomBy(delta),
      useGrid: () => { offline('已切换至坐标网格'); settingsOpen.value = false; }};
  },
};
