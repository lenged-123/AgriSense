/* AgriSense 区域本地地图（V1.1 / 模块九 FR-039~FR-045）
   ============================================================
   零依赖的本地矢量地图：不请求任何网络资源，不需要地图 Key，
   也不需要后端起服务就能渲染。用途有两个：

   1. 在线底图不可用时的降级视图（SRS FR-045）；
   2. 单机离线部署场景下的默认视图——课程演示现场断网也能看。

   实现取舍：**重绘式** 而不是 CSS transform 缩放。
   地块与设备数量在几十的量级，每次交互重算几十个点的屏幕坐标，
   代价远低于「文字跟随缩放变形」带来的可读性问题。
   滚动缩放时文字始终是 12px，不会被拉成马赛克。

   API:
     AgriLocalMap.renderToString(data, view) -> svg 字符串（纯函数，可单测）
     AgriLocalMap.mount(host, data, opts)   -> { setData, setFocus, reset, ... }
     AgriLocalMap.computeFit(data, w, h, pad) -> { scale, ... }
*/
(function (root) {
  'use strict';

  var DEG = Math.PI / 180;
  var METERS_PER_DEG_LAT = 111320;

  var C = {
    paper: '#f6f4ef',
    paper2: '#efecE4',
    grid: '#e3dfd3',
    gridStrong: '#d5d0c1',
    ink: '#1b1b18',
    ink2: '#56554e',
    ink3: '#8e8b81',
    ink4: '#b3afa3',
    green: '#2e5b3c',
    greenLine: '#4a7a58',
    greenFill: 'rgba(46,91,60,0.12)',
    greenFillOn: 'rgba(46,91,60,0.24)',
    clay: '#a1502b',
    surface: '#fffefb'
  };

  /* ---------------- 基础工具 ---------------- */

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function num(v) {
    return typeof v === 'number' && isFinite(v) ? v : null;
  }

  function clamp(v, lo, hi) {
    return v < lo ? lo : v > hi ? hi : v;
  }

  function fmtArea(m2) {
    if (!m2) return '';
    return m2 >= 10000 ? (m2 / 10000).toFixed(2) + ' 公顷' : Math.round(m2) + ' m²';
  }

  /* ---------------- 投影 ---------------- */

  /* 以数据外包矩形的中心为原点，做局部等距投影（米）。
     在几十公里的尺度上，与墨卡托的差异远小于一个像素，
     但换来的是「不用带 proj4」——交付包里少一个依赖就少一个失败点。 */
  function makeOrigin(data) {
    var lats = [];
    var lngs = [];
    (data.plots || []).forEach(function (p) {
      (p.boundary || []).forEach(function (pt) {
        if (num(pt[0]) != null && num(pt[1]) != null) {
          lats.push(pt[0]);
          lngs.push(pt[1]);
        }
      });
      if (p.center && num(p.center.lat) != null && num(p.center.lng) != null) {
        lats.push(p.center.lat);
        lngs.push(p.center.lng);
      }
    });
    (data.devices || []).forEach(function (d) {
      if (num(d.lat) != null && num(d.lng) != null) {
        lats.push(d.lat);
        lngs.push(d.lng);
      }
    });
    if (!lats.length) return null;
    return {
      lat0: (Math.min.apply(null, lats) + Math.max.apply(null, lats)) / 2,
      lng0: (Math.min.apply(null, lngs) + Math.max.apply(null, lngs)) / 2
    };
  }

  function project(lat, lng, origin) {
    var cos = Math.cos(origin.lat0 * DEG);
    return {
      x: (lng - origin.lng0) * METERS_PER_DEG_LAT * cos,
      y: (lat - origin.lat0) * METERS_PER_DEG_LAT,
      mx: (lng - origin.lng0) * METERS_PER_DEG_LAT * cos, // 别名，便于阅读
      my: (lat - origin.lat0) * METERS_PER_DEG_LAT
    };
  }

  function boundsMeters(data, origin) {
    var xs = [];
    var ys = [];
    (data.plots || []).forEach(function (p) {
      (p.boundary || []).forEach(function (pt) {
        var q = project(pt[0], pt[1], origin);
        xs.push(q.x);
        ys.push(q.y);
      });
      if (p.center && num(p.center.lat) != null) {
        var c = project(p.center.lat, p.center.lng, origin);
        xs.push(c.x);
        ys.push(c.y);
      }
    });
    (data.devices || []).forEach(function (d) {
      if (num(d.lat) != null) {
        var q = project(d.lat, d.lng, origin);
        xs.push(q.x);
        ys.push(q.y);
      }
    });
    if (!xs.length) return { minX: -50, maxX: 50, minY: -50, maxY: 50, w: 100, h: 100 };
    var minX = Math.min.apply(null, xs);
    var maxX = Math.max.apply(null, xs);
    var minY = Math.min.apply(null, ys);
    var maxY = Math.max.apply(null, ys);
    return {
      minX: minX,
      maxX: maxX,
      minY: minY,
      maxY: maxY,
      w: Math.max(maxX - minX, 1),
      h: Math.max(maxY - minY, 1)
    };
  }

  function computeFit(data, w, h, pad) {
    var origin = makeOrigin(data);
    if (!origin) return { origin: null, scale: 1, fitScale: 1 };
    var b = boundsMeters(data, origin);
    var scale = Math.min((w - pad * 2) / b.w, (h - pad * 2) / b.h);
    if (!isFinite(scale) || scale <= 0) scale = 1;
    return { origin: origin, bounds: b, scale: scale, fitScale: scale };
  }

  /* ---------------- 比例尺与网格 ---------------- */

  var NICE = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000];

  function niceMeters(target) {
    var best = NICE[0];
    for (var i = 0; i < NICE.length; i++) {
      if (NICE[i] <= target) best = NICE[i];
    }
    return best;
  }

  function scaleText(m) {
    return m >= 1000 ? m / 1000 + ' km' : m + ' m';
  }

  /* ---------------- 渲染（纯函数） ---------------- */

  function renderToString(data, view) {
    var w = view && view.w ? view.w : 820;
    var h = view && view.h ? view.h : 520;
    var pad = view && view.pad != null ? view.pad : 56;
    var fit = computeFit(data, w, h, pad);
    var origin = fit.origin;

    var uid = (view && view.uid) || 'lm';

    if (!origin) {
      return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%" viewBox="0 0 ' +
        w + ' ' + h + '" role="img" aria-label="区域本地地图（无数据）">' +
        '<rect width="' + w + '" height="' + h + '" fill="' + C.paper + '"/>' +
        '<text x="' + w / 2 + '" y="' + h / 2 + '" text-anchor="middle" fill="' + C.ink3 +
        '" font-size="13" font-family="sans-serif">当前账号下暂无可定位的地块</text></svg>'
      );
    }

    var scale = view && num(view.scale) ? view.scale : fit.scale;
    var panX = view && num(view.panX) ? view.panX : 0;
    var panY = view && num(view.panY) ? view.panY : 0;

    function sx(xm) {
      return w / 2 + xm * scale + panX;
    }
    function sy(ym) {
      return h / 2 - ym * scale + panY;
    }

    /* --- 背景网格：间距跟着缩放走，避免放大后网格过密 --- */
    var gridStep = niceMeters(72 / scale);
    var gridPx = gridStep * scale;
    var originScreenX = sx(0);
    var originScreenY = sy(0);
    var gridLines = [];
    var i;
    var startI = Math.floor(-originScreenX / gridPx);
    var endI = Math.ceil((w - originScreenX) / gridPx);
    for (i = startI; i <= endI; i++) {
      var gx = originScreenX + i * gridPx;
      gridLines.push('<line x1="' + gx.toFixed(1) + '" y1="0" x2="' + gx.toFixed(1) + '" y2="' + h + '"/>');
    }
    var startJ = Math.floor(-originScreenY / gridPx);
    var endJ = Math.ceil((h - originScreenY) / gridPx);
    for (i = startJ; i <= endJ; i++) {
      var gy = originScreenY + i * gridPx;
      gridLines.push('<line x1="0" y1="' + gy.toFixed(1) + '" x2="' + w + '" y2="' + gy.toFixed(1) + '"/>');
    }

    /* --- 地块 --- */
    var plotSvg = [];
    var labelSvg = [];
    (data.plots || []).forEach(function (p) {
      var focus = view && view.focus === 'p' + p.id;
      var pts = (p.boundary || []).map(function (pt) {
        var q = project(pt[0], pt[1], origin);
        return sx(q.x).toFixed(1) + ',' + sy(q.y).toFixed(1);
      });

      var centerM = null;
      if (p.center && num(p.center.lat) != null) {
        centerM = project(p.center.lat, p.center.lng, origin);
      } else if (p.boundary && p.boundary.length) {
        centerM = project(p.boundary[0][0], p.boundary[0][1], origin);
      }

      if (pts.length >= 3) {
        plotSvg.push(
          '<polygon class="lm-plot' + (focus ? ' is-focus' : '') + '" data-key="p' + p.id + '" ' +
          'points="' + pts.join(' ') + '" ' +
          'fill="' + (focus ? C.greenFillOn : C.greenFill) + '" ' +
          'stroke="' + (focus ? C.ink : C.greenLine) + '" ' +
          'stroke-width="' + (focus ? 2.4 : 1.6) + '" stroke-linejoin="round">' +
          '<title>' + esc(p.name) + (p.area_m2 ? ' · ' + fmtArea(p.area_m2) : '') + '</title></polygon>'
        );
      } else if (centerM) {
        // 只有中心点没有边界：画一个小菱形占位，避免"地块凭空消失"
        var cx = sx(centerM.x);
        var cy = sy(centerM.y);
        plotSvg.push(
          '<g class="lm-plot lm-plot-point" data-key="p' + p.id + '">' +
          '<path d="M' + cx + ' ' + (cy - 7) + 'L' + (cx + 7) + ' ' + cy + 'L' + cx + ' ' + (cy + 7) +
          'L' + (cx - 7) + ' ' + cy + 'Z" fill="none" stroke="' + C.greenLine + '" stroke-width="1.4"/>' +
          '<title>' + esc(p.name) + '</title></g>'
        );
      }

      if (centerM) {
        var tx = sx(centerM.x);
        var ty = sy(centerM.y);
        labelSvg.push(
          '<text class="lm-label' + (focus ? ' is-focus' : '') + '" x="' + tx.toFixed(1) + '" y="' + ty.toFixed(1) + '">' +
          '<tspan x="' + tx.toFixed(1) + '" dy="-2">' + esc(p.name) + '</tspan>' +
          (p.area_m2
            ? '<tspan class="lm-label-sub" x="' + tx.toFixed(1) + '" dy="13">' + esc(fmtArea(p.area_m2)) + '</tspan>'
            : '') +
          '</text>'
        );
      }
    });

    /* --- 设备点位 --- */
    var devSvg = [];
    var showDevLabel = scale > fit.fitScale * 1.25;
    (data.devices || []).forEach(function (d) {
      if (num(d.lat) == null || num(d.lng) == null) return;
      var q = project(d.lat, d.lng, origin);
      var px = sx(q.x);
      var py = sy(q.y);
      var focus = view && view.focus === 'd' + d.id;
      var color = d.status === 'alert' ? C.clay : d.status === 'online' ? C.green : C.ink4;
      var ghost = d.located === false;

      var parts = [];
      parts.push('<g class="lm-dev lm-dev-' + esc(d.status || 'offline') + (focus ? ' is-focus' : '') +
        '" data-key="d' + d.id + '">');
      // 光晕：告警设备带一圈呼吸感的静态外圈，避免动画在低端机上掉帧
      parts.push('<circle class="lm-halo" cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) +
        '" r="11" fill="' + color + '" fill-opacity="' + (d.status === 'alert' ? 0.16 : 0.1) + '"/>');
      parts.push('<circle cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" r="6" fill="' + color +
        '" fill-opacity="' + (ghost ? 0.45 : 1) + '" stroke="' + C.surface + '" stroke-width="2"' +
        (ghost ? ' stroke-dasharray="3 2"' : '') + '/>');
      if (d.off_boundary) {
        // 偏离角标：设备坐标落在绑定地块之外时提示，但不阻断
        parts.push('<circle cx="' + (px + 9).toFixed(1) + '" cy="' + (py - 9).toFixed(1) +
          '" r="5.5" fill="' + C.surface + '" stroke="' + C.clay + '" stroke-width="1.2"/>');
        parts.push('<text x="' + (px + 9).toFixed(1) + '" y="' + (py - 9).toFixed(1) +
          '" text-anchor="middle" dominant-baseline="central" font-size="9" fill="' + C.clay + '">!</text>');
      }
      // 透明热区：小圆点不好点，给一个 16px 的命中范围
      parts.push('<circle cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" r="16" fill="transparent"/>');
      parts.push('<title>' + esc(d.device_id) + ' · ' + esc(d.status === 'alert' ? '告警' : d.status === 'online' ? '在线' : '离线') +
        (d.pending_alerts ? ' · ' + d.pending_alerts + ' 条待处理' : '') + '</title>');
      if (showDevLabel) {
        parts.push('<text class="lm-dev-label" x="' + (px + 12).toFixed(1) + '" y="' + (py + 4).toFixed(1) + '">' +
          esc(d.device_id) + '</text>');
      }
      parts.push('</g>');
      devSvg.push(parts.join(''));
    });

    /* --- 比例尺 --- */
    var barMeters = niceMeters(96 / scale);
    var barPx = barMeters * scale;
    var bx = w - barPx - 24;
    var by = h - 26;
    var scalebar =
      '<g class="lm-scalebar">' +
      '<line x1="' + bx + '" y1="' + by + '" x2="' + (bx + barPx) + '" y2="' + by + '" stroke="' + C.ink2 + '" stroke-width="1"/>' +
      '<line x1="' + bx + '" y1="' + (by - 4) + '" x2="' + bx + '" y2="' + (by + 4) + '" stroke="' + C.ink2 + '" stroke-width="1"/>' +
      '<line x1="' + (bx + barPx) + '" y1="' + (by - 4) + '" x2="' + (bx + barPx) + '" y2="' + (by + 4) + '" stroke="' + C.ink2 + '" stroke-width="1"/>' +
      '<text x="' + (bx + barPx / 2) + '" y="' + (by - 8) + '" text-anchor="middle" font-size="11" fill="' + C.ink3 + '">' +
      scaleText(barMeters) + '</text></g>';

    /* --- 指北针 --- */
    var compass =
      '<g class="lm-compass" transform="translate(' + (w - 42) + ',42)">' +
      '<circle r="18" fill="' + C.surface + '" fill-opacity="0.86" stroke="' + C.grid + '"/>' +
      '<path d="M0,-11 L4.5,6 L0,2.6 L-4.5,6 Z" fill="' + C.ink2 + '"/>' +
      '<text y="-14" text-anchor="middle" font-size="10" fill="' + C.ink3 + '">N</text></g>';

    /* --- 图例 --- */
    var legend =
      '<g class="lm-legend" transform="translate(18,' + (h - 74) + ')">' +
      '<rect x="-6" y="-14" width="96" height="62" rx="2" fill="' + C.surface + '" fill-opacity="0.88" stroke="' + C.grid + '"/>' +
      '<circle cx="2" cy="-2" r="4.5" fill="' + C.green + '"/><text x="14" y="2" font-size="11" fill="' + C.ink2 + '">在线</text>' +
      '<circle cx="2" cy="16" r="4.5" fill="' + C.clay + '"/><text x="14" y="20" font-size="11" fill="' + C.ink2 + '">告警</text>' +
      '<circle cx="2" cy="34" r="4.5" fill="' + C.ink4 + '"/><text x="14" y="38" font-size="11" fill="' + C.ink2 + '">离线 / 位置未知</text>' +
      '</g>';

    return (
      '<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%" viewBox="0 0 ' + w + ' ' + h + '" ' +
      'class="lm-svg" role="img" aria-label="区域本地地图">' +
      '<defs><clipPath id="' + uid + '-clip"><rect width="' + w + '" height="' + h + '"/></clipPath></defs>' +
      '<rect width="' + w + '" height="' + h + '" fill="' + C.paper + '"/>' +
      '<g clip-path="url(#' + uid + '-clip)">' +
      '<g class="lm-grid" stroke="' + C.grid + '" stroke-width="1">' + gridLines.join('') + '</g>' +
      '<g class="lm-plots">' + plotSvg.join('') + '</g>' +
      '<g class="lm-labels">' + labelSvg.join('') + '</g>' +
      '<g class="lm-devs">' + devSvg.join('') + '</g>' +
      '</g>' +
      compass + scalebar + legend +
      '</svg>'
    );
  }

  /* ---------------- 交互挂载 ---------------- */

  function mount(host, data, opts) {
    opts = opts || {};
    var w = function () {
      return Math.max(host.clientWidth || 0, 240);
    };
    var h = function () {
      return Math.max(host.clientHeight || 0, 200);
    };

    var view = { w: w(), h: h(), scale: null, panX: 0, panY: 0, focus: '', pad: 56, uid: 'lm' + Math.random().toString(36).slice(2, 7) };
    var fit = computeFit(data, view.w, view.h, view.pad);
    view.scale = fit.scale;

    var minScale = fit.fitScale * 0.45;
    var maxScale = fit.fitScale * 12;

    var raf = null;
    var dragging = false;
    var moved = 0;
    var lastX = 0;
    var lastY = 0;

    function draw() {
      raf = null;
      if (!host.isConnected) return;
      host.innerHTML = renderToString(data, view);
    }

    function schedule() {
      if (raf) return;
      raf = requestAnimationFrame(draw);
    }

    function resetView() {
      view.w = w();
      view.h = h();
      fit = computeFit(data, view.w, view.h, view.pad);
      view.scale = fit.scale;
      view.panX = 0;
      view.panY = 0;
      minScale = fit.fitScale * 0.45;
      maxScale = fit.fitScale * 12;
      schedule();
    }

    function zoomAt(px, py, factor) {
      var before = view.scale;
      var next = clamp(before * factor, minScale, maxScale);
      if (next === before) return;
      // 保持鼠标下的地理点不动：反解该点的米坐标，再按新比例反推平移
      var mx = (px - view.w / 2 - view.panX) / before;
      var my = -(py - view.h / 2 - view.panY) / before;
      view.scale = next;
      view.panX = px - view.w / 2 - mx * next;
      view.panY = py - view.h / 2 + my * next;
      schedule();
    }

    function onWheel(e) {
      e.preventDefault();
      var rect = host.getBoundingClientRect();
      zoomAt(e.clientX - rect.left, e.clientY - rect.top, e.deltaY < 0 ? 1.16 : 1 / 1.16);
    }

    function onDown(e) {
      if (e.button !== 0) return;
      dragging = true;
      moved = 0;
      lastX = e.clientX;
      lastY = e.clientY;
      host.classList.add('is-dragging');
    }

    function onMove(e) {
      if (!dragging) return;
      var dx = e.clientX - lastX;
      var dy = e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      moved += Math.abs(dx) + Math.abs(dy);
      view.panX += dx;
      view.panY += dy;
      schedule();
    }

    function onUp() {
      if (!dragging) return;
      dragging = false;
      host.classList.remove('is-dragging');
    }

    function onClick(e) {
      // 拖拽后抬手不触发选中，否则平移完会莫名弹出别人的详情
      if (moved > 4) return;
      var el = e.target.closest ? e.target.closest('[data-key]') : null;
      if (!el) return;
      var key = el.getAttribute('data-key');
      if (opts.onSelect) opts.onSelect(key);
    }

    function onDblClick() {
      resetView();
    }

    var ro = null;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(function () {
        if (!host.isConnected) return;
        var nw = w();
        var nh = h();
        if (nw === view.w && nh === view.h) return;
        view.w = nw;
        view.h = nh;
        fit = computeFit(data, view.w, view.h, view.pad);
        minScale = fit.fitScale * 0.45;
        maxScale = fit.fitScale * 12;
        schedule();
      });
      ro.observe(host);
    }

    host.addEventListener('wheel', onWheel, { passive: false });
    host.addEventListener('mousedown', onDown);
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    host.addEventListener('click', onClick);
    host.addEventListener('dblclick', onDblClick);

    draw();

    return {
      setData: function (next) {
        data = next || { plots: [], devices: [] };
        view.focus = '';
        resetView();
      },
      setFocus: function (key) {
        view.focus = key || '';
        schedule();
      },
      focusKey: function (key) {
        // 把指定对象移到视野中心（左侧列表点击时用）
        var target = null;
        if (key && key.charAt(0) === 'p') {
          var pid = Number(key.slice(1));
          (data.plots || []).forEach(function (p) {
            if (p.id === pid && p.center) target = p.center;
          });
        } else if (key && key.charAt(0) === 'd') {
          var did = Number(key.slice(1));
          (data.devices || []).forEach(function (d) {
            if (d.id === did && num(d.lat) != null) target = { lat: d.lat, lng: d.lng };
          });
        }
        if (!target) return;
        var q = project(target.lat, target.lng, fit.origin);
        view.panX = -q.x * view.scale;
        view.panY = q.y * view.scale;
        view.focus = key;
        schedule();
      },
      zoomIn: function () {
        zoomAt(view.w / 2, view.h / 2, 1.25);
      },
      zoomOut: function () {
        zoomAt(view.w / 2, view.h / 2, 1 / 1.25);
      },
      reset: resetView,
      redraw: schedule,
      destroy: function () {
        host.removeEventListener('wheel', onWheel);
        host.removeEventListener('mousedown', onDown);
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
        host.removeEventListener('click', onClick);
        host.removeEventListener('dblclick', onDblClick);
        if (ro) ro.disconnect();
        host.innerHTML = '';
      }
    };
  }

  var api = { renderToString: renderToString, mount: mount, computeFit: computeFit, version: '1.0.0' };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.AgriLocalMap = api;
})(typeof window !== 'undefined' ? window : globalThis);
