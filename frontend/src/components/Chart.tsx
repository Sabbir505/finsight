import { useEffect, useRef } from "react";
import * as echarts from "echarts";

export function Chart({
  option,
  height = 260,
  ariaLabel,
}: {
  option: echarts.EChartsOption;
  height?: number;
  ariaLabel?: string;
}) {
  const container = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!container.current) return;
    const instance = echarts.init(container.current);
    chart.current = instance;
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(container.current);
    return () => {
      observer.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(option, true);
  }, [option]);

  return <div ref={container} role="img" aria-label={ariaLabel} style={{ height }} className="w-full" />;
}
