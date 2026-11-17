/* AgriSense 前端：Vue 3 全局构建 + 手写 hash 路由，零构建步骤。
   选这种形态而不是 SFC + Vite 的原因：答辩现场不需要 node_modules 和第二个服务进程，
   单文件即可运行，少一个失败点。 */

const { createApp, ref, reactive, computed, onMounted, nextTick } = Vue;

const API = '/api/v1';
const TOKEN_KEY = 'agrisense_token';
let TOKEN = localStorage.getItem(TOKEN_KEY) || '';

/* 会话失效时的回调，由 setup 注册。api() 在模块作用域，拿不到 user / loginError，
   只能通过这个钩子把状态交给组件层处理。 */
let onUnauthorized = null;

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (!(options.body instanceof FormData)) headers['Content-Type'] = 'application/json';
  if (TOKEN) headers['Authorization'] = 'Bearer ' + TOKEN;

  let res;
  try {
    res = await fetch(API + path, { ...options, headers });
  } catch (e) {
    // fetch 本身失败 = 服务没起或网络断了。原始错误是 "Failed to fetch"，
    // 直接抛给用户等于没说，这里翻译成可执行的提示。
    throw new Error('无法连接服务器，请确认后台服务已启动（双击桌面「AgriSense 农作物监测」）');
  }

  // 先把响应体读出来：401 分支也需要后端的 msg，不能等读完再判断
  const body = await res.json().catch(() => ({ code: -1, msg: '响应解析失败' }));

  if (res.status === 401) {
    // 登录接口的 401 是「口令错误」，不能当成「会话失效」——
    // 曾把两者混为一谈，导致用户输错口令时看到"登录已失效"，误以为系统坏了。
    if (path === '/auth/login') {
      throw new Error(body.msg || '用户名或口令错误');
    }
    TOKEN = '';
    localStorage.removeItem(TOKEN_KEY);
    if (onUnauthorized) onUnauthorized();
    throw new Error(body.msg || '登录已失效，请重新登录');
  }

  if (body.code !== 0) throw new Error(body.msg || '请求失败');
  return body.data;
}

/* <img> 无法自定义请求头，图片接口额外支持 ?token= */
function imgUrl(url) {
  if (!url) return '';
  const sep = url.includes('?') ? '&' : '?';
  return url + sep + 'token=' + encodeURIComponent(TOKEN);
}

const W = 560;
const H = 210;
const CH = { left: 44, right: W - 12, top: 12, bottom: H - 24 };

const app = createApp({
  setup() {
    /* ---------- 基础状态 ---------- */
    const hash = ref(location.hash || '#/dashboard');
    const user = ref(null);
    const loading = ref(false);
    const loginError = ref('');
    const toast = ref(null);
    const health = ref({});
    const loginForm = reactive({ username: 'farmer01', password: '123456' });

    const demoAccounts = [
      { u: 'farmer01', n: '农户' },
      { u: 'farmer02', n: '农户' },
      { u: 'agri01', n: '农技员' },
      { u: 'admin', n: '管理员' },
    ];

    const menuBase = [
      { href: '#/guide', label: '功能导览', page: 'guide' },
      { href: '#/dashboard', label: '总览看板', page: 'dashboard' },
      { href: '#/devices', label: '设备与模块', page: 'devices' },
      { href: '#/alerts', label: '告警中心', page: 'alerts' },
      { href: '#/review', label: '识别复核', page: 'review' },
      { href: '#/modules', label: '模块类型', page: 'modules' },
    ];
    // 用户管理只对管理员显示。注意这只是视觉隐藏，真正的权限在服务端校验。
    const menus = computed(() =>
      user.value && user.value.role === 'admin'
        ? [...menuBase, { href: '#/users', label: '用户管理', page: 'users' }]
        : menuBase
    );

    const guides = [
      {
        no: '01',
        title: '登录与角色隔离',
        desc: 'JWT 登录，三种角色的数据范围由服务端强制校验，前端隐藏菜单不构成权限。',
        points: ['用 farmer02 / 123456 重新登录', '看不到「东区一号田」', '直接访问其 ID 返回 403'],
        entry: '退出后换账号登录',
        href: '#/dashboard',
      },
      {
        no: '02',
        title: '实时数据采集',
        desc: '设备按周期上报，接口先落库后识别。模拟采集端正在后台每 10 秒上报一次。',
        points: ['看「今日采集」数字持续增长', '地块卡片时间戳不断刷新', '点右上角刷新可立即同步'],
        entry: '返回看板观察',
        href: '#/dashboard',
      },
      {
        no: '03',
        title: 'AI 图像识别',
        desc: 'YOLO11 独立进程推理，结果异步回写，前端按归一化坐标叠框。',
        points: ['进「东区一号田」详情页', '左侧最新画面带识别框与中文标签', '框坐标 0~1，任意缩放不错位'],
        entry: '进入地块详情',
        href: '#/plot/1',
      },
      {
        no: '04',
        title: '环境曲线',
        desc: '温度/湿度/土壤/光照四指标，按小时聚合，纵轴自动算量程。',
        points: ['切换指标，曲线与纵轴重新计算', '跨度超 31 天自动降为按天', 'raw 粒度最多返回 5000 点'],
        entry: '进入地块详情',
        href: '#/plot/1',
      },
      {
        no: '05',
        title: '硬件模块化与热插拔',
        desc: '设备由 N 个槽位组成，每槽一个带身份芯片的模块，驱动按类型码自动加载。',
        points: ['4 个槽位显示模块名与序列号', '每个模块对应一个 driver_key', '下方是插拔事件流水'],
        entry: '进入设备与模块',
        href: '#/devices',
      },
      {
        no: '06',
        title: '告警闭环',
        desc: '阈值规则 + 连续次数去抖 + 冷却抑制，状态机控制确认与处置。',
        points: ['模拟端每 5 次注入一次越界温度', '待处理 → 已确认 → 已处置', '非法流转被服务端拒绝'],
        entry: '进入告警中心',
        href: '#/alerts',
      },
      {
        no: '07',
        title: '模块类型注册表',
        desc: '类型元数据来自驱动注册表而非数据库——代码里没有驱动，库里登记也用不了。',
        points: ['4 种内置模块及接口类型', '每种模块的指标与量程', '新增模块只需加一个驱动文件'],
        entry: '查看模块类型',
        href: '#/modules',
      },
      {
        no: '08',
        title: '开放接口文档',
        desc: 'FastAPI 自动生成 Swagger，可在线试调全部 20 个接口。',
        points: ['含设备上报、地块查询、告警处置', '可直接在页面发请求', '响应结构与前端完全一致'],
        entry: '打开 /docs',
        href: '/docs',
        external: true,
      },
    ];

    const page = computed(() => {
      const raw = hash.value.replace(/^#\/?/, '');
      return raw.split('/')[0] || 'dashboard';
    });
    const routeId = computed(() => Number(hash.value.split('/')[2] || 0));

    const pageTitle = computed(() => {
      const map = {
        guide: '功能导览',
        dashboard: '总览看板',
        plot: '地块详情',
        devices: '设备与模块',
        alerts: '告警中心',
        review: '识别复核',
        modules: '模块类型注册表',
        users: '用户管理',
      };
      return map[page.value] || 'AgriSense';
    });

    const healthClass = computed(() =>
      health.value.status === 'ok' ? 'ok' : health.value.status ? 'danger' : ''
    );

    /* ---------- 数据 ---------- */
    const ov = reactive({
      stat: {
        plot_count: 0, device_online: 0, device_total: 0,
        pending_alerts: 0, today_readings: 0, today_detections: 0,
      },
      plots: [],
      recent_alerts: [],
    });

    const detail = reactive({
      plot: null,
      devices: [],
      latest_reading: null,
      latest_detection: null,
      alert_summary: { pending: 0, today: 0 },
    });

    const series = ref({ points: [], granularity: 'hour', downsampled: false });
    const mediaList = ref([]);
    const devices = ref([]);
    /* 开发板状态轮询 */
    const POLL_MS = 5000;
    const prevStates = {};        // device_id -> 上一次的连接状态，用于判断"刚刚断开"
    let pollTimer = null;

    /* 动效相关 */
    const scrollPct = ref(0);
    const topbarStuck = ref(false);
    let scrollRaf = null;
    let revealObserver = null;
    const canHover =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(hover: hover) and (pointer: fine)').matches;
    const slots = ref(null);
    const slotEvents = ref([]);
    const alerts = ref([]);
    const alertFilter = ref('pending');
    const moduleTypes = ref([]);

    /* 识别复核 */
    const reviewList = ref([]);
    const reviewDraft = reactive({});

    /* 用户管理 */
    const users = ref([]);
    const allPlots = ref([]);
    const userKeyword = ref('');
    const showCreateUser = ref(false);
    const creating = ref(false);
    const createError = ref('');
    const createOk = ref('');
    const newUser = reactive({
      username: '', password: '', display_name: '', role: 'farmer', plot_id: null,
    });

    const alertFilters = [
      { key: 'pending', label: '待处理' },
      { key: 'acked', label: '已确认' },
      { key: 'resolved', label: '已处置' },
      { key: 'dismissed', label: '误报关闭' },
      { key: '', label: '全部' },
    ];

    /* ---------- 工具 ---------- */
    function showToast(msg, type = 'ok') {
      toast.value = { msg, type };
      setTimeout(() => (toast.value = null), 2600);
    }
    function go(href) {
      location.hash = href;
    }
    function fmt(v) {
      return v === null || v === undefined ? '—' : Number(v).toFixed(1);
    }
    function shortTime(s) {
      return s ? s.replace('T', ' ').slice(5, 16) : '—';
    }
    function roleCn(role) {
      return { farmer: '农户', agronomist: '农技员', admin: '管理员' }[role] || role;
    }
    function statusCn(s) {
      return {
        pending: '识别中', done: '已完成', failed: '失败', reviewed: '已复核',
        acked: '已确认', resolved: '已处置', dismissed: '误报关闭',
        ok: '正常', empty: '空槽', error: '故障', unknown: '未识别',
      }[s] || s;
    }
    function bboxStyle(b) {
      return {
        left: b.x * 100 + '%',
        top: b.y * 100 + '%',
        width: b.w * 100 + '%',
        height: b.h * 100 + '%',
      };
    }
    function fillAccount(u) {
      loginForm.username = u;
      loginForm.password = '123456';
    }

    /* ---------- 图表 ---------- */
    const metricOptions = [
      { key: 'temp', label: '温度', unit: '℃', color: '#e0a02a' },
      { key: 'humidity', label: '湿度', unit: '%RH', color: '#4a9fe0' },
      { key: 'soil_moisture', label: '土壤', unit: '%', color: '#35c07a' },
      { key: 'light', label: '光照', unit: 'lux', color: '#b07de0' },
    ];
    const chartMetric = ref('temp');
    const currentMetric = computed(
      () => metricOptions.find((m) => m.key === chartMetric.value) || metricOptions[0]
    );
    const metricColor = computed(() => currentMetric.value.color);

    const yRange = computed(() => {
      const values = series.value.points
        .map((p) => p[chartMetric.value])
        .filter((v) => v !== null && v !== undefined);
      if (!values.length) return [0, 1];
      let lo = Math.min(...values);
      let hi = Math.max(...values);
      if (hi - lo < 1e-6) {
        lo -= 1;
        hi += 1;
      }
      const pad = (hi - lo) * 0.12;
      return [lo - pad, hi + pad];
    });

    function px(i) {
      const n = series.value.points.length;
      if (n <= 1) return (CH.left + CH.right) / 2;
      return CH.left + ((CH.right - CH.left) * i) / (n - 1);
    }
    function py(v) {
      const [lo, hi] = yRange.value;
      if (v === null || v === undefined) return CH.bottom;
      return CH.bottom - ((v - lo) / (hi - lo)) * (CH.bottom - CH.top);
    }

    const gridLines = computed(() => {
      const [lo, hi] = yRange.value;
      return [0, 0.25, 0.5, 0.75, 1].map((t) => ({
        y: CH.bottom - t * (CH.bottom - CH.top),
        label: (lo + (hi - lo) * t).toFixed(1),
      }));
    });

    const polyline = computed(() =>
      series.value.points
        .map((p, i) => `${px(i).toFixed(1)},${py(p[chartMetric.value]).toFixed(1)}`)
        .join(' ')
    );

    function switchMetric(key) {
      chartMetric.value = key;
    }

    /* ---------- 加载逻辑 ---------- */
    async function loadHealth() {
      try {
        health.value = await api('/healthz');
      } catch (e) {
        health.value = { status: 'down' };
      }
    }

    async function loadOverview() {
      Object.assign(ov, await api('/dashboard/overview'));
    }

    async function loadPlot(id) {
      if (!id) return;
      const data = await api('/plots/' + id);
      Object.assign(detail, data);
      // 曲线：默认取最近 48 小时
      const to = new Date();
      const from = new Date(to.getTime() - 48 * 3600 * 1000);
      const qs = new URLSearchParams({
        from: from.toISOString(),
        to: to.toISOString(),
        granularity: 'hour',
      });
      const ts = await api(`/plots/${id}/timeseries?${qs}`);
      series.value = ts;
      const m = await api(`/plots/${id}/media?page=1&page_size=12`);
      mediaList.value = m.items;
    }

    async function loadDevices() {
      const data = await api('/devices');
      const items = data.items;

      // 断连提示：只在"从在线变离线"时弹一次，避免每 5 秒刷屏
      for (const d of items) {
        const state = (d.health && d.health.state) || 'unknown';
        const prev = prevStates[d.device_id];
        if (prev === 'online' && state !== 'online') {
          showToast(`${d.device_id} 已断开连接`, 'error');
          pulseCard(d.device_id, true);
        } else if (prev && prev !== 'online' && state === 'online') {
          showToast(`${d.device_id} 已恢复连接`);
          pulseCard(d.device_id, false);
        }
        prevStates[d.device_id] = state;
      }

      devices.value = items;
      if (items.length && !slots.value) {
        await loadSlots(items[0].device_id);
      }
    }

    /* ---------- 开发板状态展示 ---------- */

    function stateOf(d) {
      return (d.health && d.health.state) || 'unknown';
    }
    function stateCn(d) {
      return (d.health && d.health.state_cn) || '未知';
    }
    function num(value, digits) {
      if (value === null || value === undefined) return '—';
      return Number(value).toFixed(digits);
    }
    function uptimeText(seconds) {
      if (seconds === null || seconds === undefined) return '—';
      const d = Math.floor(seconds / 86400);
      const h = Math.floor((seconds % 86400) / 3600);
      const m = Math.floor((seconds % 3600) / 60);
      if (d > 0) return `${d} 天 ${h} 时`;
      if (h > 0) return `${h} 时 ${m} 分`;
      return `${m} 分`;
    }
    function seenText(d) {
      const h = d.health;
      if (!h) return '无心跳记录';
      if (h.seconds_since_seen === null || h.seconds_since_seen === undefined) {
        return '从未上报';
      }
      if (!h.connected) {
        return `已离线 ${uptimeText(h.seconds_since_seen)}`;
      }
      return `${h.seconds_since_seen} 秒前心跳`;
    }

    /* 只在设备页轮询，切走就停，避免无谓请求 */
    function startPolling() {
      stopPolling();
      pollTimer = setInterval(() => {
        if (page.value === 'devices' && user.value) {
          loadDevices().catch(() => {});
        }
      }, POLL_MS);
    }
    function stopPolling() {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    }

    /* ---------- 动效 ---------- */

    function initReveal() {
      if (revealObserver) revealObserver.disconnect();
      // 系统开了"减弱动效"就完全不做，元素保持原样
      if (
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches
      ) {
        return;
      }

      revealObserver = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            entry.target.classList.add('is-in');
            revealObserver.unobserve(entry.target);   // 只播一次，不再观察
          });
        },
        { rootMargin: '0px 0px -6% 0px', threshold: 0.05 }
      );

      nextTick(() => {
        const nodes = document.querySelectorAll(
          '.content > section .panel, .content > section .plot-card, ' +
          '.content > section .guide-card, .content > section .board-card, ' +
          '.content > section .alert-item, .content > section .module-card, ' +
          '.content > section .review-item'
        );
        nodes.forEach((el, index) => {
          if (el.classList.contains('is-in')) return;
          el.classList.add('reveal');
          // 错峰最多 320ms，再长用户会觉得页面在卡
          el.style.setProperty('--d', Math.min(index * 40, 320) + 'ms');
          revealObserver.observe(el);
        });

        // 兜底：1.2 秒后把"已在视口内但没被标记"的元素强制显示。
        // 万一 IntersectionObserver 因某些原因没回调，内容不能永久隐形。
        setTimeout(() => {
          document.querySelectorAll('.reveal:not(.is-in)').forEach((el) => {
            const rect = el.getBoundingClientRect();
            if (rect.top < window.innerHeight && rect.bottom > 0) {
              el.classList.add('is-in');
            }
          });
        }, 1200);
      });
    }

    function handleScroll() {
      if (scrollRaf) return;
      scrollRaf = requestAnimationFrame(() => {
        scrollRaf = null;
        const doc = document.documentElement;
        const max = doc.scrollHeight - window.innerHeight;
        scrollPct.value = max > 8 ? Math.min(100, (window.scrollY / max) * 100) : 0;
        topbarStuck.value = window.scrollY > 6;
      });
    }

    function handlePointerMove(event) {
      if (user.value || !canHover) return;
      const x = ((event.clientX / window.innerWidth) - 0.5) * 12;
      const y = ((event.clientY / window.innerHeight) - 0.5) * 12;
      const root = document.documentElement;
      root.style.setProperty('--par-x', x.toFixed(2) + 'px');
      root.style.setProperty('--par-y', y.toFixed(2) + 'px');
    }

    function pulseCard(deviceId, offline) {
      nextTick(() => {
        const el = document.querySelector(`[data-device="${deviceId}"]`);
        if (!el) return;
        el.classList.remove('pulse', 'is-offline');
        void el.offsetWidth;              // 强制重排，让动画能重播
        if (offline) el.classList.add('is-offline');
        el.classList.add('pulse');
        setTimeout(() => el.classList.remove('pulse', 'is-offline'), 700);
      });
    }

    async function loadSlots(deviceId) {
      try {
        slots.value = await api(`/devices/${deviceId}/slots`);
        const ev = await api(`/devices/${deviceId}/slot-events?page=1&page_size=8`);
        slotEvents.value = ev.items;
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    async function loadAlerts() {
      const qs = new URLSearchParams({ page: 1, page_size: 50 });
      if (alertFilter.value) qs.set('status', alertFilter.value);
      const data = await api('/alerts?' + qs);
      alerts.value = data.items;
    }

    function setAlertFilter(key) {
      alertFilter.value = key;
      loadAlerts().catch((e) => showToast(e.message, 'error'));
    }

    async function loadModuleTypes() {
      const data = await api('/module-types');
      moduleTypes.value = data.items;
    }

    /* ---------- 识别复核 ---------- */

    async function loadReview() {
      const data = await api('/detections?need_review=1&page_size=50');
      reviewList.value = data.items;
    }

    async function submitReview(item) {
      const label = (reviewDraft[item.media_id] || '').trim();
      if (!label) {
        showToast('请先填入正确类别', 'error');
        return;
      }
      try {
        await api(`/detections/${item.media_id}`, {
          method: 'PATCH',
          body: JSON.stringify({ reviewed_label: label }),
        });
        showToast('已复核，原始判定保留在库中');
        delete reviewDraft[item.media_id];
        await loadReview();
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    /* ---------- 用户管理 ---------- */

    async function loadUsers() {
      const qs = new URLSearchParams();
      if (userKeyword.value.trim()) qs.set('keyword', userKeyword.value.trim());
      const data = await api('/users?' + qs);
      users.value = data.items;
    }

    async function loadAllPlots() {
      const data = await api('/plots?page=1&page_size=100');
      allPlots.value = data.items;
    }

    function toggleCreateForm() {
      showCreateUser.value = !showCreateUser.value;
      createError.value = '';
      createOk.value = '';
    }

    async function createUser() {
      creating.value = true;
      createError.value = '';
      createOk.value = '';
      try {
        const body = {
          username: newUser.username,
          password: newUser.password,
          display_name: newUser.display_name || null,
          role: newUser.role,
        };
        if (newUser.role === 'farmer' && newUser.plot_id) body.plot_id = newUser.plot_id;

        const data = await api('/users', {
          method: 'POST',
          body: JSON.stringify(body),
        });
        createOk.value = data.transferred_from
          ? `已创建，地块已从「${data.transferred_from}」转给该账号`
          : '已创建';
        Object.assign(newUser, {
          username: '', password: '', display_name: '', plot_id: null,
        });
        await Promise.all([loadUsers(), loadAllPlots()]);
        setTimeout(() => (createOk.value = ''), 5000);
      } catch (e) {
        createError.value = e.message;
      } finally {
        creating.value = false;
      }
    }

    async function toggleUser(u) {
      try {
        await api(`/users/${u.id}`, {
          method: 'PATCH',
          body: JSON.stringify({ status: u.is_active ? 0 : 1 }),
        });
        showToast(u.is_active ? `已停用 ${u.username}` : `已启用 ${u.username}`);
        await loadUsers();
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    async function changeRole(u, role) {
      if (role === u.role) return;
      try {
        await api(`/users/${u.id}`, {
          method: 'PATCH',
          body: JSON.stringify({ role }),
        });
        showToast(`${u.username} 角色已更新`);
        await loadUsers();
      } catch (e) {
        showToast(e.message, 'error');
        await loadUsers(); // 失败时回滚下拉显示
      }
    }

    async function resetPassword(u) {
      const pwd = window.prompt(`为 ${u.username} 设置新口令（至少 6 位）`);
      if (!pwd) return;
      try {
        await api(`/users/${u.id}/reset-password`, {
          method: 'POST',
          body: JSON.stringify({ new_password: pwd }),
        });
        showToast(`${u.username} 口令已重置`);
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    async function loadRoute() {
      if (!user.value) return;
      stopPolling();
      loading.value = true;
      try {
        if (page.value === 'guide') await loadOverview();
        else if (page.value === 'dashboard') await loadOverview();
        else if (page.value === 'plot') await loadPlot(routeId.value);
        else if (page.value === 'devices') {
          await loadDevices();
          startPolling();
        }
        else if (page.value === 'alerts') await loadAlerts();
        else if (page.value === 'modules') await loadModuleTypes();
        else if (page.value === 'review') await loadReview();
        else if (page.value === 'users') {
          await Promise.all([loadUsers(), loadAllPlots()]);
        }
      } catch (e) {
        showToast(e.message, 'error');
      } finally {
        loading.value = false;
        initReveal();
      }
    }

    function openGuide(g) {
      if (g.external) {
        window.open(g.href, '_blank');
      } else {
        go(g.href);
      }
    }

    async function refresh() {
      await loadHealth();
      await loadRoute();
      showToast('已刷新');
    }

    async function doLogin() {
      loading.value = true;
      loginError.value = '';
      try {
        const data = await api('/auth/login', {
          method: 'POST',
          body: JSON.stringify(loginForm),
        });
        TOKEN = data.token;
        localStorage.setItem(TOKEN_KEY, TOKEN);
        user.value = data.user;

        // 直接落定路由，不用 location.hash = ...（那会再触发一次 hashchange，
        // 与下面的 loadRoute 并发跑两遍请求）
        if (!location.hash || location.hash === '#') {
          history.replaceState(null, '', '#/dashboard');
        }
        hash.value = location.hash || '#/dashboard';

        await loadRoute();
      } catch (e) {
        loginError.value = e.message;
      } finally {
        loading.value = false;
      }
    }

    function logout() {
      TOKEN = '';
      localStorage.removeItem(TOKEN_KEY);
      stopPolling();
      user.value = null;

      // 必须一并清干净，否则换账号登录时会先闪出上一个账号的数据
      loginError.value = '';
      loading.value = false;
      Object.assign(ov, {
        stat: {
          plot_count: 0, device_online: 0, device_total: 0,
          pending_alerts: 0, today_readings: 0, today_detections: 0,
        },
        plots: [],
        recent_alerts: [],
      });
      detail.plot = null;
      detail.devices = [];
      detail.latest_reading = null;
      detail.latest_detection = null;
      detail.alert_summary = { pending: 0, today: 0 };
      series.value = { points: [], granularity: 'hour', downsampled: false };
      mediaList.value = [];
      devices.value = [];
      slots.value = null;
      slotEvents.value = [];
      alerts.value = [];
      users.value = [];
      reviewList.value = [];
      moduleTypes.value = [];

      // replaceState 移掉 hash：既不在地址栏留一个孤零零的 '#'，
      // 也不触发多余的 hashchange
      history.replaceState(null, '', location.pathname);
      hash.value = '';
    }

    function resetLocal() {
      localStorage.removeItem(TOKEN_KEY);
      TOKEN = '';
      location.href = location.pathname;
    }

    async function changePassword() {
      const oldPwd = window.prompt('请输入当前口令');
      if (!oldPwd) return;
      const newPwd = window.prompt('请输入新口令（至少 6 位，不能与原口令相同）');
      if (!newPwd) return;
      try {
        await api('/auth/change-password', {
          method: 'POST',
          body: JSON.stringify({ old_password: oldPwd, new_password: newPwd }),
        });
        showToast('口令已修改，下次登录请使用新口令');
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    async function handleAlert(id, status) {
      const note = status === 'resolved' ? '已在告警中心标记处置' : null;
      try {
        await api(`/alerts/${id}`, {
          method: 'PATCH',
          body: JSON.stringify({ status, handle_note: note }),
        });
        showToast('告警状态已更新');
        await loadAlerts();
        if (page.value === 'dashboard') await loadOverview();
      } catch (e) {
        showToast(e.message, 'error');
      }
    }

    onMounted(async () => {
      // 注册会话失效钩子：任何接口返回 401 时，由组件层负责退回登录页
      onUnauthorized = () => {
        user.value = null;
        loading.value = false;
        loginError.value = '登录已失效，请重新登录';
        history.replaceState(null, '', location.pathname);
        hash.value = '';
      };

      await loadHealth();
      if (TOKEN) {
        try {
          user.value = await api('/auth/me');
          await loadRoute();
        } catch (e) {
          user.value = null;
          TOKEN = '';
          localStorage.removeItem(TOKEN_KEY);
        }
      }
      window.addEventListener('hashchange', () => {
        hash.value = location.hash;
        loadRoute();
      });

      window.addEventListener('scroll', handleScroll, { passive: true });
      window.addEventListener('mousemove', handlePointerMove, { passive: true });
      handleScroll();
    });

    return {
      // 状态
      user, loading, loginError, toast, health, loginForm, demoAccounts, menus,
      page, pageTitle, healthClass, ov, detail, series, mediaList, devices,
      slots, slotEvents, alerts, alertFilter, alertFilters, moduleTypes, guides,
      reviewList, reviewDraft, submitReview,
      users, allPlots, userKeyword, showCreateUser, creating, createError, createOk, newUser,
      // 图表
      W, H, metricOptions, chartMetric, currentMetric, metricColor,
      gridLines, polyline, px, py, switchMetric,
      // 方法
      go, fmt, shortTime, roleCn, statusCn, bboxStyle, imgUrl, fillAccount,
      doLogin, logout, refresh, loadSlots, setAlertFilter, handleAlert, openGuide,
      loadUsers, toggleCreateForm, createUser, toggleUser, changeRole, resetPassword,
      changePassword, resetLocal,
      stateOf, stateCn, num, uptimeText, seenText, scrollPct, topbarStuck,
    };
  },
});

app.mount('#app');
