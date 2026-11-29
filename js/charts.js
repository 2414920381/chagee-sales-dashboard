/* Local charts, source-backed filters and exports. No external runtime services. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const snapshotMode = document.querySelector('meta[name="dashboard-runtime"]').content === "snapshot";
  const state = { selected: {}, data: null, mapMetric: "stores", trendMetric: "revenue", query: "", page: 1, pageSize: 8, mapReady: false, request: null, checking: false, recordScope: "selected" };
  const SYNC_INTERVAL = 3000;
  const charts = new Map();
  const colors = { wine: "#803b48", rose: "#bd7b81", green: "#658676", text: "#36312e", muted: "#9b9690", line: "#eeeae4" };
  let snapshotRequest;
  const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
  const moneyKeys = new Set(["revenue", "gmv", "net_profit"]);
  const metricNames = { revenue: "营业收入", gmv: "终端销售额 GMV", net_profit: "净利润", stores: "期末门店数", avg_gmv: "单店月均 GMV" };
  const provinceGroups = {
    "西南地区": ["云南省", "广西壮族自治区", "贵州省", "四川省", "重庆市"],
    "华东地区": ["浙江省", "安徽省", "江苏省", "江西省", "上海市"],
    "中部地区": ["山东省", "山西省", "河南省", "陕西省", "湖北省", "湖南省"],
    "华南地区": ["广东省", "海南省", "福建省"],
    "中国其他地区": ["北京市", "天津市", "河北省", "内蒙古自治区", "辽宁省", "吉林省", "黑龙江省", "西藏自治区", "甘肃省", "青海省", "宁夏回族自治区", "新疆维吾尔自治区", "香港特别行政区"],
  };
  const provinceRegion = Object.fromEntries(Object.entries(provinceGroups).flatMap(([region, provinces]) => provinces.map((province) => [province, region])));
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const exists = (value) => value !== null && value !== undefined && Number.isFinite(Number(value));
  const format = (value) => exists(value) ? number.format(Number(value)) : "未披露";
  const formatMoney = (value) => exists(value) ? (Number(value) / 1e8).toFixed(2) : "—";
  const safeURL = (value) => { try { const url = new URL(value); return ["https:", "http:"].includes(url.protocol) ? url.href : null; } catch { return null; } };
  const chart = (id) => {
    if (!charts.has(id)) {
      const node = $(id);
      charts.set(id, echarts.init(node, null, { renderer: "canvas" }));
      new ResizeObserver(() => requestAnimationFrame(() => charts.get(id)?.resize())).observe(node);
    }
    return charts.get(id);
  };
  const emptyChart = (id, message) => {
    const instance = chart(id);
    instance.clear();
    instance.setOption({ graphic: [{ type: "text", left: "center", top: "middle", style: { text: message, fill: colors.muted, font: '13px "PingFang SC", sans-serif', lineHeight: 24, textAlign: "center" } }] });
  };
  function showToast(message) { const node = $("toast"); node.textContent = message; node.hidden = false; clearTimeout(showToast.timer); showToast.timer = setTimeout(() => { node.hidden = true; }, 3200); }
  function fillSelect(id, options, selected) {
    const node = $(id);
    node.replaceChildren(...options.map((option) => new Option(option.label, option.value)));
    node.value = selected;
    node.disabled = false;
  }
  async function loadSnapshot(selection) {
    snapshotRequest ??= fetch("assets/disclosures.json").then(async (response) => {
      if (!response.ok) throw new Error("披露数据快照无法读取");
      const snapshot = await response.json();
      snapshot.recordById = new Map(snapshot.records.map((row) => [row.id, row]));
      return snapshot;
    }).catch((error) => { snapshotRequest = null; throw error; });
    const snapshot = await snapshotRequest;
    const selected = { ...snapshot.filters.selected, ...selection };
    const view = snapshot.views[[selected.period, selected.region, selected.mode].join("|")];
    if (!view) throw new Error("当前筛选范围不可用");
    const all = selected.record_scope === "all";
    const records = all ? snapshot.records : view.record_ids.map((id) => snapshot.recordById.get(id));
    return {
      ...view,
      notes: snapshot.notes,
      filters: { ...snapshot.filters, selected: { period: selected.period, region: selected.region, mode: selected.mode } },
      records,
      meta: { ...view.meta, record_scope: all ? "all" : "selected", records_count: records.length, data_version: snapshot.version, published_at: snapshot.published_at },
    };
  }
  function syncStatus(error = null) {
    $("connection-label").textContent = error ? "数据读取异常" : snapshotMode ? "GitHub Pages 演示" : "自动同步已开启";
    const node = $("connection-label").closest(".connection");
    node.dataset.status = error ? "error" : "ready";
    node.title = error || (snapshotMode ? "发布时生成的只读数据快照" : "每 3 秒检查 CSV 变化，保存后自动更新数据与图表");
  }
  async function loadDashboard({ background = false } = {}) {
    state.request?.abort();
    const request = new AbortController(); state.request = request;
    $("dashboard-content").setAttribute("aria-busy", "true");
    $("export-button").disabled = true;
    $("load-error").hidden = true;
    try {
      const selection = { ...state.selected, record_scope: state.recordScope };
      let data;
      if (snapshotMode) data = await loadSnapshot(selection);
      // CSV 删除了所选期间或地区时，让后端重新选择一个有效范围。
      for (let attempt = 0; !snapshotMode && attempt < 4; attempt += 1) {
        const response = await fetch(`api/dashboard?${new URLSearchParams(selection)}`, { signal: request.signal, cache: "no-store" });
        data = await response.json();
        if (response.ok) break;
        if (data.error?.code === "invalid_filter" && Object.hasOwn(selection, data.error.field)) {
          delete selection[data.error.field];
          if (attempt < 3) continue;
        }
        throw new Error(data.error?.message || data.error || "数据接口暂不可用");
      }
      if (state.request !== request) return false;
      state.data = data;
      state.selected = { ...data.filters.selected };
      state.recordScope = data.meta.record_scope || "selected";
      $("record-scope").value = state.recordScope;
      if (!background) state.page = 1;
      fillSelect("period-filter", data.filters.periods, state.selected.period);
      fillSelect("region-filter", data.filters.regions, state.selected.region);
      fillSelect("mode-filter", data.filters.modes.map((x) => ({ ...x, label: x.value === "全部" ? "全部模式" : `${x.label}模式` })), state.selected.mode);
      $("period-caption").textContent = `${data.meta.selected_period_label} · ${state.selected.region}`;
      syncStatus();
      const storage = { mysql: "MySQL", sqlite: "SQLite" }[data.meta.storage];
      $("source-count").textContent = `${number.format(data.meta.row_count)} 条记录 · ${snapshotMode ? data.meta.published_at : (storage || "CSV")}`;
      renderDashboard();
      return true;
    } catch (error) {
      if (error.name === "AbortError") return;
      const message = String(error.message).replace(/[。.!！]+$/, "");
      $("load-error").textContent = snapshotMode ? `数据加载失败：${message}。请刷新后重试。` : `数据同步失败：${message}。${state.data ? "页面保留上次有效数据，修正 CSV 后会自动重试。" : "请确认 Flask 服务、数据库和 CSV 文件可用。"}`;
      $("load-error").hidden = false;
      syncStatus(error.message);
      if (state.data) { state.selected = { ...state.data.filters.selected }; state.recordScope = state.data.meta.record_scope || "selected"; $("record-scope").value = state.recordScope; ["period", "region", "mode"].forEach((key) => { $(`${key}-filter`).value = state.selected[key]; }); }
      return false;
    } finally {
      if (state.request === request) { $("dashboard-content").setAttribute("aria-busy", "false"); $("export-button").disabled = !state.data; }
    }
  }
  async function checkForUpdates() {
    if (document.hidden || state.checking || $("dashboard-content").getAttribute("aria-busy") === "true") return;
    state.checking = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch("api/data-version", { cache: "no-store", signal: controller.signal });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error?.message || "无法同步 CSV");
      if (!state.data || result.version !== state.data.meta.data_version) {
        const hadData = Boolean(state.data);
        if (await loadDashboard({ background: true }) && hadData) showToast("CSV 数据已同步，已按当前筛选更新页面");
      } else {
        syncStatus();
        $("load-error").hidden = true;
      }
    } catch (error) {
      const message = String(error.name === "AbortError" ? "数据检查超时，请确认后端服务仍在运行" : error.message).replace(/[。.!！]+$/, "");
      syncStatus(message);
      $("load-error").textContent = `数据同步失败：${message}。页面保留上次有效数据，系统会自动重试。`;
      $("load-error").hidden = false;
    } finally {
      clearTimeout(timeout);
      state.checking = false;
    }
  }
  function renderDashboard() { renderKPIs(); renderMap(); renderTrend(); renderRanking(); renderComposition(); renderRecords(); renderSources(); }
  function changeMarkup(metric) {
    if (!exists(metric?.yoy)) return '<span class="metric-change neutral">暂无可比同比</span>';
    const value = Number(metric.yoy), style = value > 0 ? "positive" : value < 0 ? "negative" : "neutral";
    return `<span class="metric-change ${style}">${value > 0 ? "↗ +" : value < 0 ? "↘ " : ""}${value.toFixed(1)}%</span><span>较上年同期</span>`;
  }
  function renderKPIs() {
    for (const key of ["revenue", "gmv", "stores", "volume"]) {
      const node = document.querySelector(`[data-kpi="${key}"]`), metric = state.data.summary[key];
      const present = exists(metric?.value);
      node.querySelector(".kpi-main strong").textContent = present ? (moneyKeys.has(key) ? formatMoney(metric.value) : format(metric.value)) : "未披露";
      node.querySelector(".kpi-main strong").classList.toggle("missing-value", !present);
      node.title = metric?.note || "";
      if (key === "revenue") node.querySelector(".kpi-label").firstChild.nodeValue = `${metric?.label || "营业收入"} `;
      if (key === "volume") { node.querySelector(".kpi-foot").innerHTML = present ? changeMarkup(metric) : "<span>当前范围未披露全品牌杯量</span>"; node.querySelector(".missing-decoration").hidden = present; continue; }
      node.querySelector(".kpi-foot").innerHTML = present ? changeMarkup(metric) : '<span class="metric-change neutral">当前范围暂无披露</span>';
      const points = state.data.trend.points.map((p) => p[key]);
      const instance = chart(`spark-${key}`);
      instance.clear();
      instance.setOption({ animation: false, grid: { top: 4, right: 0, bottom: 0, left: 0 }, xAxis: { type: "category", show: false, data: state.data.trend.points.map((p) => p.period) }, yAxis: { type: "value", show: false, scale: true }, series: [{ type: "line", data: points, showSymbol: false, connectNulls: false, smooth: 0.25, lineStyle: { width: 1.8, color: key === "revenue" ? "#d8a5a4" : colors.rose }, areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: key === "revenue" ? "#ffffff16" : "#bd7b8129" }, { offset: 1, color: "#ffffff00" }]) } }] });
    }
  }
  function renderTrend() {
    const key = state.trendMetric, metric = state.data.summary[key], points = state.data.trend.points;
    const displayName = metric?.label || metricNames[key];
    document.querySelector('#trend-metrics [data-metric="revenue"]').textContent = state.data.summary.revenue.label;
    $("trend-scope").textContent = `${state.selected.region} · ${state.selected.mode === "全部" ? "全部模式" : state.selected.mode} · ${state.data.trend.period_type}`;
    $("trend-value").textContent = formatMoney(metric?.value);
    $("trend-comparison").innerHTML = changeMarkup(metric);
    $("trend-note").textContent = "同期间类型比较；曲线缺口表示未披露。";
    if (!points.some((point) => exists(point[key]))) { emptyChart("trend-chart", "当前筛选暂无该指标披露\n可尝试选择全球或其他经营模式"); return; }
    const values = points.map((point) => exists(point[key]) ? Number(point[key]) / 1e8 : null);
    const min = Math.min(0, ...values.filter((x) => x !== null));
    const instance = chart("trend-chart"); instance.clear();
    instance.setOption({ animationDuration: 450, textStyle: { fontFamily: '"PingFang SC", "Microsoft YaHei", sans-serif' }, grid: { left: 48, right: 15, top: 28, bottom: 34 }, tooltip: { trigger: "axis", confine: true, backgroundColor: "#fffefb", borderColor: colors.line, padding: [12, 16], formatter: (params) => { const item = params[0]; return `${esc(points[item.dataIndex].label)}<br/><span style="color:${colors.wine}">${esc(displayName)}：${exists(item.value) ? Number(item.value).toFixed(3) + " 亿元" : "未披露"}</span>`; } }, xAxis: { type: "category", boundaryGap: false, data: points.map((p) => p.label.replace("年第", " Q").replace("季度", "").replace("年", "")), axisLine: { lineStyle: { color: colors.line } }, axisTick: { show: false }, axisLabel: { color: colors.muted, fontSize: 10, hideOverlap: true } }, yAxis: { type: "value", min: min < 0 ? (min * 1.1) : 0, name: "亿元", nameTextStyle: { color: colors.muted, fontSize: 10, padding: [0, 16, 0, 0] }, splitNumber: 3, axisLabel: { color: colors.muted, fontSize: 10 }, splitLine: { lineStyle: { color: colors.line, type: "dashed" } } }, series: [{ type: "line", name: displayName, data: values, smooth: 0.2, connectNulls: false, symbol: "circle", symbolSize: 5, itemStyle: { color: colors.wine, borderColor: "#fff", borderWidth: 1.5 }, lineStyle: { width: 2.5 }, areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: "#803b4826" }, { offset: 1, color: "#803b4800" }]) } }] });
  }
  function renderMap() {
    if (!state.mapReady || !state.data) return;
    const key = state.mapMetric, rows = state.data.regions, regional = Object.fromEntries(rows.map((r) => [r.region, r]));
    const available = rows.filter((r) => exists(r[key]));
    const unit = key === "stores" ? "家" : "元/店/月";
    $("map-period-label").textContent = `${state.data.meta.selected_period_label} · ${state.selected.mode === "全部" ? "全部模式" : state.selected.mode} · 中国地区比较`;
    $("map-empty").hidden = available.length > 0;
    $("map-empty").querySelector("span").textContent = state.selected.mode === "全部" ? "可切换到其他已披露地区明细的期间" : "本模式未披露地区明细，可切换为全部模式";
    const max = Math.max(1, ...available.map((r) => Number(r[key])));
    const mapData = Object.entries(provinceRegion).map(([province, region]) => ({ name: province, value: regional[region]?.[key] ?? null, region, itemStyle: { opacity: provinceGroups[state.selected.region] && state.selected.region !== region ? 0.42 : 1 }, emphasis: { itemStyle: { areaColor: "#bb7d7e", borderColor: colors.wine, borderWidth: 1.6 } } }));
    const instance = chart("china-map"); instance.clear();
    instance.setOption({ animationDuration: 350, tooltip: { trigger: "item", confine: true, backgroundColor: "#fffefb", borderColor: colors.line, formatter: (p) => { const region = provinceRegion[p.name], value = regional[region]?.[key]; return `<strong>${esc(p.name)}</strong><br/>${region ? `${esc(region)} · ${esc(metricNames[key])}<br/><b>${format(value)}</b> ${unit}<br/><span style="color:#999">区域披露值，非本省数据</span>` : "本数据集无经营指标披露"}`; } }, visualMap: { show: available.length > 0, type: "continuous", min: 0, max, text: [key === "stores" ? "门店较多" : "GMV 较高", "较低"], orient: "horizontal", left: 22, bottom: 8, itemWidth: 8, itemHeight: 90, textStyle: { fontSize: 10, color: colors.muted }, calculable: false, seriesIndex: 0, inRange: { color: ["#f4e7df", "#d8b1a7", "#b57379", "#71313f"] }, outOfRange: { color: "#eeeae4" } }, series: [{ type: "map", map: "china", name: metricNames[key], roam: true, scaleLimit: { min: 0.8, max: 4 }, layoutCenter: ["52%", "46%"], layoutSize: "109%", selectedMode: false, label: { show: false }, itemStyle: { areaColor: "#eeeae4", borderColor: "#fffdf9", borderWidth: 0.8 }, emphasis: { label: { show: false }, itemStyle: { areaColor: "#bb7d7e" } }, data: mapData }] });
    instance.off("click");
    instance.on("click", (params) => {
      const region = provinceRegion[params.name];
      if (region && state.data.filters.regions.some((item) => item.value === region)) { state.selected.region = region; $("region-filter").value = region; loadDashboard(); showToast(`已查看${region}，热力图保留各地区对比`); }
    });
  }
  function renderRanking() {
    const key = state.mapMetric, rows = [...state.data.regions].sort((a, b) => (b[key] ?? -Infinity) - (a[key] ?? -Infinity));
    const unit = key === "stores" ? "家" : "元/店/月", max = Math.max(1, ...rows.filter((r) => exists(r[key])).map((r) => Number(r[key])));
    $("ranking-unit").textContent = unit;
    $("region-ranking-subtitle").textContent = `${metricNames[key]} · 中国地区比较`;
    $("region-ranking").innerHTML = rows.map((row, index) => `<button type="button" class="rank-row ${state.selected.region === row.region ? "selected" : ""}" data-region="${esc(row.region)}" aria-label="查看${esc(row.region)}数据"><span class="rank-number">${String(index + 1).padStart(2, "0")}</span><span class="rank-content"><span class="rank-label">${esc(row.name)}</span><span class="rank-track"><span class="rank-fill" style="width:${exists(row[key]) ? Math.max(0, row[key] / max * 100) : 0}%;opacity:${1 - index * 0.11}"></span></span></span><span class="rank-value">${format(row[key])}</span></button>`).join("");
  }
  function renderComposition() {
    const rows = (state.data.revenue_breakdown || []).filter((r) => exists(r.value)), total = rows.reduce((sum, r) => sum + Number(r.value), 0);
    $("composition-scope").textContent = `${state.selected.region} · ${state.selected.mode === "全部" ? "加盟与直营业务收入" : state.selected.mode + "业务收入"}`;
    if (!rows.length || total <= 0) { emptyChart("composition-chart", "当前范围\n暂无分项披露"); $("composition-legend").innerHTML = '<p class="empty-state">请选择全球范围查看已披露的营收结构。</p>'; return; }
    const palette = [colors.wine, "#dcbcaf"], instance = chart("composition-chart"); instance.clear();
    instance.setOption({ animationDuration: 400, color: palette, tooltip: { trigger: "item", confine: true, formatter: (p) => `${esc(p.name)}<br/>${formatMoney(p.value)} 亿元 · ${p.percent.toFixed(1)}%` }, title: [{ text: formatMoney(total), left: "center", top: "38%", textStyle: { fontSize: 26, fontWeight: 600, color: colors.text, fontFamily: '"Avenir Next", sans-serif' } }, { text: "亿元 / 披露收入", left: "center", top: "54%", textStyle: { fontSize: 10, fontWeight: 400, color: colors.muted } }], series: [{ type: "pie", radius: ["69%", "83%"], center: ["50%", "50%"], avoidLabelOverlap: true, padAngle: rows.length > 1 ? 3 : 0, label: { show: false }, emphasis: { scaleSize: 4 }, itemStyle: { borderRadius: 3 }, data: rows.map((r) => ({ name: r.name, value: r.value })) }] });
    $("composition-legend").innerHTML = rows.map((row, i) => `<div class="legend-row"><span class="legend-dot" style="background:${palette[i % palette.length]}"></span><div class="legend-label">${esc(row.name)}<div class="legend-number">${formatMoney(row.value)} <small>亿元</small></div></div><span class="legend-percent">${(row.value / total * 100).toFixed(1)}%</span></div>`).join("");
  }
  function filteredRecords() { const query = state.query.trim().toLowerCase(); return (state.data?.records || []).filter((r) => !query || [r.id, r.metric, r.region, r.mode, r.status, r.dimension, r.segment, r.year, r.period_type].some((value) => String(value || "").toLowerCase().includes(query))); }
  function renderRecords() {
    const rows = filteredRecords(), pages = Math.max(1, Math.ceil(rows.length / state.pageSize)); state.page = Math.min(Math.max(1, state.page), pages);
    $("record-count").textContent = number.format(rows.length);
    $("records-scope-note").textContent = state.recordScope === "all" ? "全部原始记录，不受顶部筛选影响；包含单品、活动及跨年数据" : "当前筛选的披露记录，支持追溯";
    const first = (state.page - 1) * state.pageSize;
    $("records-body").innerHTML = rows.slice(first, first + state.pageSize).map((r) => {
      const url = safeURL(r.source_url), status = r.status || "未标注";
      return `<tr><td><strong title="${esc(r.note || "")}">${esc(r.metric)}</strong><small>${esc(r.id)}</small>${r.segment && r.segment !== "全部" ? `<small>${esc(r.dimension)} · ${esc(r.segment)}</small>` : ""}</td><td>${esc(r.region)}<small>${esc(r.mode)}</small></td><td>${esc(r.year)}${r.quarter ? ` Q${esc(r.quarter)}` : "年"}<small>${esc(r.period_type)}</small></td><td class="number-cell ${exists(r.value) ? "" : "muted"}">${format(r.value)}${r.value_relation && r.value_relation !== "披露值" ? `<small>${esc(r.value_relation)}</small>` : ""}</td><td class="unit-cell">${esc(r.unit)}</td><td><span class="status-pill ${status.includes("推算") || status.includes("计算") ? "derived" : ""}">${esc(status)}</span></td><td>${url ? `<a class="source-link-button" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="${esc(r.source_title)}">查看来源 ↗</a>` : "—"}</td></tr>`;
    }).join("") || '<tr><td colspan="7" class="empty-table">当前筛选没有匹配记录，请调整筛选或搜索内容。</td></tr>';
    $("pagination-label").textContent = rows.length ? `显示 ${first + 1}–${Math.min(first + state.pageSize, rows.length)} 条，共 ${rows.length} 条` : "暂无匹配记录";
    $("page-number").textContent = `${state.page} / ${pages}`;
    $("previous-page").disabled = state.page === 1; $("next-page").disabled = state.page === pages;
  }
  function renderSources() {
    const sources = new Map();
    for (const row of state.data.records) { if (row.source_title) sources.set(row.source_title, row); }
    const definitions = [
      ["营业收入", "公司确认的营业收入，区别于终端门店 GMV。"],
      ["终端销售额 GMV", "公司定义的订单折扣前、含相关增值税的终端销售金额；不等于公司营收或消费者实际支付额。"],
      ["期末门店数", "指定期间结束日的门店存量，不跨季度累加。"],
      ["总销量", "仅使用明确披露的总销量（单位为杯），并匹配当前期间、地区及经营模式；没有对应记录则显示未披露。单品累计销量和单店均值不能替代全品牌总销量。"],
      ["地域热力图", "地图与地区对比固定展示同期间、同经营模式下的中国地区数据。地区筛选高亮对应区域；总览、趋势与明细按筛选更新。各省着色使用其所属公司地区的值，并非省级实绩。"],
      ["公司地区划分", "西南：云南、广西、贵州、四川、重庆；华东：浙江、安徽、江苏、江西、上海；中部：山东、山西、河南、陕西、湖北、湖南；华南：广东、海南、福建；其余内地省区及香港映射中国其他地区。台湾、澳门无本数据集经营值。"],
      ["期间与缺失值", "季度和年度分别比较；门店取期末值，均值不求和。未披露显示为空，不按零处理。每期只使用该期的已披露地区值，缺失地区数据不使用其他期间填充。"],
    ];
    const dataOrigin = snapshotMode ? "发布时生成的披露数据快照" : "本地服务从披露数据表读取";
    $("sources-content").innerHTML = `<div class="source-block"><h3>指标定义</h3>${definitions.map(([name, description]) => `<p><strong>${esc(name)}</strong><br/>${esc(description)}</p>`).join("")}</div><div class="source-block"><h3>当前筛选的数据说明</h3>${(state.data.notes || []).map((note) => `<p>${esc(note)}</p>`).join("")}<p>原始文件为 data/bawangchaji.csv，共 ${esc(state.data.meta.row_count)} 条记录。${dataOrigin}。</p></div><div class="source-block"><h3>当前记录的披露来源</h3>${[...sources.values()].map((row) => { const url = safeURL(row.source_url); return `<p>${url ? `<a class="source-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(row.source_title)} ↗</a>` : esc(row.source_title)}<br/><small>${esc(row.source_date || "")}</small></p>`; }).join("") || "<p>当前范围没有来源记录。</p>"}</div><div class="source-block"><h3>地图与图表</h3><p>省级地理边界来自 China-GeoData（MIT）。图表使用 Apache ECharts 5.6.0。<a href="assets/README.md" target="_blank" rel="noopener noreferrer">查看素材来源与许可 ↗</a></p></div>`;
  }
  function exportRecords() {
    if (!state.data || $("dashboard-content").getAttribute("aria-busy") === "true") return;
    const rows = filteredRecords();
    if (!rows.length) { showToast("当前筛选没有可导出的记录"); return; }
    const columns = [["id", "记录ID"], ["brand", "品牌"], ["data_range", "数据范围"], ["year", "年份"], ["quarter", "季度"], ["period_type", "期间类型"], ["period_start", "期间开始"], ["period_end", "期间结束"], ["region", "地区"], ["mode", "经营模式"], ["dimension", "细分维度"], ["segment", "细分对象"], ["metric", "指标"], ["nature", "统计性质"], ["value", "数值"], ["value_relation", "数值关系"], ["unit", "单位"], ["status", "数据状态"], ["source_title", "来源标题"], ["source_url", "来源网址"], ["source_date", "来源发布日期"], ["source_location", "来源定位"], ["audit", "审计及披露性质"], ["formula", "计算公式"], ["retrieved_at", "检索日期"], ["original_suspect_value", "原文疑点值"], ["note", "备注"]];
    const cell = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;
    const csv = "\ufeff" + [columns.map(([, label]) => cell(label)).join(","), ...rows.map((r) => columns.map(([key]) => cell(r[key])).join(","))].join("\r\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8;" }));
    const link = document.createElement("a"); link.href = url; link.download = state.recordScope === "all" ? "霸王茶姬_全部原始记录.csv" : `霸王茶姬_${state.selected.period}_${state.selected.region}_${state.selected.mode}.csv`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast(`已导出 ${rows.length} 条当前筛选记录`);
  }
  ["period", "region", "mode"].forEach((key) => $(`${key}-filter`).addEventListener("change", (event) => { state.selected[key] = event.target.value; loadDashboard(); }));
  $("reset-button").addEventListener("click", () => { state.recordScope = "selected"; state.selected = {}; state.query = ""; $("record-search").value = ""; loadDashboard(); });
  $("map-metric").addEventListener("change", (event) => { state.mapMetric = event.target.value; renderMap(); renderRanking(); });
  $("map-reset").addEventListener("click", renderMap);
  $("trend-metrics").addEventListener("click", (event) => { const button = event.target.closest("[data-metric]"); if (!button || !state.data) return; state.trendMetric = button.dataset.metric; document.querySelectorAll("#trend-metrics button").forEach((node) => { node.classList.toggle("selected", node === button); node.setAttribute("aria-pressed", String(node === button)); }); renderTrend(); });
  $("region-ranking").addEventListener("click", (event) => { const row = event.target.closest("[data-region]"); if (row) { state.selected.region = row.dataset.region; loadDashboard(); } });
  $("record-scope").addEventListener("change", (event) => { state.recordScope = event.target.value; loadDashboard(); });
  $("record-search").addEventListener("input", (event) => { state.query = event.target.value; state.page = 1; renderRecords(); });
  $("previous-page").addEventListener("click", () => { state.page -= 1; renderRecords(); });
  $("next-page").addEventListener("click", () => { state.page += 1; renderRecords(); });
  $("export-button").addEventListener("click", exportRecords);
  document.querySelectorAll(".source-trigger").forEach((node) => node.addEventListener("click", () => { if (!state.data) { showToast("数据尚未就绪，请稍后重试"); return; } $("sources-dialog").showModal(); }));
  ["close-sources", "confirm-sources"].forEach((id) => $(id).addEventListener("click", () => $("sources-dialog").close()));
  $("sources-dialog").addEventListener("click", (event) => { if (event.target === $("sources-dialog")) { const bounds = event.target.getBoundingClientRect(); if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) event.target.close(); } });
  document.querySelectorAll("nav .nav-link").forEach((node) => node.addEventListener("click", () => { document.querySelectorAll("nav .nav-link").forEach((item) => item.classList.toggle("active", item === node)); }));
  if (typeof echarts === "undefined") { $("load-error").textContent = "本地图表库未能加载，请确认 frontend/vendor/echarts.min.js 存在。"; $("load-error").hidden = false; return; }
  fetch("assets/china.json").then((response) => { if (!response.ok) throw new Error("地图文件加载失败"); return response.json(); }).then((geo) => { echarts.registerMap("china", geo); state.mapReady = true; renderMap(); }).catch(() => { $("map-empty").hidden = false; $("map-empty").innerHTML = "<strong>地图文件加载失败</strong><span>请检查本地 GeoJSON 文件并刷新</span>"; });
  loadDashboard();
  if (!snapshotMode) {
    setInterval(checkForUpdates, SYNC_INTERVAL);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) checkForUpdates(); });
  }
})();
