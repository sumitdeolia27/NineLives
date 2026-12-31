import { useEffect, useState, type ReactNode } from "react";
import {
  kill,
  switchAutopilot,
  useCharts,
  useView,
  type Charts,
  type Happening,
  type Server,
} from "./api";
import { ChartGrid } from "./charts";
import {
  ActivityIcon,
  AlertIcon,
  BoltIcon,
  ClockIcon,
  CoinsIcon,
  GraphIcon,
  LinkIcon,
  Logo,
  OverviewIcon,
  ServerIcon,
} from "./icons";

const PAGES = {
  overview: { title: "Overview", about: "How the app is doing right now." },
  servers: { title: "Servers", about: "Kill a Spot server and watch the app move." },
  activity: { title: "Activity", about: "What happened, the newest first." },
  graphs: { title: "Graphs", about: "The last 15 minutes." },
};
type Page = keyof typeof PAGES;

const GRAFANA = "http://127.0.0.1:3000/";

/** k3d-ninelives-agent-0 is agent-0, and k3d-spot-48f505-0 is spot-48f505. */
function shortName(id: string): string {
  if (id.startsWith("k3d-ninelives-")) return id.slice("k3d-ninelives-".length);
  return id.replace(/^k3d-/, "").replace(/-0$/, "");
}

/** The page in the address, like #servers. So back, forward and links work. */
function usePage(): Page {
  const read = () => {
    const name = location.hash.slice(1);
    return name in PAGES ? (name as Page) : "overview";
  };
  const [page, setPage] = useState(read);
  useEffect(() => {
    const change = () => {
      setPage(read());
      scrollTo(0, 0);
    };
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);
  return page;
}

/** One line of a graph, by its label. */
function values(charts: Charts | null, label: string): (number | null)[] {
  const series = charts?.charts.flatMap((chart) => chart.series);
  return series?.find((one) => one.label === label)?.values ?? [];
}

/** The newest value. A graph has short gaps while the autopilot itself moves. */
function newest(charts: Charts | null, label: string): number | undefined {
  return values(charts, label).filter((value) => value !== null).at(-1);
}

function seconds(value: number | null | undefined): string {
  return value == null ? "–" : `${value.toFixed(1)} s`;
}

const dollars = (millionths: number) => `$${(millionths / 1_000_000).toFixed(4)}`;

export function App() {
  const page = usePage();
  const { view, connected, show } = useView();
  const { charts, stale } = useCharts();
  const [message, setMessage] = useState("");
  const [switchingTo, setSwitchingTo] = useState<boolean | null>(null);

  if (!view) {
    return <main>{connected ? "Loading…" : "The dashboard server does not answer."}</main>;
  }

  async function onKill(server: Server) {
    const name = shortName(server.id);
    try {
      show(await kill(server.id));
      const done = `${name} got its notice. It is about to be taken away.`;
      setMessage(done);
      setTimeout(() => setMessage((now) => (now === done ? "" : now)), 10_000);
    } catch (error) {
      setMessage(`${name} was not killed. ${(error as Error).message}`);
    }
  }

  async function onSwitch(on: boolean) {
    setSwitchingTo(on);
    setMessage("");
    try {
      show(await switchAutopilot(on));
    } catch (error) {
      setMessage(`The autopilot was not switched. ${(error as Error).message}`);
    } finally {
      setSwitchingTo(null);
    }
  }

  const problem = connected ? view.problem : "The dashboard server does not answer.";
  const autopilot = switchingTo ?? view.autopilot;
  const { servers } = view;
  const price = servers.reduce((sum, server) => sum + server.price, 0);
  const pods = servers.every((server) => server.pods !== null)
    ? servers.reduce((sum, server) => sum + server.pods!, 0)
    : null;
  const drain = values(charts, "Drain");
  const actual = values(charts, "Actual");
  const saved = values(charts, "All On-Demand").map((all, i) => {
    const paid = actual[i];
    return all && paid != null ? 1 - paid / all : null;
  });

  return (
    <div className="app">
      <nav aria-label="Pages">
        <a className="brand" href="#overview">
          <Logo /> NineLives
        </a>
        <PageLink to="overview" now={page} icon={<OverviewIcon />} />
        <PageLink to="servers" now={page} icon={<ServerIcon />} />
        <PageLink to="activity" now={page} icon={<ActivityIcon />} />
        <PageLink to="graphs" now={page} icon={<GraphIcon />} />
        <a className="outside" href={GRAFANA} target="_blank" rel="noreferrer">
          <LinkIcon /> <span>Open Grafana</span>
        </a>
      </nav>

      <div className="page">
        <header>
          <div>
            <h1>{PAGES[page].title}</h1>
            <p>{PAGES[page].about}</p>
          </div>
          {page !== "overview" && (
            <span className="pill">
              <Dot color={view.failed ? "red" : "green"} /> Failed: {view.failed ?? "–"}
            </span>
          )}
          <span className="pill">
            <Dot color={view.traffic ? "green" : "grey"} />
            Traffic: {view.traffic ? `${view.traffic} requests/s` : "stopped"}
          </span>
        </header>

        <main>
          {problem && (
            <p className="problem" role="alert">
              These numbers are old. {problem}
            </p>
          )}
          <p className="message" role="status">
            {message}
          </p>

          {page === "overview" && (
            <>
              <section className={`panel banner ${view.failed ? "red" : "green"}`}>
                <div>
                  <h2>
                    {view.failed === null
                      ? "No traffic has been counted yet"
                      : view.failed === 0
                        ? "No request has failed"
                        : `${view.failed.toLocaleString("en")} requests have failed`}
                  </h2>
                  <p>
                    {view.killed === 0
                      ? "No server has been killed yet."
                      : `${view.killed} ${view.killed === 1 ? "server was" : "servers were"} killed so far.`}
                  </p>
                </div>
                <a className="go" href="#servers">
                  Kill a server
                </a>
              </section>

              <section className="score" aria-label="Score">
                <Stat
                  label="Requests failed"
                  value={view.failed ?? "–"}
                  note={
                    view.requests === null ? "" : `of ${view.requests.toLocaleString("en")} sent`
                  }
                  icon={<AlertIcon />}
                  color={view.failed ? "red" : "green"}
                  trend={values(charts, "Failed")}
                />
                <Stat
                  label="Servers killed"
                  value={view.killed}
                  note={`${servers.length} servers now`}
                  icon={<ServerIcon />}
                  color="amber"
                  trend={values(charts, "Spot, leaving")}
                />
                <Stat
                  label="Drain time"
                  value={seconds(newest(charts, "Drain"))}
                  note="average, from notice to empty"
                  icon={<ClockIcon />}
                  color="blue"
                  trend={drain}
                />
                <Stat
                  label="Money saved"
                  value={view.saved === null ? "–" : `${(view.saved * 100).toFixed(1)}%`}
                  note={`${dollars(price)} an hour right now`}
                  icon={<CoinsIcon />}
                  color="green"
                  trend={saved}
                />
              </section>

              <section className="panel autopilot">
                <BoltIcon />
                <div>
                  <h2 id="autopilot">Autopilot</h2>
                  <p id="autopilot-help">Moves the app before a server dies.</p>
                </div>
                <button
                  className="switch"
                  role="switch"
                  aria-checked={autopilot}
                  aria-labelledby="autopilot"
                  aria-describedby="autopilot-help"
                  aria-disabled={switchingTo !== null}
                  onClick={() => switchingTo === null && onSwitch(!view.autopilot)}
                >
                  <span className="track" />
                  <span className="word">
                    {switchingTo !== null ? "Switching…" : autopilot ? "On" : "Off"}
                  </span>
                </button>
              </section>

              <div className="pair">
                <section className="panel">
                  <h2>An average kill</h2>
                  <p>How much of the 2 minutes of notice is needed.</p>
                  <Bars
                    rows={[
                      ["App has moved away", newest(charts, "Drain"), "blue"],
                      ["New server is ready", newest(charts, "Replacement"), "green"],
                      ["Old server is taken away", 120, "grey"],
                    ]}
                    show={seconds}
                  />
                </section>
                <section className="panel">
                  <h2>The bill</h2>
                  <p>Since the cluster was created.</p>
                  <Bars
                    rows={[
                      ["With NineLives", newest(charts, "Actual"), "green"],
                      ["Only On-Demand servers", newest(charts, "All On-Demand"), "grey"],
                    ]}
                    show={(cost) => (cost === undefined ? "–" : `$${cost.toFixed(4)}`)}
                  />
                </section>
              </div>
            </>
          )}

          {page === "servers" && (
            <section className="panel">
              <p>
                <span className="pod" /> is one copy of the app.
              </p>
              <ul className="map">
                {servers.map((server) => (
                  <Tile key={server.id} server={server} onKill={() => onKill(server)} />
                ))}
              </ul>
              <p className="total">
                {servers.length} servers, {pods ?? "–"} app pods, {dollars(price)} an hour
              </p>
            </section>
          )}

          {page === "activity" && (
            <section className="panel">
              <Story events={view.events} />
            </section>
          )}

          {page === "graphs" && <ChartGrid charts={charts} stale={stale} />}
        </main>
      </div>
    </div>
  );
}

function PageLink({ to, now, icon }: { to: Page; now: Page; icon: ReactNode }) {
  return (
    <a href={`#${to}`} aria-current={to === now ? "page" : undefined}>
      {icon} <span>{PAGES[to].title}</span>
    </a>
  );
}

type Color = "green" | "amber" | "red" | "blue" | "grey";

function Dot({ color }: { color: Color }) {
  return <span className={`dot ${color}`} />;
}

type StatProps = {
  label: string;
  value: ReactNode;
  note: string;
  icon: ReactNode;
  color: Color;
  trend: (number | null)[];
};

function Stat({ label, value, note, icon, color, trend }: StatProps) {
  return (
    <div className={`panel stat ${color}`}>
      <div className="label">
        {icon} {label}
      </div>
      <div className="value">{value}</div>
      <div className="note">{note}</div>
      <Trend values={trend} />
    </div>
  );
}

type BarsProps = {
  rows: [label: string, value: number | undefined, color: Color][];
  show: (value: number | undefined) => string;
};

/** Values to compare, drawn on one scale. */
function Bars({ rows, show }: BarsProps) {
  const most = Math.max(...rows.map(([, value]) => value ?? 0)) || 1;
  return (
    <dl className="bars">
      {rows.map(([label, value, color]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{show(value)}</dd>
          <svg viewBox="0 0 100 1" preserveAspectRatio="none" aria-hidden="true">
            <rect className={color} width={((value ?? 0) / most) * 100} height="1" />
          </svg>
        </div>
      ))}
    </dl>
  );
}

/** The last 15 minutes as a small line. The graphs below have the numbers. */
function Trend({ values }: { values: (number | null)[] }) {
  const known = values.filter((value) => value !== null);
  if (known.length < 2) return null;
  const top = Math.max(...known) || 1;
  let path = "";
  values.forEach((value, i) => {
    if (value === null) return;
    const start = i === 0 || values[i - 1] === null;
    path += `${start ? "M" : "L"}${(i / (values.length - 1)) * 100},${29 - (value / top) * 26}`;
  });
  return (
    <svg className="trend" viewBox="0 0 100 30" preserveAspectRatio="none" aria-hidden="true">
      <path d={path} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function PoolTag({ pool }: { pool: Server["pool"] }) {
  return <span className={`tag ${pool}`}>{pool === "spot" ? "Spot" : "On-Demand"}</span>;
}

function Status({ server }: { server: Server }) {
  const left = Math.ceil(server.seconds_left ?? 0);
  if (server.status === "running") {
    return (
      <span className="running">
        <Dot color="green" /> Running
      </span>
    );
  }
  if (server.status === "starting") {
    return (
      <span className="starting">
        <Dot color="grey" /> Starting
      </span>
    );
  }
  return (
    <span className="leaving">
      <Dot color="amber" /> Leaving in {left} s
      <progress max={server.notice_seconds ?? left} value={left} aria-hidden="true" />
    </span>
  );
}

function Pods({ count }: { count: number | null }) {
  return (
    <span className="pods">
      <span className="sr">{count ?? "unknown"} app pods</span>
      <span aria-hidden="true">
        {count === null && "–"}
        {count === 0 && "none"}
        {Array.from({ length: count ?? 0 }, (_, i) => (
          <span className="pod" key={i} />
        ))}
      </span>
    </span>
  );
}

type ServerProps = { server: Server; onKill: () => void };

function KillButton({ server, onKill }: ServerProps) {
  if (server.pool === "on-demand") return <span className="protected">Protected</span>;
  const running = server.status === "running";
  // Not "disabled": that would throw the keyboard focus away after a kill.
  return (
    <button
      className="kill"
      aria-label={`Kill ${shortName(server.id)}`}
      aria-disabled={!running}
      onClick={() => running && onKill()}
    >
      Kill
    </button>
  );
}

function Tile({ server, onKill }: ServerProps) {
  return (
    <li className={`tile ${server.status}`}>
      <div className="top">
        <b>{shortName(server.id)}</b>
        <PoolTag pool={server.pool} />
      </div>
      <Pods count={server.pods} />
      <Status server={server} />
      <span className="price">{dollars(server.price)} an hour</span>
      <KillButton server={server} onKill={onKill} />
    </li>
  );
}

const STORY: Record<Happening["kind"], [Color, string]> = {
  ordered: ["blue", "was ordered"],
  started: ["green", "started"],
  notice: ["amber", "got its notice"],
  empty: ["green", "is empty, the app has moved"],
  gone: ["grey", "was taken away"],
  lost: ["red", "vanished without a notice"],
  returned: ["grey", "was given back"],
  "autopilot-on": ["green", "Autopilot switched on"],
  "autopilot-off": ["amber", "Autopilot switched off"],
};

function Story({ events }: { events: Happening[] }) {
  if (events.length === 0) return <p>Nothing yet. Kill a server to see what happens.</p>;
  return (
    <ol className="story">
      {events.map((event) => (
        <EventRow key={`${event.at}${event.kind}${event.server}`} event={event} />
      ))}
    </ol>
  );
}

function EventRow({ event }: { event: Happening }) {
  const [color, text] = STORY[event.kind];
  return (
    <li>
      <Dot color={color} />
      <span>
        {event.server && <b>{shortName(event.server)}</b>} {text}
      </span>
      <time>{new Date(event.at * 1000).toLocaleTimeString([], { hour12: false })}</time>
    </li>
  );
}
