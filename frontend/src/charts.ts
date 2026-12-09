import type { EChartsOption } from "echarts";

const AXIS = "#98a1aa";
const LINE = "#262c33";
const BRASS = "#c8a45c";
const UP = "#6fae8a";
const DOWN = "#c96a5f";
const INFO = "#7d9ec4";

const base: EChartsOption = {
  backgroundColor: "transparent",
  textStyle: { fontFamily: "Segoe UI, system-ui, sans-serif", color: AXIS, fontSize: 11 },
  grid: { left: 52, right: 18, top: 28, bottom: 28 },
  tooltip: {
    backgroundColor: "#1a1e23",
    borderColor: LINE,
    textStyle: { color: "#e8eaed", fontSize: 12 },
    valueFormatter: (value) => (typeof value === "number" ? value.toLocaleString("en-US") : String(value)),
  },
  legend: {
    textStyle: { color: AXIS, fontSize: 11 },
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
      axisLabel: { color: AXIS, formatter: (v: string) => `FY${v}` },
    },
    yAxis: {
      type: "value" as const,
      splitLine: { lineStyle: { color: LINE, type: "dashed" as const } },
      axisLabel: { color: AXIS },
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
      symbolSize: 5,
      lineStyle: { color: BRASS, width: 2 },
      itemStyle: { color: BRASS },
      areaStyle: {
        color: {
          type: "linear", x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [
            { offset: 0, color: "rgba(200,164,92,0.22)" },
            { offset: 1, color: "rgba(200,164,92,0.0)" },
          ],
        },
      },
      tooltip: { valueFormatter: (v) => `$${Number(v).toFixed(1)}B` },
    }],
    yAxis: { ...axis(years).yAxis, axisLabel: { color: AXIS, formatter: (v: number) => `$${v}B` } },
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
      symbolSize: 4,
      connectNulls: false,
      lineStyle: { color: s.color, width: 1.8 },
      itemStyle: { color: s.color },
    })),
    yAxis: { ...axis(years).yAxis, axisLabel: { color: AXIS, formatter: (v: number) => `${(v * 100).toFixed(0)}%` } },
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
      barMaxWidth: 26,
      tooltip: { valueFormatter: (v) => `$${Number(v).toFixed(1)}B` },
    }],
    yAxis: { ...axis(years).yAxis, axisLabel: { color: AXIS, formatter: (v: number) => `$${v}B` } },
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
      axisLabel: { color: AXIS, formatter: (v: string) => `FY${v}` },
    },
    yAxis: {
      type: "value",
      minInterval: 1,
      splitLine: { lineStyle: { color: LINE, type: "dashed" } },
      axisLabel: { color: AXIS },
    },
    tooltip: { ...base.tooltip, trigger: "axis" },
    series: [{
      type: "bar",
      data: counts,
      itemStyle: { color: BRASS, borderRadius: [2, 2, 0, 0] },
      barMaxWidth: 22,
    }],
  };
}

export function stackedSegmentOption(
  years: number[],
  series: { name: string; values: (number | null)[] }[],
): EChartsOption {
  const palette = [BRASS, UP, INFO, DOWN, "#8f7bb0", "#a89a72", "#5f8f9e"];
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
      barMaxWidth: 30,
    })),
    yAxis: { ...axis(years).yAxis, axisLabel: { color: AXIS, formatter: (v: number) => `$${v}B` } },
  };
}

export const COLORS = { BRASS, UP, DOWN, INFO };
