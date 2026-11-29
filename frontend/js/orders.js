"use strict";

const $ = (id) => document.getElementById(id);
const preview = document.querySelector('meta[name="dashboard-runtime"]').content === "snapshot";
const yearFilter = $("order-year");
const cityFilter = $("order-city");
const ordersCharts = new Map();
const wine = "#803b48";
const palette = [wine, "#c98f88", "#638876", "#d6af84"];
const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
let request;
let snapshot;

function chart(id, options) {
  const element = $(`order-${id}`);
  if (!ordersCharts.has(id)) {
    const instance = echarts.init(element);
    ordersCharts.set(id, instance);
    new ResizeObserver(() => instance.resize()).observe(element);
  }
  ordersCharts.get(id).setOption({
    color: palette,
    animationDuration: 300,
    ...options,
  }, { notMerge: true });
}

function categoryAxis(data) {
  return { type: "category", data, axisTick: { show: false }, axisLabel: { hideOverlap: true, color: "#766c65" } };
}

function valueAxis(unit) {
  return {
    type: "value", min: 0, name: unit,
    axisLabel: { color: "#766c65", formatter: (value) => value >= 10000 ? `${number.format(value / 10000)}万` : number.format(value) },
    splitLine: { lineStyle: { color: "#eee9e4" } },
  };
}

function bar(rows, value, unit, horizontal = false) {
  const category = categoryAxis(rows.map((r) => r.name));
  const axis = valueAxis(unit);
  return {
    tooltip: { trigger: "axis", confine: true, valueFormatter: (value) => `${number.format(value)} ${unit}` },
    grid: { top: 38, left: horizontal ? 100 : 52, right: 24, bottom: horizontal ? 34 : 39 },
    xAxis: horizontal ? axis : category,
    yAxis: horizontal ? { ...category, inverse: true } : axis,
    series: [{ type: "bar", name: unit, data: rows.map(value), barMaxWidth: 28, itemStyle: { borderRadius: horizontal ? [0, 3, 3, 0] : [3, 3, 0, 0] } }],
  };
}

function paired(rows, { count, payment, units, labels, line = false }) {
  return {
    legend: { bottom: 7, textStyle: { color: "#665d56" } },
    tooltip: { trigger: "axis", confine: true },
    grid: { top: 42, left: 55, right: 51, bottom: 60 },
    xAxis: categoryAxis(rows.map((row) => row.name)),
    yAxis: [valueAxis(units[0]), { ...valueAxis(units[1]), splitLine: { show: false } }],
    series: [
      { type: line ? "line" : "bar", name: labels[0], data: rows.map(count), barMaxWidth: 24, itemStyle: { color: "#638876" }, tooltip: { valueFormatter: (v) => `${number.format(v)} ${units[0]}` } },
      { type: "bar", name: labels[1], data: rows.map(payment), yAxisIndex: 1, barMaxWidth: 24, tooltip: { valueFormatter: (v) => `${number.format(v)} ${units[1]}` } },
    ],
  };
}

function donut(rows) {
  return {
    legend: { bottom: 15 },
    tooltip: { trigger: "item", confine: true, formatter: "{b}<br/>{c} 杯 · {d}%" },
    series: [{ type: "pie", radius: ["42%", "67%"], center: ["50%", "43%"], label: { show: false }, data: rows.map((row) => ({ name: row.name, value: row.cups })) }],
  };
}

function heatmap(rows) {
  const cities = [...new Set(rows.map((row) => row.city))];
  const drinks = [...new Set(rows.map((row) => row.drink))];
  const values = rows.map((row) => [drinks.indexOf(row.drink), cities.indexOf(row.city), row.cups]);
  return {
    grid: { top: 12, left: 55, right: 30, bottom: 89 },
    tooltip: {
      confine: true,
      formatter: ({ value: [x, y, cups] }) => `${cities[y]} · ${drinks[x]}<br/>${number.format(cups)} 杯`,
    },
    xAxis: { ...categoryAxis(drinks), axisLabel: { color: "#766c65", interval: 0, rotate: 18 } },
    yAxis: { ...categoryAxis(cities), inverse: true },
    visualMap: { min: 0, max: Math.max(1, ...rows.map((row) => row.cups)), orient: "horizontal", left: "center", bottom: 9, inRange: { color: ["#f7eee6", "#d49e97", wine] } },
    series: [{ type: "heatmap", data: values, emphasis: { itemStyle: { borderColor: "#422129", borderWidth: 1 } } }],
  };
}

function fillSelect(node, choices, selected) {
  node.replaceChildren(...choices.map(([text, value]) => new Option(text, value)));
  node.value = selected;
  node.disabled = false;
}

function render(data) {
  const { summary, selected, views } = data;
  $("order-value").textContent = number.format(summary.paid_cents / 100);
  $("order-cups").textContent = number.format(summary.cups);
  $("order-count").textContent = number.format(summary.orders);
  $("order-members").textContent = summary.orders ? (100 * summary.member_orders / summary.orders).toFixed(1) : "—";
  $("orders-status").textContent = `${selected.year} 年 · ${selected.city || "全部城市"}`;
  fillSelect(yearFilter, [...data.filters.years].reverse().map((year) => [`${year} 年`, year]), selected.year);
  fillSelect(cityFilter, [["全部城市", ""], ...data.filters.cities.map((city) => [city, city])], selected.city);

  const cups = (row) => row.cups;
  const paid = (row) => row.paid_cents / 100;
  const avgCups = (row) => row.cups / row.orders;
  const avgPaid = (row) => paid(row) / row.orders;
  const byName = (rows, order) => order.map((name) => rows.find((row) => row.name === name)).filter(Boolean);
  const averages = { count: avgCups, payment: avgPaid, units: ["杯/单", "元/单"], labels: ["单均销量", "单均实付"] };
  chart("monthly", paired(views.monthly, { count: cups, payment: paid, units: ["杯", "元"], labels: ["销量", "实付销售额"], line: true }));
  chart("products", bar(views.products, cups, "杯", true));
  chart("categories", donut(views.categories));
  chart("cities", bar(views.cities, paid, "元", true));
  chart("seasons", bar(byName(views.seasons, ["春季", "夏季", "秋季", "冬季"]), cups, "杯"));
  chart("weather", bar(views.weather, avgCups, "杯/单"));
  chart("campaigns", bar(byName(views.campaigns, ["无活动", "会员日", "节日活动"]), avgCups, "杯/单"));
  chart("heatmap", heatmap(data.heatmap));
  chart("day_types", paired(byName(views.day_types, ["非节假日", "节假日样本"]), averages));
  chart("discounts", paired(byName(views.discounts, ["原价", "9折", "8折", "7折"]), {
    count: avgCups, payment: paid, units: ["杯/单", "元"], labels: ["单均销量", "实付销售额"],
  }));
}

async function readOrders(params, signal) {
  if (preview) {
    snapshot ??= fetch("assets/sample-orders.json").then(async (response) => {
      if (!response.ok) throw new Error("模拟订单快照读取失败");
      return response.json();
    }).catch((error) => { snapshot = null; throw error; });
    const all = await snapshot;
    return all.views[[params.get("year") || all.default_year, params.get("city") || ""].join("|")];
  }
  const response = await fetch(`api/orders?${params}`, { signal, cache: "no-store" });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error?.message || "模拟订单接口暂不可用");
  return data;
}

async function loadOrders() {
  request?.abort();
  const controller = new AbortController();
  request = controller;
  const errorBox = $("orders-error");
  const results = $("orders-results");
  errorBox.hidden = true;
  results.setAttribute("aria-busy", "true");
  try {
    const params = new URLSearchParams();
    if (!yearFilter.disabled) params.set("year", yearFilter.value);
    if (!cityFilter.disabled && cityFilter.value) params.set("city", cityFilter.value);
    const data = await readOrders(params, controller.signal);
    if (request === controller) render(data);
  } catch (error) {
    if (request === controller && error.name !== "AbortError") {
      errorBox.hidden = false;
      errorBox.textContent = error.message;
    }
  } finally {
    if (request === controller) results.setAttribute("aria-busy", "false");
  }
}

yearFilter.addEventListener("change", loadOrders);
cityFilter.addEventListener("change", loadOrders);
loadOrders();
