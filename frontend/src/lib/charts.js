// Helpers that build ECharts options. The ECharts library itself is loaded lazily by Chart.svelte (lib/echarts.js).
import { fmt, short, monthLabel } from './format.js';
import { app } from './state.svelte.js';

export const PALETTE = [
  '#4f6ef7',
  '#e17055',
  '#00b894',
  '#fdcb6e',
  '#a29bfe',
  '#e84393',
  '#00cec9',
  '#636e72',
  '#0984e3',
  '#55efc4',
  '#d63031',
  '#6c5ce7',
];

const money = (v) => (v === null || v === undefined ? '–' : fmt(v));
const withCcy = (v) => `${money(v)} ${app.ccy}`;
const tooltipMoney = {
  trigger: 'axis',
  valueFormatter: withCcy,
  confine: true,
};
/** Axis tooltip listing only the series with a value (largest first), with a total for stacked bars. */
function axisTooltip({ total = false, format = withCcy } = {}) {
  return {
    trigger: 'axis',
    confine: true,
    formatter: (ps) => {
      const rows = ps.filter(
        (p) =>
          p.value !== null && p.value !== undefined && Math.abs(Number(p.value)) >= 0.005 && p.seriesType === 'bar',
      );
      const others = ps.filter((p) => p.seriesType !== 'bar' && p.value !== null && p.value !== undefined);
      rows.sort((a, b) => b.value - a.value);
      const line = (p) =>
        `<div style="display:flex;gap:14px;justify-content:space-between"><span>${p.marker}${p.seriesName}</span><b>${format(p.value)}</b></div>`;
      let html =
        `<div style="margin-bottom:4px">${ps[0]?.axisValueLabel ?? ''}</div>` +
        rows.map(line).join('') +
        others.map(line).join('');
      if (total && rows.length > 1) {
        const t = rows.reduce((a, p) => a + Number(p.value), 0);
        html += `<div style="display:flex;gap:14px;justify-content:space-between;border-top:1px solid rgba(128,128,128,.3);margin-top:4px;padding-top:4px"><span>Total</span><b>${format(t)}</b></div>`;
      }
      return rows.length || others.length ? html : `${ps[0]?.axisValueLabel ?? ''}<br>Nothing`;
    },
  };
}
const grid = (extra = {}) => ({ left: 8, right: 12, top: 36, bottom: 8, containLabel: true, ...extra });
const legend = (extra = {}) => ({ top: 0, type: 'scroll', itemWidth: 12, itemHeight: 8, ...extra });
const yMoney = { type: 'value', axisLabel: { formatter: short }, splitLine: { lineStyle: { opacity: 0.35 } } };

export function monthsAxis(months) {
  return { type: 'category', data: months.map((m) => monthLabel(m, true)), axisTick: { show: false } };
}

/** Bar series per category (stacked) plus optional line and budget line. */
export function stackedMonthly(months, seriesMap, colors = {}, line = null, budget = null) {
  const series = Object.entries(seriesMap).map(([name, data], i) => ({
    name,
    type: 'bar',
    stack: 'total',
    data,
    itemStyle: { color: colors[name] || PALETTE[i % PALETTE.length] },
    emphasis: { focus: 'series' },
    barMaxWidth: 34,
  }));
  if (line)
    series.push({
      name: line.name,
      type: 'line',
      data: line.data,
      smooth: 0.3,
      symbol: 'none',
      lineStyle: { width: 2, type: 'dashed' },
      itemStyle: { color: line.color || '#888' },
      z: 5,
    });
  if (budget && series.length) {
    series[0].markLine = {
      silent: true,
      symbol: 'none',
      data: [{ yAxis: budget }],
      lineStyle: { color: '#d64550', type: 'dashed', width: 1.5 },
      label: { formatter: 'Budget', position: 'insideEndTop', color: '#d64550' },
    };
  }
  return {
    tooltip: axisTooltip({ total: true }),
    legend: legend(),
    grid: grid({ bottom: months.length > 14 ? 34 : 8 }),
    dataZoom:
      months.length > 14
        ? [{ type: 'slider', height: 16, bottom: 4, startValue: 0 }, { type: 'inside' }]
        : [],
    xAxis: monthsAxis(months),
    yAxis: yMoney,
    series,
  };
}

/** Grouped (side-by-side) monthly bars. */
export function groupedMonthly(months, seriesMap, colors = []) {
  return {
    tooltip: axisTooltip(),
    legend: legend(),
    grid: grid({ bottom: months.length > 14 ? 34 : 8 }),
    dataZoom:
      months.length > 14
        ? [{ type: 'slider', height: 16, bottom: 4, startValue: 0 }, { type: 'inside' }]
        : [],
    xAxis: monthsAxis(months),
    yAxis: yMoney,
    series: Object.entries(seriesMap).map(([name, data], i) => ({
      name,
      type: 'bar',
      data,
      barMaxWidth: 22,
      itemStyle: { color: colors[i] || PALETTE[i] },
    })),
  };
}

export function lines(categories, seriesMap, { colors = [], area = false, cumulative: _cumulative = false } = {}) {
  return {
    tooltip: tooltipMoney,
    legend: legend(),
    grid: grid(),
    xAxis: { type: 'category', data: categories, boundaryGap: false, axisTick: { show: false } },
    yAxis: yMoney,
    series: Object.entries(seriesMap).map(([name, data], i) => ({
      name,
      type: 'line',
      data,
      smooth: false,
      symbol: categories.length <= 24 ? 'circle' : 'none',
      symbolSize: 4,
      connectNulls: false,
      lineStyle: { width: 2.2 },
      itemStyle: { color: colors[i] || PALETTE[i] },
      areaStyle: area && i === 0 ? { opacity: 0.12 } : undefined,
    })),
  };
}

export function hbar(items, { color = PALETTE[0], valueKey = 'value', labelKey = 'name', onTop = true } = {}) {
  const data = [...items].reverse();
  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (v) => withCcy(v), confine: true },
    grid: grid({ top: 6, right: 56 }),
    xAxis: { type: 'value', axisLabel: { formatter: short }, splitLine: { lineStyle: { opacity: 0.35 } } },
    yAxis: {
      type: 'category',
      data: data.map((d) => d[labelKey]),
      axisTick: { show: false },
      axisLabel: { width: 130, overflow: 'truncate' },
    },
    series: [
      {
        type: 'bar',
        data: data.map((d) => ({ value: d[valueKey], itemStyle: { color: d.color || color } })),
        barMaxWidth: 18,
        label: onTop ? { show: true, position: 'right', formatter: (p) => short(p.value), fontSize: 11 } : undefined,
        itemStyle: { borderRadius: [0, 4, 4, 0] },
      },
    ],
  };
}

export function donut(items) {
  return {
    tooltip: { trigger: 'item', valueFormatter: (v) => withCcy(v), confine: true },
    series: [
      {
        type: 'pie',
        radius: ['52%', '80%'],
        avoidLabelOverlap: true,
        padAngle: 1.5,
        itemStyle: { borderRadius: 5 },
        label: { show: false },
        data: items.map((d) => ({ name: d.name, value: d.value, itemStyle: { color: d.color } })),
      },
    ],
  };
}

export function treemap(tree, colors) {
  return {
    tooltip: {
      formatter: (p) =>
        `${p.treePathInfo
          .slice(1)
          .map((x) => x.name)
          .join(' › ')}<br><b>${withCcy(p.value)}</b>`,
    },
    series: [
      {
        type: 'treemap',
        roam: false,
        nodeClick: 'zoomToNode',
        breadcrumb: { show: true, bottom: 0, height: 18 },
        top: 0,
        bottom: 24,
        left: 0,
        right: 0,
        label: { show: true, formatter: (p) => `${p.name}\n${short(p.value)}`, fontSize: 12 },
        upperLabel: { show: true, height: 20 },
        levels: [
          { itemStyle: { borderWidth: 0, gapWidth: 3 } },
          { itemStyle: { gapWidth: 1, borderColorSaturation: 0.6 }, colorSaturation: [0.35, 0.6] },
        ],
        data: tree.map((c) => ({ ...c, itemStyle: { color: colors[c.name] } })),
      },
    ],
  };
}

export function heatmap(months, cats, byCat) {
  const data = [];
  let max = 0;
  cats.forEach((c, y) =>
    (byCat[c] || []).forEach((v, x) => {
      // `'-'` is ECharts' empty value: unavailable conversions must not be
      // drawn as a real zero.
      data.push([x, y, v === null || v === undefined ? '-' : v]);
      if (v !== null && v !== undefined) max = Math.max(max, v);
    }),
  );
  return {
    tooltip: {
      formatter: (p) =>
        `${cats[p.value[1]]} · ${monthLabel(months[p.value[0]], true)}<br><b>${
          p.value[2] === '-' ? '–' : withCcy(p.value[2])
        }</b>`,
      confine: true,
    },
    grid: grid({ top: 6, bottom: 44 }),
    xAxis: { ...monthsAxis(months), splitArea: { show: true } },
    yAxis: { type: 'category', data: cats, splitArea: { show: true }, axisTick: { show: false } },
    visualMap: {
      min: 0,
      max: max || 1,
      calculable: true,
      orient: 'horizontal',
      left: 'center',
      bottom: 0,
      itemHeight: 140,
      itemWidth: 10,
      inRange: { color: ['#f2f4ff', '#a7b6ff', '#4f6ef7', '#1f2f9a'] },
      textStyle: { fontSize: 11 },
    },
    series: [
      {
        type: 'heatmap',
        data,
        label: {
          show: months.length <= 12,
          formatter: (p) => (p.value[2] === '-' || !p.value[2] ? '' : short(p.value[2])),
          fontSize: 10,
        },
        emphasis: { itemStyle: { shadowBlur: 6 } },
      },
    ],
  };
}

export function pareto(items) {
  return {
    tooltip: {
      trigger: 'axis',
      confine: true,
      formatter: (ps) => {
        const i = ps[0].dataIndex;
        const d = items[i];
        return `<b>${d.name}</b> · ${d.date}<br>${d.category}<br>${withCcy(d.value)}<br>Cumulative: ${d.cum_pct}%`;
      },
    },
    grid: grid({ right: 40 }),
    legend: legend(),
    xAxis: { type: 'category', data: items.map((d, i) => `${i + 1}`), axisTick: { show: false } },
    yAxis: [yMoney, { type: 'value', max: 100, axisLabel: { formatter: '{value}%' }, splitLine: { show: false } }],
    series: [
      {
        name: 'Amount',
        type: 'bar',
        data: items.map((d) => d.value),
        itemStyle: { color: PALETTE[0], borderRadius: [4, 4, 0, 0] },
        barMaxWidth: 22,
      },
      {
        name: 'Cumulative %',
        type: 'line',
        yAxisIndex: 1,
        data: items.map((d) => d.cum_pct),
        symbolSize: 5,
        itemStyle: { color: PALETTE[1] },
      },
    ],
  };
}

export function simpleBars(labels, values, { color = PALETTE[0], money: isMoney = true, name = '' } = {}) {
  return {
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      valueFormatter: (v) => (isMoney ? withCcy(v) : v),
      confine: true,
    },
    grid: grid({ top: 14 }),
    xAxis: {
      type: 'category',
      data: labels,
      axisTick: { show: false },
      axisLabel: { interval: labels.length <= 12 ? 0 : 'auto', fontSize: 11 },
    },
    yAxis: isMoney ? yMoney : { type: 'value', splitLine: { lineStyle: { opacity: 0.35 } } },
    series: [{ name, type: 'bar', data: values, itemStyle: { color, borderRadius: [4, 4, 0, 0] }, barMaxWidth: 30 }],
  };
}

export function barsWithLine(months, bars, line) {
  return {
    tooltip: { trigger: 'axis', confine: true },
    legend: legend(),
    grid: grid({ right: 44, bottom: months.length > 14 ? 34 : 8 }),
    dataZoom:
      months.length > 14
        ? [{ type: 'slider', height: 16, bottom: 4, startValue: 0 }, { type: 'inside' }]
        : [],
    xAxis: monthsAxis(months),
    yAxis: [
      { type: 'value', splitLine: { lineStyle: { opacity: 0.35 } } },
      { type: 'value', axisLabel: { formatter: short }, splitLine: { show: false } },
    ],
    series: [
      {
        name: bars.name,
        type: 'bar',
        data: bars.data,
        itemStyle: { color: PALETTE[0], borderRadius: [4, 4, 0, 0] },
        barMaxWidth: 22,
      },
      {
        name: line.name,
        type: 'line',
        yAxisIndex: 1,
        data: line.data,
        symbolSize: 5,
        itemStyle: { color: PALETTE[1] },
        tooltip: { valueFormatter: (v) => withCcy(v) },
      },
    ],
  };
}

/** Income and spending bars with the savings rate as a line (right axis, %). */
export function incomeVsSpending(months, income, spending, rate) {
  return {
    tooltip: { trigger: 'axis', confine: true },
    legend: legend(),
    grid: grid({ right: 44, bottom: months.length > 14 ? 34 : 8 }),
    dataZoom:
      months.length > 14
        ? [{ type: 'slider', height: 16, bottom: 4, startValue: 0 }, { type: 'inside' }]
        : [],
    xAxis: monthsAxis(months),
    yAxis: [yMoney, { type: 'value', axisLabel: { formatter: '{value}%' }, splitLine: { show: false } }],
    series: [
      {
        name: 'Income',
        type: 'bar',
        data: income,
        itemStyle: { color: '#00b894', borderRadius: [4, 4, 0, 0] },
        barMaxWidth: 20,
        tooltip: { valueFormatter: withCcy },
      },
      {
        name: 'Spending',
        type: 'bar',
        data: spending,
        itemStyle: { color: '#e17055', borderRadius: [4, 4, 0, 0] },
        barMaxWidth: 20,
        tooltip: { valueFormatter: withCcy },
      },
      {
        name: 'Savings rate',
        type: 'line',
        yAxisIndex: 1,
        data: rate,
        connectNulls: false,
        symbolSize: 5,
        itemStyle: { color: PALETTE[0] },
        tooltip: { valueFormatter: (v) => (v === null || v === undefined ? '–' : v + '%') },
      },
    ],
  };
}

/** Share of each category in every month (100% stacked bars). */
export function percentStacked(months, seriesMap, colors = {}) {
  const numeric = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
  const totals = months.map((_, i) =>
    Object.values(seriesMap).reduce((a, s) => a + (numeric(s[i]) ?? 0), 0),
  );
  const pctMap = Object.fromEntries(
    Object.entries(seriesMap).map(([k, s]) => [
      k,
      s.map((v, i) => {
        const n = numeric(v);
        if (n === null) return null;
        return totals[i] ? Math.round((1000 * n) / totals[i]) / 10 : 0;
      }),
    ]),
  );
  const opt = stackedMonthly(months, pctMap, colors);
  opt.yAxis = {
    type: 'value',
    max: 100,
    axisLabel: { formatter: '{value}%' },
    splitLine: { lineStyle: { opacity: 0.35 } },
  };
  opt.tooltip = axisTooltip({ format: (v) => `${v}%` });
  return opt;
}

/** One series over the months, with its average as a dashed line. */
export function trend(months, values, { color = PALETTE[0], name = '', avg = null } = {}) {
  return {
    tooltip: tooltipMoney,
    grid: grid({ top: 18, bottom: months.length > 14 ? 34 : 8 }),
    dataZoom:
      months.length > 14
        ? [{ type: 'slider', height: 16, bottom: 4, startValue: 0 }, { type: 'inside' }]
        : [],
    xAxis: monthsAxis(months),
    yAxis: yMoney,
    series: [
      {
        name,
        type: 'bar',
        data: values,
        barMaxWidth: 26,
        itemStyle: { color, borderRadius: [4, 4, 0, 0] },
        markLine: avg
          ? {
              silent: true,
              symbol: 'none',
              data: [{ yAxis: avg }],
              lineStyle: { type: 'dashed', color: '#888' },
              label: { formatter: `avg ${short(avg)}`, position: 'insideEndTop' },
            }
          : undefined,
      },
    ],
  };
}

/** Line chart for a measurement (not money), e.g. l/100 km per fill-up. */
export function metricLine(labels, seriesMap, { unit = '', digits = 2, avg = null, colors = [] } = {}) {
  const f = (v) => (v === null || v === undefined ? '–' : `${Number(v).toFixed(digits)}${unit ? ' ' + unit : ''}`);
  const series = Object.entries(seriesMap).map(([name, data], i) => ({
    name,
    type: 'line',
    data,
    connectNulls: false,
    symbolSize: 5,
    itemStyle: { color: colors[i] || PALETTE[i] },
    lineStyle: { width: 2.2 },
  }));
  if (avg !== null && series.length) {
    series[0].markLine = {
      silent: true,
      symbol: 'none',
      data: [{ yAxis: avg }],
      lineStyle: { type: 'dashed', color: '#888' },
      label: { formatter: `avg ${Number(avg).toFixed(digits)}`, position: 'insideEndTop' },
    };
  }
  return {
    tooltip: { trigger: 'axis', confine: true, valueFormatter: f },
    legend: Object.keys(seriesMap).length > 1 ? legend() : undefined,
    grid: grid({ top: Object.keys(seriesMap).length > 1 ? 36 : 18 }),
    xAxis: { type: 'category', data: labels, boundaryGap: false, axisTick: { show: false } },
    yAxis: {
      type: 'value',
      scale: true,
      axisLabel: { formatter: (v) => Number(v).toFixed(digits > 2 ? 2 : digits) },
      splitLine: { lineStyle: { opacity: 0.35 } },
    },
    series,
  };
}

/** One square per day, coloured by spend, for the period shown.
 * Desktop: one strip (up to 13 months) or one strip per year; phone: the last 12 months of the period, vertical. */
const DAY = 86400000;
function calendarLayout(start, end, mobile) {
  const s = new Date(start + 'T12:00:00'),
    e = new Date(end + 'T12:00:00');
  const months = (e.getFullYear() - s.getFullYear()) * 12 + e.getMonth() - s.getMonth() + 1;
  if (mobile) {
    const from = new Date(Math.max(+s, +e - 364 * DAY)).toISOString().slice(0, 10);
    return { kind: 'mobile', ranges: [[from, end]] };
  }
  if ((e - s) / DAY <= 100) return { kind: 'short', ranges: [[start, end]] }; // this month, last 30/90 days: bigger squares
  if (months <= 13) return { kind: 'strip', ranges: [[start, end]] };
  const years = [];
  for (let y = e.getFullYear(); y >= s.getFullYear(); y--) years.push(String(y));
  return { kind: 'years', ranges: years.map((y) => [y]) };
}
export function calendarHeatmap(daily, { mobile = false, start = null, end = null } = {}) {
  start = start || daily[0]?.[0] || new Date().toISOString().slice(0, 10);
  end = end || daily[daily.length - 1]?.[0] || start;
  const values = daily
    .map(([, v]) => v)
    .filter((v) => v > 0)
    .sort((a, b) => a - b);
  const p95 = values.length ? values[Math.floor(values.length * 0.95)] : 1;
  const muted = 'rgba(128,128,128,.9)';
  const dayLabel = {
    firstDay: 1,
    nameMap: ['', 'Mon', '', 'Wed', '', 'Fri', ''],
    fontSize: 10,
    color: muted,
    margin: 6,
  };
  const monthLabel = {
    fontSize: 11,
    color: muted,
    margin: 6,
    formatter: (p) => (p.MM === '01' && !mobile ? `${p.nameMap} ${p.yyyy}` : p.nameMap),
  };
  const common = {
    splitLine: { lineStyle: { width: 1, color: 'rgba(128,128,128,.55)' } },
    itemStyle: { borderWidth: 1.5, borderColor: 'rgba(255,255,255,.9)', color: 'rgba(128,128,128,.07)' },
    dayLabel,
    monthLabel,
  };
  const L = calendarLayout(start, end, mobile);
  let calendars;
  if (L.kind === 'mobile') {
    calendars = [
      {
        ...common,
        orient: 'vertical',
        range: L.ranges[0],
        top: 24,
        left: 'center',
        cellSize: [34, 15],
        dayLabel: { ...dayLabel, nameMap: ['S', 'M', 'T', 'W', 'T', 'F', 'S'], position: 'start' },
        yearLabel: { show: false },
      },
    ];
  } else if (L.kind === 'short') {
    calendars = [
      {
        ...common,
        range: L.ranges[0],
        top: 22,
        left: 36,
        cellSize: [34, 22],
        yearLabel: { show: false },
        monthLabel: { ...monthLabel, formatter: (p) => `${p.nameMap} ${p.yyyy}` },
      },
    ];
  } else if (L.kind === 'strip') {
    calendars = [
      {
        ...common,
        range: L.ranges[0],
        top: 22,
        left: 36,
        right: 8,
        cellSize: ['auto', 17],
        yearLabel: { show: false },
      },
    ];
  } else {
    calendars = L.ranges.map(([y], i) => ({
      ...common,
      range: y,
      top: 22 + i * 150,
      left: 64,
      right: 8,
      cellSize: ['auto', 15],
      yearLabel: { position: 'left', margin: 36, fontSize: 13, fontWeight: 600, color: muted },
    }));
  }
  const inRange = (d) => d >= start && d <= end;
  const series = calendars.map((c, i) => ({
    type: 'heatmap',
    coordinateSystem: 'calendar',
    calendarIndex: i,
    data: daily
      .filter(([d]) => inRange(d) && (L.kind !== 'years' || d.startsWith(c.range)))
      .map(([d, v]) => [d, v === null || v === undefined ? '-' : v]),
  }));
  return {
    tooltip: {
      formatter: (p) =>
        `${new Date(p.value[0] + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })}<br><b>${
          p.value[1] === '-' ? '–' : withCcy(p.value[1])
        }</b>`,
      confine: true,
    },
    visualMap: {
      min: 0,
      max: Math.max(10, Math.round(p95)),
      orient: 'horizontal',
      right: 8,
      bottom: 0,
      itemHeight: 110,
      itemWidth: 9,
      inRange: { color: ['#e4e9ff', '#a7b6ff', '#4f6ef7', '#1f2f9a'] },
      text: ['more', 'less'],
      textStyle: { fontSize: 11, color: muted },
      calculable: false,
    },
    calendar: calendars,
    series,
  };
}
export function calendarHeight(daily, mobile, start = null, end = null) {
  start = start || daily[0]?.[0] || new Date().toISOString().slice(0, 10);
  end = end || daily[daily.length - 1]?.[0] || start;
  const L = calendarLayout(start, end, mobile);
  if (L.kind === 'mobile') {
    const [a, b] = L.ranges[0];
    const weeks = Math.ceil(((new Date(b) - new Date(a)) / DAY + 8) / 7);
    return weeks * 15 + 70;
  }
  if (L.kind === 'short') return 7 * 22 + 22 + 44;
  if (L.kind === 'strip') return 7 * 17 + 22 + 44;
  return L.ranges.length * 150 + 20;
}

/** Where the money goes: income → fixed / everyday / saved → categories. */
export function moneyFlow(flow, colors = {}) {
  // Flows under 2% of the total are grouped ("Other"), so their labels don't pile up.
  const all = [...Object.values(flow.fixed), ...Object.values(flow.variable)]
    .filter((v) => v > 0)
    .reduce((a, v) => a + v, 0);
  const group = (entries, otherName) => {
    const big = entries.filter(([, v]) => v >= 0.02 * all),
      small = entries.filter(([, v]) => v > 0 && v < 0.02 * all);
    if (small.length > 1) big.push([otherName, small.reduce((a, [, v]) => a + v, 0), small.map(([k]) => k)]);
    else big.push(...small);
    return big.sort((a, b) => b[1] - a[1]);
  };
  const fixed = group(Object.entries(flow.fixed), 'Other');
  const variable = group(Object.entries(flow.variable), 'Other');
  const tf = fixed.reduce((a, [, v]) => a + v, 0),
    tv = variable.reduce((a, [, v]) => a + v, 0);
  const spent = tf + tv;
  const nodes = [],
    links = [];
  const node = (name, color) => nodes.push({ name, itemStyle: color ? { color } : undefined });
  const link = (source, target, value) =>
    value > 0.005 && links.push({ source, target, value: Math.round(value * 100) / 100 });
  node('Fixed costs', '#6c5ce7');
  node('Everyday', '#fdcb6e');
  if (flow.income > 0) {
    node('Income', '#00b894');
    const share = Math.min(1, flow.income / (spent || 1));
    link('Income', 'Fixed costs', tf * share);
    link('Income', 'Everyday', tv * share);
    if (flow.income > spent) {
      node('Saved', '#00cec9');
      link('Income', 'Saved', flow.income - spent);
    }
    if (share < 1) {
      node('From savings', '#d64550');
      link('From savings', 'Fixed costs', tf * (1 - share));
      link('From savings', 'Everyday', tv * (1 - share));
    }
  } else {
    node('Spending', '#4f6ef7');
    link('Spending', 'Fixed costs', tf);
    link('Spending', 'Everyday', tv);
  }
  const detail = {};
  for (const [k, v, parts] of fixed) {
    const n = `${k} (fixed)`;
    node(n, colors[k] || '#b2bec3');
    link('Fixed costs', n, v);
    if (parts) detail[n] = parts;
  }
  for (const [k, v, parts] of variable) {
    const n = k === 'Other' ? 'Other (everyday)' : k;
    node(n, colors[k] || '#b2bec3');
    link('Everyday', n, v);
    if (parts) detail[n] = parts;
  }
  return {
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: (p) => {
        const name = p.dataType === 'edge' ? `${p.data.source} → ${p.data.target}` : p.name;
        const parts = detail[p.dataType === 'edge' ? p.data.target : p.name];
        return `${name}<br><b>${withCcy(p.value)}</b>${parts ? `<br><span style="opacity:.7">${parts.join(', ')}</span>` : ''}`;
      },
    },
    series: [
      {
        type: 'sankey',
        data: nodes,
        links,
        nodeAlign: 'left',
        nodeGap: 10,
        nodeWidth: 16,
        left: 8,
        right: 170,
        top: 10,
        bottom: 10,
        emphasis: { focus: 'adjacency' },
        lineStyle: { color: 'gradient', curveness: 0.5, opacity: 0.35 },
        label: { fontSize: 11, formatter: (p) => `${p.name}  ${short(p.value)}` },
      },
    ],
  };
}

/** Forecast: stacked expected costs per month, with the usual income as a line. */
export function forecastChart(months) {
  const labels = months.map((m) => monthLabel(m.month, true) + (m.is_current ? ' (now)' : ''));
  const bar = (name, key, color) => ({
    name,
    type: 'bar',
    stack: 't',
    data: months.map((m) => m[key] ?? null),
    itemStyle: { color },
    barMaxWidth: 40,
  });
  const series = [
    bar('Already spent', 'spent_so_far', '#b2bec3'),
    bar('Fixed costs', 'fixed', '#6c5ce7'),
    bar('Everyday (average)', 'variable', '#fdcb6e'),
    bar('Booked (trips…)', 'booked', '#e84393'),
  ];
  if (months.some((m) => m.income))
    series.push({
      name: 'Usual income',
      type: 'line',
      data: months.map((m) => m.income),
      symbolSize: 6,
      itemStyle: { color: '#00b894' },
      lineStyle: { type: 'dashed' },
    });
  return {
    tooltip: tooltipMoney,
    legend: legend(),
    grid: grid(),
    xAxis: { type: 'category', data: labels, axisTick: { show: false } },
    yAxis: yMoney,
    series,
  };
}

/**
 * Q2 waterfall: period A total, category deltas, optional rounding residual,
 * period B total.  `model` comes from lib/compare.js buildWaterfall().
 */
export function waterfall(model, { mobile = false } = {}) {
  const bars = model?.bars ?? [];
  const labels = bars.map((b) => b.name);
  const color = (b) => {
    if (b.kind === 'total') return PALETTE[0];
    if (b.kind === 'residual') return '#636e72';
    return b.direction === 'up' ? '#d64550' : '#00b894';
  };
  return {
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: (p) => {
        const b = bars[p.dataIndex];
        if (!b) return '';
        if (b.kind === 'total') return `<b>${b.name}</b><br>${withCcy(b.value)}`;
        const sign = b.delta > 0 ? '+' : b.delta < 0 ? '−' : '';
        const label = b.kind === 'residual' ? 'Rounding residual' : b.name;
        const change =
          b.delta === null || b.delta === undefined ? '–' : `${sign}${withCcy(Math.abs(b.delta))}`;
        return `<b>${label}</b><br>${change}<br><span style="opacity:.75">${withCcy(b.a)} → ${withCcy(b.b)}</span>`;
      },
    },
    grid: grid({ top: 28, bottom: mobile ? 78 : 44, right: 18 }),
    dataZoom:
      bars.length > (mobile ? 8 : 14)
        ? [
            { type: 'slider', height: 16, bottom: 4, startValue: 0, endValue: (mobile ? 8 : 14) - 1 },
            { type: 'inside' },
          ]
        : [],
    xAxis: {
      type: 'category',
      data: labels,
      axisTick: { show: false },
      axisLabel: {
        interval: 0,
        rotate: mobile ? 45 : 0,
        width: mobile ? 74 : 110,
        overflow: 'truncate',
        fontSize: 11,
      },
    },
    yAxis: yMoney,
    series: [
      {
        name: 'Base',
        type: 'bar',
        stack: 'waterfall',
        data: bars.map((b) => b.start),
        itemStyle: { color: 'transparent' },
        emphasis: { disabled: true },
        silent: true,
        tooltip: { show: false },
      },
      {
        name: 'Change',
        type: 'bar',
        stack: 'waterfall',
        data: bars.map((b) => ({ value: b.value, itemStyle: { color: color(b) } })),
        barMaxWidth: 42,
        label: {
          show: true,
          position: 'top',
          fontSize: 11,
          formatter: (p) => {
            const b = bars[p.dataIndex];
            if (!b) return '';
            if (b.kind === 'total') return short(b.value);
            if (b.delta === null || b.delta === undefined) return '–';
            return `${b.delta > 0 ? '+' : b.delta < 0 ? '−' : ''}${short(Math.abs(b.delta))}`;
          },
        },
      },
    ],
  };
}

/**
 * Q2 dumbbell: category A vs B, one row per category.  `model` comes from
 * lib/compare.js buildDumbbell(); rows are already sorted by absolute change.
 */
export function dumbbell(model, { mobile = false, aLabel = 'Period A', bLabel = 'Period B' } = {}) {
  const rows = model?.chartRows ?? [];
  const line = {
    type: 'custom',
    name: 'Change',
    silent: true,
    tooltip: { show: false },
    data: rows.map((_, i) => ({ value: [0, i] })),
    renderItem: (params, api) => {
      const row = rows[params.dataIndex];
      if (!row) return null;
      const y = api.coord([0, params.dataIndex])[1];
      const ax = api.coord([row.a, params.dataIndex])[0];
      const bx = api.coord([row.b, params.dataIndex])[0];
      return {
        type: 'group',
        children: [
          {
            type: 'line',
            shape: { x1: ax, y1: y, x2: bx, y2: y },
            style: { stroke: row.color || '#b2bec3', lineWidth: 3, opacity: row.isOther ? 0.55 : 0.85 },
          },
        ],
      };
    },
  };
  const points = (key, name, color) => ({
    name,
    type: 'scatter',
    data: rows.map((r, i) => ({ value: [r[key], i], categoryId: r.category_id, isOther: !!r.isOther })),
    symbolSize: mobile ? 13 : 11,
    itemStyle: { color, borderColor: 'rgba(255,255,255,.8)', borderWidth: 1 },
    emphasis: { scale: 1.25 },
  });
  return {
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: (p) => {
        const row = rows[p.dataIndex];
        if (!row) return '';
        const sign = row.delta > 0 ? '+' : row.delta < 0 ? '−' : '';
        const change =
          row.delta === null || row.delta === undefined ? '–' : `${sign}${withCcy(Math.abs(row.delta))}`;
        return `<b>${row.name}</b><br>${aLabel}: ${withCcy(row.a)}<br>${bLabel}: ${withCcy(row.b)}<br>${change}`;
      },
    },
    legend: legend({ data: [aLabel, bLabel] }),
    grid: grid({ top: 40, right: mobile ? 22 : 40, left: 8 }),
    xAxis: { type: 'value', axisLabel: { formatter: short }, splitLine: { lineStyle: { opacity: 0.35 } } },
    yAxis: {
      type: 'category',
      data: rows.map((r) => r.name),
      inverse: true,
      axisTick: { show: false },
      axisLabel: { width: mobile ? 104 : 160, overflow: 'truncate', fontSize: 12 },
    },
    series: [line, points('a', aLabel, PALETTE[0]), points('b', bLabel, PALETTE[1])],
  };
}
