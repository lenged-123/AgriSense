const PlaceSearch = {
  template: '#place-search-template',
  props: ['devices', 'online', 'disabled'],
  emits: ['locate', 'configure'],
  setup(props, {emit}) {
    const {ref, watch, onBeforeUnmount, nextTick} = Vue;
    const query = ref(''), results = ref([]), active = ref(-1);
    const open = ref(false), busy = ref(false), status = ref('');
    const failed = ref(false);
    const domainDenied = ref(false);
    let sequence = 0, timer;

    function close() {
      ++sequence;
      clearTimeout(timer);
      active.value = -1;
      open.value = busy.value = false;
    }
    function choose(item) {
      if (props.disabled) return;
      query.value = item.title;
      close();
      emit('locate', item);
    }
    function step(direction) {
      const n = results.value.length;
      if (!open.value || !n) return;
      active.value = active.value < 0 ? (direction > 0 ? 0 : n - 1) : (active.value + direction + n) % n;
      nextTick(() => document.getElementById('place-' + active.value)?.scrollIntoView({block: 'nearest'}));
    }
    function toPlace(item) {
      const loc = item?.location;
      const number = x => typeof x === 'string' && x.trim() ? Number(x) : x;
      const lng = number(loc?.getLng?.() ?? loc?.lng);
      const lat = number(loc?.getLat?.() ?? loc?.lat);
      if (!Number.isFinite(lng) || !Number.isFinite(lat) || Math.abs(lng) > 180 || Math.abs(lat) > 85) return null;
      const region = item.ad_info || item;
      const area = [region.province, region.city, region.district].filter(Boolean);
      return {lng, lat, title: item.title || query.value,
        address: item.address || [...new Set(area)].join(' · ') || [lng,lat].join(', ')};
    }
    async function requestPlaces(run) {
      let timeout;
      try {
        const response = await Promise.race([run(), new Promise((_, reject) => {
          timeout = setTimeout(() => reject(new Error('timeout')), 3500);
        })]);
        if (Number(response.status || 0)) throw response;
        const items = response.result ? [response.result] : response.data || [];
        return items.map(toPlace).filter(Boolean);
      } finally {
        clearTimeout(timeout);
      }
    }
    function describeError(error) {
      const code = Number(error?.status || error?.code);
      if (!code) return error?.message === 'timeout' ? '腾讯地点搜索超时' : '腾讯地点搜索未连接';
      const message = String(error.message || '请求失败').replace(/[A-Za-z0-9_-]{24,}/g, '…').slice(0, 90);
      return '腾讯位置服务 ' + code + ' · ' + message;
    }
    async function lookup(keyword, id, submitted) {
      const service = window.TMap?.service;
      const suggest = service?.Suggestion && (() =>
        new service.Suggestion({region: '全国', pageSize: 8}).getSuggestions({keyword}));
      const searchRegion = service?.Search && (() =>
        new service.Search({pageSize: 8}).searchRegion({keyword, cityName: '全国'}));
      const geocode = service?.Geocoder && (() =>
        new service.Geocoder().getLocation({address: keyword}));
      const queries = submitted ? [searchRegion, suggest, geocode] : [suggest, searchRegion, geocode];
      let failure;
      for (const run of queries.filter(Boolean)) {
        try {
          const places = await requestPlaces(run);
          if (id !== sequence) return;
          if (places.length) {
            results.value.push(...places);
            break;
          }
        } catch (e) {
          if (id !== sequence) return;
          // 三个 WebService 接口共用来源域名白名单。
          if (Number(e?.status || e?.code) === 110) {
            domainDenied.value = true;
            failure = e;
            break;
          }
          if (!failure || (!failure.status && e?.status)) failure = e;
        }
      }
      busy.value = false;
      failed.value = !results.value.length && !!failure;
      if (domainDenied.value) {
        status.value = '腾讯位置服务 110 · ' + location.host + ' 未加入 WebService API 域名白名单';
      } else {
        status.value = results.value.length ? '' : failed.value ? describeError(failure) : '没有匹配的地点';
      }
    }
    function search(delay, submitted = false) {
      close();
      failed.value = false;
      domainDenied.value = false;
      results.value = [];
      status.value = '';
      const keyword = query.value.trim();
      if (!keyword) return;
      open.value = true;
      const pair = keyword.split(/\s*[,，]\s*|\s+/);
      if (pair.length === 2 && pair.every(n => /^-?\d+(\.\d+)?$/.test(n))) {
        const [lng, lat] = pair.map(Number);
        const coord = toPlace({title: keyword, address: 'GCJ-02', location: {lng,lat}});
        if (coord) results.value.push(coord);
        else status.value = '坐标超出范围，请核对经度和纬度';
        return;
      }
      results.value = props.devices.filter(d => d.location &&
        [d.plot_name, d.device_id].some(s => s?.toLowerCase().includes(keyword.toLowerCase())))
        .slice(0, 6).map(d => toPlace({title: d.plot_name || d.device_id,
          address: '已保存 · ' + d.device_id, location: d.location})).filter(Boolean);
      if (!props.online || results.value.length) {
        if (!results.value.length) status.value = '未找到已保存的位置，腾讯地点搜索未连接';
        if (!props.online || results.value.some(r => r.title === keyword || r.address.endsWith('· ' + keyword))) return;
      }
      busy.value = true;
      status.value = '搜索中…';
      const id = sequence;
      timer = setTimeout(() => lookup(keyword, id, submitted), delay);
    }
    function submit() {
      if (active.value >= 0) choose(results.value[active.value]);
      else search(0, true);
    }
    watch(query, () => search(350), {flush: 'sync'});
    watch(() => props.online, () => { if (open.value) search(0); });
    onBeforeUnmount(close);
    return {query, results, open, busy, failed, domainDenied, status, active, step, choose, close, submit,
      clear: () => { query.value = ''; },
      reopen: () => { if (!open.value && query.value) search(350); },
      blur: e => { if (!e.currentTarget.contains(e.relatedTarget)) close(); }};
  },
};
