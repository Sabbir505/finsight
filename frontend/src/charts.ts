import type { EChartsOption } from "echarts";

const AXIS = "#6f7680";
const LINE = "#e6e6e1";
const BRASS = "#a8863f";
const UP = "#6d8f7b";
const DOWN = "#a26a5b";
const INFO = "#6b7f93";
const FONT = "IBM Plex Sans, Segoe UI, system-ui, sans-serif";

const base: EChartsOption = {
  backgroundColor: "transparent",
  textStyle: { fontFamily: FONT, color: AXIS, fontSize: 11 },
  grid: { left: 52, right: 18, top: 28, bottom: 28 },
  tooltip: {
    backgroundColor: "#ffffff",
    borderColor: LINE,
    textStyle: { color: "#1c1e20", fontSize: 12, fontFamily: FONT },
    valueFormatter: (value) => (typeof value === "number" ? value.toLocaleString("en-US") : String(value)),
  },
  legend: {
    textStyle: { color: AXIS, fontSize: 11, fontFamily: FONT },
    icon: "roundRect",
    itemWidth: 10,
    itemHeight: 3,
    top: 0,
    right: 0,
  },
};

function axis(years: number[]) {
  return {
    xAxis: {
      type: "category" as const,
      data: years.map(String),
      axisLine: { lineStyle: { color: LINE } },
      axisTick: { show: false },
      axisLabel: { color: AXIS, fontFamily: FONT, formatter: (v: string) => `FY${v}` },
    },
    yAxis: {
      type: "value" as const,
      splitLine: { lineStyle: { color: LINE } },
      axisLabel: { color: AXIS, fontFamily: FONT },
    },
  };
}

export function revenueOption(years: number[], values: number[]): EChartsOption {
  return {
    ...base,
    ...axis(years),
    tooltip: { ...base.tooltip, trigger: "axis" },
    series: [{
      name: "Revenue",
      type: "line",
      data: values.map((v) => v / 1e9),
      smooth: false,
      symbol: "circle",
      symbolSize: 4,
      lineStyle: { color: BRASS, width: 2 },
      itemStyle: { color: BRASS },
      areaStyle: { color: "rgba(168,134,63,0.08)" },
      tooltip: { valueFormatter: (v) => `$${Number(v).toFixed(1)}B` },
    }],
    yAxis: { ...axis(years).yAxis, axisLabel: { color: AXIS, fontFamily: FONT, formatter: (v: number) => `$${v}B` } },
  };
}

export function marginOption(
  years: number[],
  series: { name: string; color: string; values: (number | null)[] }[],
): EChartsOption {
  return {
    ...base,
    ...axis(years),
    tooltip: { ...base.tooltip, trigger: "axis", valueFormatter: (v) => `${(Number(v) * 100).toFixed(1)}%` },
    series: series.map((s) => ({
      name: s.name,
      type: "line" as const,
      data: s.values.map((v) => (v === null ? null : Number(v))),
      symbolSize: 3,
      connectNulls: false,
      lineStyle: { color: s.color, width: 1.6 },
      itemStyle: { color: s.color },
    })),
    yAxis: { ...axis(years).yAxis, axisLabel: { color: AXIS, fontFamily: FONT, formatter: (v: number) => `${(v * 100).toFixed(0)}%` } },
  };
}

export function barOption(years: number[], values: (number | null)[], name: string, color = INFO): EChartsOption {
  return {
    ...base,
    ...axis(years),
    tooltip: { ...base.tooltip, trigger: "axis" },
    series: [{
      name,
      type: "bar",
      data: values.map((v) => (v === null ? null : v / 1e9)),
      itemStyle: { color, borderRadius: [2, 2, 0, 0] },
      barMaxWidth: 22,
      tooltip: { valueFormatter: (v) => `$${Number(v).toFixed(1)}B` },
    }],
    yAxis: { ...axis(years).yAxis, axisLabel: { color: AXIS, fontFamily: FONT, formatter: (v: number) => `$${v}B` } },
  };
}

export function eventsByYearOption(years: number[], counts: number[]): EChartsOption {
  return {
    ...base,
    grid: { left: 36, right: 12, top: 12, bottom: 26 },
    xAxis: {
      type: "category",
      data: years.map(String),
      axisLine: { lineStyle: { color: LINE } },
      axisTick: { show: false },
      axisLabel: { color: AXIS, fontFamily: FONT, formatter: (v: string) => `FY${v}` },
    },
    yAxis: {
      type: "value",
      minInterval: 1,
      splitLine: { lineStyle: { color: LINE } },
      axisLabel: { color: AXIS, fontFamily: FONT },
    },
    tooltip: { ...base.tooltip, trigger: "axis" },
    series: [{
      type: "bar",
      data: counts,
      itemStyle: { color: BRASS, borderRadius: [2, 2, 0, 0] },
      barMaxWidth: 18,
    }],
  };
}

export function revenueMultiOption(
  years: number[],
  series: { name: string; color: string; values: (number | null)[] }[],
): EChartsOption {
  return {
    ...base,
    ...axis(years),
    tooltip: { ...base.tooltip, trigger: "axis", valueFormatter: (v) => `$${Number(v).toFixed(1)}B` },
    series: series.map((s) => ({
      name: s.name,
      type: "line" as const,
      data: s.values.map((v) => (v === null ? null : v / 1e9)),
      symbolSize: 4,
      connectNulls: true,
      lineStyle: { color: s.color, width: 2 },
      itemStyle: { color: s.color },
    })),
    yAxis: { ...axis(years).yAxis, axisLabel: { color: AXIS, fontFamily: FONT, formatter: (v: number) => `$${v}B` } },
  };
}

export function stackedSegmentOption(
  years: number[],
  series: { name: string; values: (number | null)[] }[],
): EChartsOption {
  const palette = [BRASS, UP, INFO, DOWN, "#8a8456", "#5f7a8a", "#a89a80"];
  return {
    ...base,
    ...axis(years),
    tooltip: { ...base.tooltip, trigger: "axis", valueFormatter: (v) => `$${Number(v).toFixed(1)}B` },
    series: series.map((s, index) => ({
      name: s.name,
      type: "bar" as const,
      stack: "segments",
      data: s.values.map((v) => (v === null ? null : v / 1e9)),
      itemStyle: { color: palette[index % palette.length] },
      barMaxWidth: 26,
    })),
    yAxis: { ...axis(years).yAxis, axisLabel: { color: AXIS, fontFamily: FONT, formatter: (v: number) => `$${v}B` } },
  };
}

export const COLORS = { BRASS, UP, DOWN, INFO };
