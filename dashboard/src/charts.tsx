import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { type Chart, type Charts, type Series } from "./api";

const HEIGHT = 210;
const TOP = 10;
const BOTTOM = 26;
const LEFT = 58;
const RIGHT = 10;
const TICK_SECONDS = 300;

type GridProps = { charts: Charts | null; stale: boolean };

export function ChartGrid({ charts, stale }: GridProps) {
  if (!charts) return stale ? <p className="problem">The graphs need Prometheus.</p> : null;
  return (
    <section aria-label="Graphs of the last 15 minutes">
      {stale && <p className="problem">These graphs are old. Prometheus does not answer.</p>}
      <div className="charts">
        {charts.charts.map((chart) => (
          <ChartCard key={chart.title} chart={chart} start={charts.start} step={charts.step} />
        ))}
      </div>
    </section>
  );
}

function format(value: number | null | undefined, unit: string): string {
  if (value === null || value === undefined) return "–";
  if (unit === "s") return `${value.toFixed(1)} s`;
  if (unit === "currencyUSD") return `$${value.toFixed(value < 1 ? 4 : 2)}`;
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function clock(seconds: number, withSeconds = false): string {
  return new Date(seconds * 1000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: withSeconds ? "2-digit" : undefined,
  });
}

/** Round steps of 1, 2 or 5, at most 4 of them, with room for the highest value. */
function ticks(highest: number, whole: boolean): number[] {
  const rough = (highest || 1) / 4;
  const size = 10 ** Math.floor(Math.log10(rough));
  let step = [1, 2, 5, 10].map((n) => n * size).find((n) => n >= rough * 0.999)!;
  if (whole) step = Math.max(1, step);
  const count = Math.max(1, Math.ceil((highest || 1) / step - 0.001));
  return Array.from({ length: count + 1 }, (_, n) => n * step);
}

type Range = { bottom: number; top: number } | null;

/** Where each series lies. In a stack, each one stands on those before it. */
function ranges(series: Series[], stacked: boolean): Range[][] {
  const floor = series[0].values.map(() => 0);
  return series.map(({ values }) =>
    values.map((value, i) => {
      if (value === null) return null;
      const bottom = stacked ? floor[i] : 0;
      if (stacked) floor[i] += value;
      return { bottom, top: bottom + value };
    }),
  );
}

/** The stretches without a gap, as [first, last]. */
function stretches(range: Range[]): [number, number][] {
  const found: [number, number][] = [];
  range.forEach((at, i) => {
    if (!at) return;
    if (i > 0 && range[i - 1]) found[found.length - 1][1] = i;
    else found.push([i, i]);
  });
  return found;
}

type CardProps = { chart: Chart; start: number; step: number };

function ChartCard({ chart, start, step }: CardProps) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [picked, setPicked] = useState<number | null>(null);

  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);

  const { series, stacked, unit } = chart;
  const last = series[0].values.length - 1;
  const placed = ranges(series, stacked);
  const highest = Math.max(0, ...placed.flat().map((at) => at?.top ?? 0));
  const yTicks = ticks(highest, stacked);
  const top = yTicks[yTicks.length - 1];
  const x = (i: number) => LEFT + (i / last) * (width - LEFT - RIGHT);
  const y = (value: number) => TOP + (1 - value / top) * (HEIGHT - TOP - BOTTOM);
  const firstTick = Math.ceil(start / TICK_SECONDS) * TICK_SECONDS;
  const xTicks = [0, 1, 2, 3].map((n) => (firstTick + n * TICK_SECONDS - start) / step);

  function line(range: Range[], [from, to]: [number, number]): string {
    let path = `M${x(from)},${y(range[from]!.top)}`;
    for (let i = from + 1; i <= to; i++) path += `L${x(i)},${y(range[i]!.top)}`;
    return path;
  }

  /** Steps, because there is no such thing as half a server. */
  function area(range: Range[], [from, to]: [number, number]): string {
    let upper = `M${x(from)},${y(range[from]!.top)}`;
    let lower = "";
    for (let i = from; i <= to; i++) {
      const right = x(Math.min(i + 1, to));
      upper += `V${y(range[i]!.top)}H${right}`;
      lower = `V${y(range[i]!.bottom)}H${x(i)}${lower}`;
    }
    return `${upper}${lower}Z`;
  }

  function point(event: PointerEvent) {
    const left = event.clientX - box.current!.getBoundingClientRect().left;
    const i = Math.round(((left - LEFT) / (width - LEFT - RIGHT)) * last);
    setPicked(Math.min(last, Math.max(0, i)));
  }

  function key(event: KeyboardEvent) {
    const move = { ArrowLeft: -1, ArrowRight: 1, PageUp: -12, PageDown: 12 }[event.key];
    if (event.key === "Escape") setPicked(null);
    if (!move) return;
    event.preventDefault();
    setPicked(Math.min(last, Math.max(0, (picked ?? last) + move)));
  }

  const now = series
    .map((one) => `${one.label}: ${format(one.values[last], unit)}`)
    .join(", ");

  return (
    <div className="panel chart">
      <h2>{chart.title}</h2>
      <p>{chart.about}</p>
      <div
        ref={box}
        className="plot"
        tabIndex={0}
        role="group"
        aria-label={`${chart.title}. Now: ${now}. Left and right arrows read other times.`}
        onPointerMove={point}
        onPointerDown={point}
        onPointerLeave={() => setPicked(null)}
        onKeyDown={key}
        onBlur={() => setPicked(null)}
      >
        {width > 0 && (
          <svg width={width} height={HEIGHT} aria-hidden="true">
            {yTicks.map((value) => (
              <g key={value}>
                <line className="grid" x1={LEFT} x2={width - RIGHT} y1={y(value)} y2={y(value)} />
                <text x={LEFT - 8} y={y(value) + 4} textAnchor="end">
                  {unit === "s" ? `${+value.toFixed(1)} s` : axis(value, unit)}
                </text>
              </g>
            ))}
            {xTicks
              .filter((i) => i >= 0 && i <= last)
              .map((i) => (
                <text
                  key={i}
                  x={x(i)}
                  y={HEIGHT - 6}
                  textAnchor={width - x(i) < 32 ? "end" : "middle"}
                >
                  {clock(start + i * step)}
                </text>
              ))}
            {series.map((one, n) =>
              stretches(placed[n]).map((stretch) =>
                stacked ? (
                  <path
                    key={`${one.label}${stretch[0]}`}
                    className="area"
                    d={area(placed[n], stretch)}
                    fill={one.color}
                  />
                ) : (
                  <path
                    key={`${one.label}${stretch[0]}`}
                    className="line"
                    d={line(placed[n], stretch)}
                    stroke={one.color}
                  />
                ),
              ),
            )}
            {picked !== null && (
              <line className="cross" x1={x(picked)} x2={x(picked)} y1={TOP} y2={HEIGHT - BOTTOM} />
            )}
            {picked !== null &&
              !stacked &&
              series.map((one, n) => {
                const at = placed[n][picked];
                return (
                  at && (
                    <circle
                      key={one.label}
                      className="point"
                      cx={x(picked)}
                      cy={y(at.top)}
                      r={5}
                      fill={one.color}
                    />
                  )
                );
              })}
          </svg>
        )}
        {picked !== null && (
          <div
            className="tip"
            role="status"
            style={
              picked > last / 2
                ? { right: width - x(picked) + 12 }
                : { left: x(picked) + 12 }
            }
          >
            <div>{clock(start + picked * step, true)}</div>
            {series.map((one) => (
              <div key={one.label}>
                <Key color={one.color} />
                <b>{format(one.values[picked], unit)}</b> {one.label}
              </div>
            ))}
          </div>
        )}
      </div>
      <ul>
        {series.map((one) => (
          <li key={one.label}>
            <Key color={one.color} /> {one.label} <b>{format(one.values[last], unit)}</b>
          </li>
        ))}
      </ul>
    </div>
  );
}

function axis(value: number, unit: string): string {
  if (unit !== "currencyUSD") return String(+value.toFixed(2));
  return `$${+value.toFixed(4)}`;
}

function Key({ color }: { color: string }) {
  return <span className="key" style={{ background: color }} />;
}
